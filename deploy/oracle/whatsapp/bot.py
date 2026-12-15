#!/usr/bin/env python3
"""WhatsApp Cloud API webhook -> one-off Blinkit crawl. Standard library only.
Listens on 127.0.0.1:WA_PORT; expose it with Tailscale Funnel (see README)."""
import glob, hashlib, hmac, json, os, queue, shutil, signal, subprocess, sys, threading, time, urllib.request
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import analysis, cmds
from geo import Geocoder
from parse import load_map, parse_request
from store import Store

E = os.environ.get
BASE = E("CRAWL_DIR", "/opt/blinkit-crawl")
TOKEN, PHONE_ID = E("WA_TOKEN", ""), E("WA_PHONE_ID", "")
VERIFY, SECRET = E("WA_VERIFY_TOKEN", ""), E("WA_APP_SECRET", "")
ALLOWED = {n.strip().lstrip("+") for n in E("WA_ALLOWED", "").split(",") if n.strip()}
MAX_STORES = int(E("ADHOC_MAX_STORES", "400"))
IST = timezone(timedelta(hours=5, minutes=30))
KEEP_DAYS = int(E("ADHOC_KEEP_DAYS", "30"))
MAP = os.path.join(BASE, "state", "location_map.csv")
jobs, seen, state = queue.Queue(), set(), {"running": None, "proc": None, "cancel": False}
GEO = Geocoder(os.path.join(BASE, "state", "landmarks.json"))
DB = Store(os.path.join(BASE, "state", "bot_state.json"))
HELP = ("🕷️ *Yellow Spider* · Blinkit price crawler\n\n"
        "*What to crawl* (mix freely)\n"
        "• Store IDs `900001`, plus codes `6JWRCWRV+HR4`, cities `pune mumbai`\n"
        "• Saved groups (see below)\n\n"
        "*Sampling*\n"
        "• `1 per city` · `3 per city`\n"
        "• `random 50`\n"
        "• `state maharashtra` · `region south` (north, south, east, west, central, northeast)\n"
        "• `pin 560` (pincode prefix) · `area Bandra, Koramangala`\n"
        "• `top 5 dense` · `top 2 dense per city` (areas with the most stores)\n"
        "• `nearest 5 6JWRCWRV+HR4` · `within 10 km 6JWRCWRV+HR4`\n"
        "• `near Phoenix Mall mumbai 3 km` (landmark radius)\n\n"
        "*Products and rows*\n"
        "• `prid 12345, 67890` only those products (much faster)\n"
        "• `brand saffola` · `pack 1l` · `in stock` · `discount > 10%`\n"
        "• add `xlsx` for Excel, one sheet per city\n\n"
        "*Groups and schedules*\n"
        "• `save north = delhi, noida, gurugram` · `crawl north` · `groups` · `delete north`\n"
        "• `every day 9am north` · `schedules` · `unschedule 2`\n\n"
        "*Runs*\n"
        "• `status` · `progress` · `cancel` · `cancel all` · `help`\n\n"
        f"Example: `region south 1 per city prid 476608 in stock`  (max {MAX_STORES} stores)")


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


def now_ist():
    return datetime.now(IST)


def city_map(rows):
    return {r["id"]: r["city"] for r in rows}


def start_job(sender, spec, scheduled=False):
    """Parse a crawl request and queue it. Returns None, or sends the reply itself."""
    refresh_map()
    rows = load_map(MAP)
    req = parse_request(spec, rows, DB.d["groups"], geocode=GEO)
    if req["bad"]:
        return send(sender, "⚠️ " + "\n".join(req["bad"]))
    sel = req["stores"]
    if not sel:
        return send(sender, "🤔 *No known locations found.*" + (f"\nUnknown: {', '.join(req['unknown'])}" if req["unknown"] else "") + "\n\n" + HELP)
    if len(sel) > MAX_STORES:
        return send(sender, f"⚠️ *Too many stores*\n{len(sel)} is over the limit of {MAX_STORES}. Add a filter, e.g. `1 per city` or `random 100`.")
    jid = time.strftime("%Y%m%d-%H%M%S")
    d = os.path.join(BASE, "state", f"adhoc-{jid}")
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "stores.txt"), "w") as f:
        f.writelines(f"{r['id']} {r['lat']} {r['lon']}\n" for r in sel)
    if req["prids"]:
        open(os.path.join(d, "prids.custom"), "w").write("\n".join(req["prids"]) + "\n")
    if req["rowfilter"]:
        json.dump(req["rowfilter"], open(os.path.join(d, "rowfilter.json"), "w"))
    ahead = jobs.qsize() + (1 if state["running"] else 0)
    msg = f"📥 *Queued* · `{jid}`" + (" (scheduled)" if scheduled else "") + f"\n📍 {len(sel)} stores"
    if req["notes"]:
        msg += "\n🎯 " + " · ".join(req["notes"])
    if ahead:
        msg += f"\n⏳ {ahead} job(s) ahead"
    if req["unknown"]:
        msg += f"\n⚠️ Skipped unknown: {', '.join(req['unknown'][:10])}"
    send(sender, msg)
    jobs.put({"sender": sender, "jid": jid, "dir": d, "n": len(sel), "xlsx": req["xlsx"], "ids": [r["id"] for r in sel],
              "city": city_map(sel)})


def progress_text():
    j = state["running"]
    if not j:
        return "😴 *Idle* · nothing running."
    done = set()
    for p in glob.glob(os.path.join(BASE, "out", f"adhoc-{j['jid']}", "rows-*.csv")):
        try:
            done.update(r["location_id"] for r in analysis.read_rows(p))
        except Exception:
            pass
    d, n, el = len(done), j["n"], time.time() - j["t0"]
    eta = f" · ~{fmt_dur(el / d * (n - d))} left" if d and d < n else ""
    return f"🏃 *Running* `{j['jid']}`\n📍 {d}/{n} stores ({100 * d // n}%) · ⏱️ {fmt_dur(el)} elapsed{eta}"


def handle_text(sender, text):
    try:
        if not os.path.exists(MAP):
            refresh_map()
        _handle(sender, text)
    except Exception as e:
        print("handler error:", e, flush=True)
        send(sender, f"❌ Something broke: {e}")


def _handle(sender, text):
    c = cmds.command(text)
    if c is None:
        return start_job(sender, text)
    name, a = c
    if name == "help": return send(sender, HELP)
    if name == "status":
        q = f"\n⏳ {jobs.qsize()} queued" if jobs.qsize() else ""
        return send(sender, progress_text() + q)
    if name == "progress": return send(sender, progress_text())
    if name in ("cancel", "cancel_all"):
        n = 0
        if name == "cancel_all":
            while True:
                try: jobs.get_nowait(); n += 1
                except queue.Empty: break
        if state["running"] and state["proc"]:
            state["cancel"] = True
            try: os.killpg(state["proc"].pid, signal.SIGTERM)
            except Exception: pass
            return send(sender, f"🛑 Cancelling `{state['running']['jid']}`" + (f" and dropped {n} queued" if n else "") + ".")
        return send(sender, f"Dropped {n} queued job(s)." if n else "Nothing to cancel.")
    if name == "save":
        if a["name"] in {r["city"].strip().lower() for r in load_map(MAP)} or a["name"] in ("help", "status", "all"):
            return send(sender, f"⚠️ `{a['name']}` is already a city or command name. Pick another group name.")
        req = parse_request(a["spec"], load_map(MAP), DB.d["groups"], geocode=GEO)
        if not req["stores"] or req["bad"]:
            return send(sender, "⚠️ That doesn't match any stores, not saved.")
        DB.d["groups"][a["name"]] = a["spec"]; DB.save()
        return send(sender, f"💾 Saved *{a['name']}* = {a['spec']}\n📍 {len(req['stores'])} stores · run it with `crawl {a['name']}`")
    if name == "unsave":
        ok = DB.d["groups"].pop(a["name"], None) is not None; DB.save()
        return send(sender, f"🗑️ Deleted *{a['name']}*." if ok else "No such group.")
    if name == "groups":
        g = DB.d["groups"]
        return send(sender, "*Saved groups*\n" + "\n".join(f"• *{k}* = {v}" for k, v in g.items()) if g else "No groups yet. Try `save north = delhi, noida`.")
    if name == "schedule":
        req = parse_request(a["spec"], load_map(MAP), DB.d["groups"], geocode=GEO)
        if not req["stores"] or req["bad"]:
            return send(sender, "⚠️ That doesn't match any stores, not scheduled.")
        i = DB.add("schedules", {"time": a["time"], "spec": a["spec"], "owner": sender, "last": ""})
        return send(sender, f"⏰ *Schedule {i}* · every day {a['time']} IST\n{a['spec']} · 📍 {len(req['stores'])} stores")
    if name == "badtime": return send(sender, "⚠️ Time not understood. Example: `every day 9am north`")
    if name == "schedules":
        s = DB.d["schedules"]
        return send(sender, "*Schedules* (IST)\n" + "\n".join(f"• {x['id']}: daily {x['time']} · {x['spec']}" for x in s) if s else "No schedules. Try `every day 9am north`.")
    if name == "unschedule":
        return send(sender, "🗑️ Removed." if DB.remove("schedules", a["id"]) else "No such schedule.")
    if name == "crawl": return start_job(sender, a["spec"])


def scheduler():
    while True:
        time.sleep(30)
        try:
            n = now_ist(); today, hm = n.strftime("%Y-%m-%d"), n.strftime("%H:%M")
            for s in list(DB.d["schedules"]):
                late = (n.hour * 60 + n.minute) - (int(s["time"][:2]) * 60 + int(s["time"][3:]))
                if s["last"] != today and 0 <= late < 60:  # missed by over an hour (VM was down) -> skip today
                    s["last"] = today; DB.save()
                    start_job(s["owner"], s["spec"], scheduled=True)
        except Exception as e:
            print("scheduler error:", e, flush=True)


def prune_old():
    cut = time.time() - KEEP_DAYS * 86400
    for p in glob.glob(os.path.join(BASE, "out", "adhoc-*")) + glob.glob(os.path.join(BASE, "state", "adhoc-*")):
        try:
            if os.path.getmtime(p) < cut: shutil.rmtree(p, ignore_errors=True)
        except OSError:
            pass


def send_document(to, path, name):
    """Upload a file to WhatsApp media and send it as a document (stdlib multipart)."""
    b = "----ys" + os.urandom(8).hex()
    def part(k, v): return f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
    body = part("messaging_product", "whatsapp") + part("type", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    body += (f'--{b}\r\nContent-Disposition: form-data; name="file"; filename="{name}"\r\n'
             "Content-Type: application/vnd.openxmlformats-officedocument.spreadsheetml.sheet\r\n\r\n").encode() + open(path, "rb").read() + f"\r\n--{b}--\r\n".encode()
    try:
        req = urllib.request.Request(f"https://graph.facebook.com/v21.0/{PHONE_ID}/media", data=body,
                                     headers={"Authorization": f"Bearer {TOKEN}", "Content-Type": f"multipart/form-data; boundary={b}"})
        mid = json.load(urllib.request.urlopen(req, timeout=120))["id"]
        req = urllib.request.Request(f"https://graph.facebook.com/v21.0/{PHONE_ID}/messages", data=json.dumps(
            {"messaging_product": "whatsapp", "to": to, "type": "document", "document": {"id": mid, "filename": name}}).encode(),
            headers={"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=30).read()
        return True
    except Exception as e:
        print("document send failed:", e, flush=True)
        return False


def worker():
    while True:
        job = jobs.get()
        sender, jid, d, n = job["sender"], job["jid"], job["dir"], job["n"]
        state["running"] = {"jid": jid, "n": n, "t0": time.time()}; state["cancel"] = False
        send(sender, f"🚀 *Started* · `{jid}`\n📍 {n} stores\nI'll message you when the CSV is ready. `progress` shows how far it is, `cancel` stops it.")
        t0 = time.time()
        try:
            pr = subprocess.Popen([os.path.join(BASE, "run_adhoc.sh"), d, jid], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                  text=True, start_new_session=True)
            state["proc"] = pr
            try:
                outtxt, _ = pr.communicate(timeout=int(E("ADHOC_TIMEOUT", "21600")))
            except subprocess.TimeoutExpired:
                os.killpg(pr.pid, signal.SIGTERM); outtxt, _ = pr.communicate()
            out = [l for l in outtxt.splitlines() if l.strip()]
            url = next((l for l in reversed(out) if l.startswith("https://")), "")
            took = fmt_dur(time.time() - t0)
            csvp = os.path.join(BASE, "out", f"adhoc-{jid}", f"adhoc-{jid}.csv")
            if state["cancel"]:
                send(sender, f"🛑 *Cancelled* · `{jid}` after {took}. No CSV was uploaded.")
            elif pr.returncode == 0 and url:
                msg = f"✅ *Done* · `{jid}`\n📍 {n} stores · ⏱️ {took}\n\n📄 CSV: {url}\n_Open while signed in to GitHub._"
                try:
                    msg += "\n\n" + analysis.summary(csvp, job["city"])
                except Exception as e:
                    print("summary failed:", e, flush=True)
                send(sender, msg)
                if job["xlsx"]:
                    xp = csvp[:-4] + ".xlsx"
                    if not analysis.make_xlsx(csvp, xp, job["city"]):
                        send(sender, "ℹ️ Excel needs `python3-openpyxl` on the server (CSV link above still works).")
                    elif not send_document(sender, xp, f"blinkit-{jid}.xlsx"):
                        send(sender, "ℹ️ Couldn't send the Excel file; use the CSV link.")
            else:
                tail = "\n".join(outtxt.splitlines()[-4:])
                send(sender, f"❌ *Failed* · `{jid}`\nExit {pr.returncode} after {took}\n```{tail}```"
                     + (f"\n📄 Partial CSV: {url}" if url else ""))
        except Exception as e:
            send(sender, f"❌ *Error* · `{jid}`\n{e}")
        state["running"] = None; state["proc"] = None
        prune_old()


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
    threading.Thread(target=scheduler, daemon=True).start()
    ThreadingHTTPServer(("127.0.0.1", int(E("WA_PORT", "8787"))), H).serve_forever()
