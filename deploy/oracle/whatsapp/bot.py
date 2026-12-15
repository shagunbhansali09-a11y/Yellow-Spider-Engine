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
HELP = ("Send locations to crawl, e.g.\n900001 900002\n6JWRCWRV+HR4\nthiruvananthapuram\n"
        f"IDs, plus codes and city names can be mixed (max {MAX_STORES} stores). 'status' shows the current run.")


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
        return send(sender, f"Running: {state['running']}" if state["running"] else "Idle.") if jobs.qsize() == 0 else \
            send(sender, f"Running: {state['running']}; {jobs.qsize()} queued.")
    refresh_map()
    rows, unknown = parse(text, load_map(MAP))
    if not rows:
        return send(sender, "No known locations found." + (f" Unknown: {', '.join(unknown)}" if unknown else "") + "\n" + HELP)
    if len(rows) > MAX_STORES:
        return send(sender, f"{len(rows)} stores is over the limit of {MAX_STORES}. Send fewer.")
    jid = time.strftime("%Y%m%d-%H%M%S")
    d = os.path.join(BASE, "state", f"adhoc-{jid}")
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "stores.txt"), "w") as f:
        f.writelines(f"{r['id']} {r['lat']} {r['lon']}\n" for r in rows)
    ahead = jobs.qsize() + (1 if state["running"] else 0)
    msg = f"Queued job {jid}: {len(rows)} stores" + (f" ({ahead} ahead)" if ahead else "") + "."
    if unknown:
        msg += f"\nSkipped unknown: {', '.join(unknown[:10])}"
    send(sender, msg)
    jobs.put((sender, jid, d, len(rows)))


def worker():
    while True:
        sender, jid, d, n = jobs.get()
        state["running"] = f"{jid} ({n} stores)"
        send(sender, f"Started job {jid} ({n} stores).")
        t0 = time.time()
        try:
            p = subprocess.run([os.path.join(BASE, "run_adhoc.sh"), d, jid], capture_output=True, text=True,
                               timeout=int(E("ADHOC_TIMEOUT", "21600")))
            out = [l for l in p.stdout.splitlines() if l.strip()]
            url = next((l for l in reversed(out) if l.startswith("https://")), "")
            mins = (time.time() - t0) / 60
            if p.returncode == 0 and url:
                send(sender, f"Finished job {jid} in {mins:.0f} min.\nCSV: {url}\n(open while signed in to GitHub)")
            else:
                tail = "\n".join((p.stdout + p.stderr).splitlines()[-4:])
                send(sender, f"Job {jid} FAILED (exit {p.returncode}) after {mins:.0f} min.\n{tail}"
                     + (f"\nPartial CSV: {url}" if url else ""))
        except Exception as e:
            send(sender, f"Job {jid} error: {e}")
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
