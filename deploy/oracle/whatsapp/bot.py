#!/usr/bin/env python3
"""WhatsApp Cloud API webhook -> one-off Blinkit crawl. Standard library only.
Listens on 127.0.0.1:WA_PORT; expose it with Tailscale Funnel (see README)."""
import hashlib, hmac, json, os, queue, subprocess, sys, threading, time, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from parse import load_map, parse

E = os.environ.get
BASE = E("CRAWL_DIR", "/opt/blinkit-crawl")
TOKEN, PHONE_ID = E("WA_TOKEN", ""), E("WA_PHONE_ID", "")
VERIFY, SECRET = E("WA_VERIFY_TOKEN", ""), E("WA_APP_SECRET", "")
ALLOWED = {n.strip().lstrip("+") for n in E("WA_ALLOWED", "").split(",") if n.strip()}
MAX_STORES = int(E("ADHOC_MAX_STORES", "200"))
MAP = os.path.join(BASE, "state", "location_map.csv")
jobs, seen, state = queue.Queue(), set(), {"running": None}
HELP = ("🕷️ *Yellow Spider* · Blinkit crawler\n\n"
        "Send what to crawl:\n"
        "• Store IDs: `900001 900002`\n"
        "• Plus codes: `6JWRCWRV+HR4`\n"
        "• City names: `thiruvananthapuram`\n\n"
        f"You can mix them (max {MAX_STORES} stores).\n\n"
        "*Commands*\n• `status` – current run\n• `help` – this menu")


def fmt_dur(sec):
    m = int(sec // 60)
    return f"{m // 60}h {m % 60}m" if m >= 60 else f"{m} min"


def send(to, text):
    req = urllib.request.Request(
        f"https://graph.facebook.com/v21.0/{PHONE_ID}/messages",
        data=json.dumps({"messaging_product": "whatsapp", "to": to, "type": "text", "text": {"body": text[:4000]}}).encode(),
        headers={"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"})
    try:
        urllib.request.urlopen(req, timeout=30).read()
    except Exception as e:
        print("send failed:", e, flush=True)


def refresh_map():
    repo = E("PRIVATE_REPO", "")
    try:
        req = urllib.request.Request(f"https://api.github.com/repos/{repo}/contents/pids/http/location_map.csv",
                                     headers={"Authorization": f"Bearer {E('GH_TOKEN','')}", "Accept": "application/vnd.github.raw"})
        data = urllib.request.urlopen(req, timeout=30).read()
        os.makedirs(os.path.dirname(MAP), exist_ok=True)
        open(MAP, "wb").write(data)
    except Exception as e:
        print("map refresh failed, using cache:", e, flush=True)


def handle_text(sender, text):
    low = text.strip().lower()
    if low in ("help", "hi", "hello", "?"):
        return send(sender, HELP)
    if low == "status":
        if not state["running"]:
            return send(sender, "😴 *Idle* · nothing running.")
        q = f"\n⏳ {jobs.qsize()} queued" if jobs.qsize() else ""
        return send(sender, f"🏃 *Running*\n{state['running']}{q}")
    refresh_map()
    rows, unknown = parse(text, load_map(MAP))
    if not rows:
        return send(sender, "🤔 *No known locations found.*" + (f"\nUnknown: {', '.join(unknown)}" if unknown else "") + "\n\n" + HELP)
    if len(rows) > MAX_STORES:
        return send(sender, f"⚠️ *Too many stores*\n{len(rows)} is over the limit of {MAX_STORES}. Send fewer.")
    jid = time.strftime("%Y%m%d-%H%M%S")
    d = os.path.join(BASE, "state", f"adhoc-{jid}")
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "stores.txt"), "w") as f:
        f.writelines(f"{r['id']} {r['lat']} {r['lon']}\n" for r in rows)
    ahead = jobs.qsize() + (1 if state["running"] else 0)
    msg = f"📥 *Queued* · `{jid}`\n📍 {len(rows)} stores" + (f"\n⏳ {ahead} job(s) ahead" if ahead else "")
    if unknown:
        msg += f"\n⚠️ Skipped unknown: {', '.join(unknown[:10])}"
    send(sender, msg)
    jobs.put((sender, jid, d, len(rows)))


def worker():
    while True:
        sender, jid, d, n = jobs.get()
        state["running"] = f"{jid} ({n} stores)"
        send(sender, f"🚀 *Started* · `{jid}`\n📍 {n} stores\nI'll message you when the CSV is ready.")
        t0 = time.time()
        try:
            p = subprocess.run([os.path.join(BASE, "run_adhoc.sh"), d, jid], capture_output=True, text=True,
                               timeout=int(E("ADHOC_TIMEOUT", "21600")))
            out = [l for l in p.stdout.splitlines() if l.strip()]
            url = next((l for l in reversed(out) if l.startswith("https://")), "")
            took = fmt_dur(time.time() - t0)
            if p.returncode == 0 and url:
                send(sender, f"✅ *Done* · `{jid}`\n📍 {n} stores · ⏱️ {took}\n\n📄 CSV: {url}\n_Open while signed in to GitHub._")
            else:
                tail = "\n".join((p.stdout + p.stderr).splitlines()[-4:])
                send(sender, f"❌ *Failed* · `{jid}`\nExit {p.returncode} after {took}\n```{tail}```"
                     + (f"\n📄 Partial CSV: {url}" if url else ""))
        except Exception as e:
            send(sender, f"❌ *Error* · `{jid}`\n{e}")
        state["running"] = None


class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def do_GET(self):  # Meta webhook verification
        from urllib.parse import urlparse, parse_qs
        q = parse_qs(urlparse(self.path).query)
        ok = q.get("hub.mode") == ["subscribe"] and VERIFY and hmac.compare_digest(q.get("hub.verify_token", [""])[0], VERIFY)
        self.send_response(200 if ok else 403); self.end_headers()
        if ok: self.wfile.write(q["hub.challenge"][0].encode())

    def do_POST(self):
        body = self.rfile.read(min(int(self.headers.get("Content-Length", 0)), 1 << 20))
        sig = self.headers.get("X-Hub-Signature-256", "")
        want = "sha256=" + hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()
        if not SECRET or not hmac.compare_digest(sig, want):
            self.send_response(403); self.end_headers(); return
        self.send_response(200); self.end_headers()  # ack fast; Meta retries otherwise
        try:
            for e in json.loads(body).get("entry", []):
                for c in e.get("changes", []):
                    for m in c.get("value", {}).get("messages", []):
                        if m["id"] in seen: continue
                        seen.add(m["id"])
                        sender = m.get("from", "")
                        if sender not in ALLOWED:
                            print("ignored non-allowed sender", flush=True); continue
                        if m.get("type") == "text":
                            threading.Thread(target=handle_text, args=(sender, m["text"]["body"]), daemon=True).start()
        except Exception as ex:
            print("bad payload:", ex, flush=True)


if __name__ == "__main__":
    if not (TOKEN and PHONE_ID and VERIFY and SECRET and ALLOWED):
        sys.exit("Set WA_TOKEN, WA_PHONE_ID, WA_VERIFY_TOKEN, WA_APP_SECRET, WA_ALLOWED in /etc/blinkit-crawl.env")
    threading.Thread(target=worker, daemon=True).start()
    ThreadingHTTPServer(("127.0.0.1", int(E("WA_PORT", "8787"))), H).serve_forever()
