#!/usr/bin/env python3
"""WhatsApp Cloud API webhook -> one-off Blinkit crawl. Standard library only.
Listens on 127.0.0.1:WA_PORT; expose it with Tailscale Funnel (see README)."""
import glob, hashlib, hmac, json, os, queue, re, shutil, signal, subprocess, sys, threading, time, urllib.request
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import analysis, cmds, nlu, voice
from geo import Geocoder
from parse import RE_BRAND, area_names, load_map, parse_request
from store import Store

E = os.environ.get
BASE = E("CRAWL_DIR", "/opt/blinkit-crawl")
TOKEN, PHONE_ID = E("WA_TOKEN", ""), E("WA_PHONE_ID", "")
VERIFY, SECRET = E("WA_VERIFY_TOKEN", ""), E("WA_APP_SECRET", "")
USERS = voice.parse_users(E("WA_ALLOWED", ""))  # "919111:Asha,919222:Ravi" (names optional) -> {number: name}
BRANDS = voice.parse_brands(E("WA_ALLOWED", ""))  # optional third field: default brand for that number
ALLOWED = set(USERS)
CONFIRM = E("WA_CONFIRM", "1") != "0"  # confirm card before every crawl a person types or taps (scheduled ones skip it)
METRICS = E("WA_METRICS", analysis.DEFAULT_METRICS)  # price-audit headline segments, in order (see analysis.PRODUCT_SEGMENTS)
TOP_PRODUCTS = int(E("WA_TOP_PRODUCTS", "3"))  # products listed in the Done message (all are in the file)
PER_STORE = float(E("ADHOC_SEC_PER_STORE", "14"))  # seconds per store for a full pass, drives the ETA
PROFILE = {}  # sender -> WhatsApp profile name, fallback when WA_ALLOWED has no name
pending = {}  # sender -> {"kind": "confirm"|"fix", "spec": str, "t": float}
MAX_STORES = int(E("ADHOC_MAX_STORES", "400"))
IST = timezone(timedelta(hours=5, minutes=30))
KEEP_DAYS = int(E("ADHOC_KEEP_DAYS", "30"))
MAP = os.path.join(BASE, "state", "location_map.csv")
jobs, seen, state = queue.Queue(), set(), {"running": None, "proc": None, "cancel": False}
GEO = Geocoder(os.path.join(BASE, "state", "landmarks.json"))
DB = Store(os.path.join(BASE, "state", "bot_state.json"))
CATALOG = nlu.Catalog(os.path.join(BASE, "state", "catalog.csv"))  # PRID <-> product names, learned from finished crawls
HELP = ("🕷️ *Yellow Spider* · Blinkit price crawler\n\n"
        "*Shortcuts*\n"
        "• `menu` tap-through menu · `again` repeat your last crawl (or reply *again* to any result)\n"
        "• `fav` ⭐ saves your last crawl · `favs` lists them · `fav 2` runs one\n\n"
        "*What to crawl* (mix freely)\n"
        "• Store IDs `900001`, plus codes `6JWRCWRV+HR4`, cities `pune mumbai`\n"
        "• Saved groups (see below)\n\n"
        "*Just talk to me*\n"
        "• `saffola gold 1l blr hyd chennai` · `parachute 600ml delhi ncr` · `marico all metros` · `oats at 199 everywhere`\n"
        "• Hinglish works (`rate`, `mein`, `kya hai`), so do typos. `same as yesterday` re-runs. Send an Excel/CSV of product names with `top 10 cities`.\n"
        "• Images and voice notes aren't supported yet.\n\n"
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


fmt_dur = voice.fmt_dur


def post(payload):
    """POST one message to the Cloud API. Returns the message id (wamid) or None."""
    req = urllib.request.Request(
        f"https://graph.facebook.com/v21.0/{PHONE_ID}/messages", data=json.dumps(payload).encode(),
        headers={"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"})
    try:
        return json.load(urllib.request.urlopen(req, timeout=30))["messages"][0]["id"]
    except Exception as e:
        print("send failed:", e, flush=True)


def send(to, text):
    return post({"messaging_product": "whatsapp", "to": to, "type": "text", "text": {"body": text[:4000]}})


def name_of(sender):
    n = USERS.get(sender) or PROFILE.get(sender, "")
    return n.split()[0] if n else ""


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


def label_map(rows):
    """location id -> 'Area, City' (or just the city when the map has no area data)."""
    out = {}
    for r in rows:
        a = (r.get("locality") or r.get("neighbourhood") or "").strip()
        out[r["id"]] = f"{a}, {r['city'].strip().title()}" if a else r["city"].strip().title()
    return out


def vocab(rows):
    v = {r["city"].strip().lower() for r in rows} | set(DB.d["groups"]) | nlu.vocab_words(CATALOG)
    for r in rows:
        v.update(area_names(r))
    return v


def start_job(sender, spec, scheduled=False, confirmed=False, skipped=None):
    """Parse a crawl request. People get a did-you-mean (typos) and a confirm card first; scheduled runs go straight in."""
    if not confirmed:
        refresh_map()
    rows = load_map(MAP)
    if not scheduled and not confirmed:
        fixes = voice.suggest(spec, vocab(rows))
        if fixes:
            pending[sender] = {"kind": "fix", "spec": voice.apply_fixes(spec, fixes), "t": time.time()}
            return post(voice.did_you_mean(sender, fixes))
    target = None
    if not confirmed:  # plain-language message -> request grammar (idempotent on text already in the grammar)
        nl = nlu.rewrite(spec, rows, CATALOG)
        if not nl["spec"]:
            return post(voice.menu(sender, name_of(sender), now_ist().hour))
        spec = nl["spec"]
    eff, dflt = spec, BRANDS.get(sender)  # a client's default brand applies unless they name a brand or say "all brands"
    if re.search(r"\ball brands\b", eff, re.I):
        eff, dflt = re.sub(r"\ball brands\b", " ", eff, flags=re.I), None
    elif dflt and not RE_BRAND.search(eff):
        eff += f" brand {dflt}"
    else:
        dflt = None
    req = parse_request(eff, rows, DB.d["groups"], geocode=GEO)
    req["unknown"] = list(req["unknown"]) + list(skipped or [])
    if dflt:
        req["notes"] = [n + " (your default)" if n.startswith("brand ") else n for n in req["notes"]]
    if req["bad"]:
        return send(sender, "⚠️ " + "\n".join(req["bad"]))
    sel = req["stores"]
    if not sel:
        send(sender, "🤔 *No known locations found for that.*" + (f"\nUnknown: {', '.join(req['unknown'])}" if req["unknown"] else "")
             + "\nTry a city name, a store ID or a plus code. Here are some quick picks:")
        return post(voice.quick_menu(sender))
    if len(sel) > MAX_STORES:
        return send(sender, f"⚠️ *Too many stores*\n{len(sel)} is over the limit of {MAX_STORES}. Add a filter, e.g. `1 per city` or `random 100`.")
    cities = {r["city"].strip().lower() for r in sel}
    PENDING_SKIP[sender] = list(skipped or [])
    if CONFIRM and not scheduled and not confirmed:
        pending[sender] = {"kind": "confirm", "spec": spec, "t": time.time()}
        return post(voice.confirm_card(sender, name_of(sender), {
            "n": len(sel), "n_prids": len(req["prids"]), "eta": voice.eta_seconds(len(sel), len(req["prids"]), PER_STORE),
            "notes": req["notes"], "label": voice.plan_label(spec.strip(), cities), "skipped": req["unknown"]}))
    jid = time.strftime("%Y%m%d-%H%M%S")
    d = os.path.join(BASE, "state", f"adhoc-{jid}")
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "stores.txt"), "w") as f:
        f.writelines(f"{r['id']} {r['lat']} {r['lon']}\n" for r in sel)
    if req["prids"]:
        open(os.path.join(d, "prids.custom"), "w").write("\n".join(req["prids"]) + "\n")
    rf = os.path.join(d, "rowfilter.json")
    if os.path.exists(rf): os.remove(rf)  # same-second job ids share a folder; never inherit a stale filter
    if req["rowfilter"]:
        with open(rf, "w") as f: json.dump(req["rowfilter"], f)
    if not scheduled:
        DB.d["last"][sender] = {"spec": spec.strip(), "summary": DB.d["last"].get(sender, {}).get("summary", "")}; DB.save()
    ahead = jobs.qsize() + (1 if state["running"] else 0)
    msg = f"📥 *Queued* · `{jid}`" + (" (scheduled)" if scheduled else "") + f"\n📍 {len(sel)} stores"
    if req["notes"]:
        msg += "\n🎯 " + " · ".join(req["notes"])
    if ahead:
        msg += f"\n⏳ {ahead} job(s) ahead"
    if req["unknown"]:
        msg += f"\n⚠️ Skipped unknown: {', '.join(req['unknown'][:10])}"
    send(sender, msg)
    title = next(iter(cities)).title() if len(cities) == 1 else f"{len(sel)} stores"
    jobs.put({"sender": sender, "jid": jid, "dir": d, "n": len(sel), "xlsx": req["xlsx"], "ids": [r["id"] for r in sel],
              "city": city_map(sel), "labels": label_map(sel), "spec": spec.strip(), "title": title, "n_prids": len(req["prids"]),
              "target": req["target"]})


def done_count(jid):
    done = set()
    for p in glob.glob(os.path.join(BASE, "out", f"adhoc-{jid}", "rows-*.csv")):
        try:
            done.update(r["location_id"] for r in analysis.read_rows(p))
        except Exception:
            pass
    return len(done)


def progress_text():
    j = state["running"]
    if not j:
        return "😴 *Idle* · nothing running."
    d, n, el = done_count(j["jid"]), j["n"], time.time() - j["t0"]
    left = el / d * (n - d) if d and d < n else 0
    return f"🏃 *Running* `{j['jid']}`\n" + voice.progress_text(d, n, el, left)


STEP = int(E("WA_PROGRESS_STEP", "10"))  # progress ping every N percent


def next_mark(pct, sent, step=STEP):
    """Highest not-yet-announced multiple of step (below 100) that pct has reached, else None. Skipped marks count as announced."""
    hit = [m for m in range(step, 100, step) if pct >= m and m not in sent]
    sent.update(hit)
    return hit[-1] if hit else None


def ticker(job, stop):
    """Progress pings every 10% for bigger runs (one message per step; WhatsApp can't edit sent messages, so a fast jump posts only the latest)."""
    if job["n"] < 8:
        return
    sent = set(); t0 = time.time()
    while not stop.wait(30):
        d = done_count(job["jid"]); pct = 100 * d // job["n"]
        if next_mark(pct, sent) is not None:
            el = time.time() - t0
            send(job["sender"], "🕷️ " + voice.progress_text(d, job["n"], el, el / d * (job["n"] - d) if d else 0))


def handle_text(sender, text, ctx=None):
    """ctx: id of the message the person replied to (replying 'again' to an old result re-runs it)."""
    try:
        if not os.path.exists(MAP):
            refresh_map()
        _handle(sender, text, ctx)
    except Exception as e:
        print("handler error:", e, flush=True)
        send(sender, f"❌ Something broke: {e}")


def handle_action(sender, aid):
    """A tapped button or list row."""
    try:
        if not os.path.exists(MAP):
            refresh_map()
        _action(sender, aid)
    except Exception as e:
        print("action error:", e, flush=True)
        send(sender, f"❌ Something broke: {e}")


def _action(sender, aid):
    if aid in ("go", "edit", "x", "fix:y", "fix:n"):
        p = pending.pop(sender, None)
        if not p or time.time() - p["t"] > 1800:
            return send(sender, "⌛ That one expired. Send your request again, or type `menu`.")
        if aid == "go": return start_job(sender, p["spec"], confirmed=True, skipped=PENDING_SKIP.pop(sender, None))
        if aid == "fix:y": return start_job(sender, p["spec"])
        if aid == "fix:n": return send(sender, "No problem. Send it again with the spelling you want.")
        if aid == "edit": return send(sender, f"✏️ Send the request again with your changes. I started from:\n`{p['spec']}`")
        return send(sender, "👍 Nothing started. Type `menu` whenever you're ready.")
    if aid == "m:new": return post(voice.quick_menu(sender))
    if aid == "m:cities":
        cnt = {}
        for r in load_map(MAP): cnt[r["city"].strip().lower()] = cnt.get(r["city"].strip().lower(), 0) + 1
        return post(voice.city_menu(sender, sorted(cnt.items(), key=lambda kv: -kv[1])))
    if aid.startswith("m:"):
        return _handle(sender, {"m:again": "again", "m:favs": "favs", "m:last": "last", "m:sched": "schedules", "m:help": "help"}.get(aid, "menu"))
    if aid == "q:custom":
        return send(sender, "✍️ Tell me what to crawl, e.g.\n`pune mumbai in stock`\n`region south prid 476608 discount > 10%`\n`help` shows every filter.")
    if aid.startswith("q:"): return start_job(sender, aid[2:])
    if aid.startswith("f:"): return _handle(sender, f"fav {aid[2:]}")


def _handle(sender, text, ctx=None):
    it = nlu.intent(text)  # "Hi!", "same as yesterday", "run again" (before cmds: "run the same..." would read as `run <spec>`)
    c = (it, {}) if it else cmds.command(text)
    if c is None:
        return start_job(sender, text)
    name, a = c
    if name == "help": return send(sender, HELP)
    if name == "menu":
        return post(voice.menu(sender, name_of(sender), now_ist().hour))
    if name == "again":
        spec = DB.d["msgspec"].get(ctx) if ctx else None
        spec = spec or DB.d["last"].get(sender, {}).get("spec")
        if not spec: return send(sender, "Nothing to repeat yet. Type `menu` to start your first crawl.")
        return start_job(sender, spec)
    if name == "last":
        s = DB.d["last"].get(sender, {}).get("summary")
        return send(sender, s or "No finished crawls yet. Type `menu` to start one.")
    if name == "fav":
        spec = DB.d["msgspec"].get(ctx) if ctx else None
        spec = spec or DB.d["last"].get(sender, {}).get("spec")
        if not spec: return send(sender, "Run a crawl first, then send ⭐ to save it.")
        fav = DB.d["favs"].setdefault(sender, [])
        if spec not in fav:
            if len(fav) >= 9: fav.pop(0)
            fav.append(spec)
        DB.save()
        return send(sender, f"⭐ Saved as favourite {fav.index(spec) + 1}: `{spec}`\nRun it with `fav {fav.index(spec) + 1}` or from the menu.")
    if name == "favs":
        fav = DB.d["favs"].get(sender, [])
        if not fav: return send(sender, "No favourites yet. After a crawl, reply ⭐ to save it.")
        return post(voice.list_msg(sender, "Your favourites. Tap one to run it.", "Choose", [(f"f:{i}", f"⭐ Favourite {i}", spec) for i, spec in enumerate(fav, 1)], "Favourites"))
    if name == "runfav":
        fav = DB.d["favs"].get(sender, [])
        if not 1 <= a["n"] <= len(fav): return send(sender, "No such favourite. `favs` lists yours.")
        return start_job(sender, fav[a["n"] - 1])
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


XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def send_document(to, path, name, mime=XLSX):
    """Upload a file to WhatsApp media and send it as a document (stdlib multipart). Returns the wamid or None."""
    b = "----ys" + os.urandom(8).hex()
    def part(k, v): return f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
    body = part("messaging_product", "whatsapp") + part("type", mime)
    body += (f'--{b}\r\nContent-Disposition: form-data; name="file"; filename="{name}"\r\n'
             f"Content-Type: {mime}\r\n\r\n").encode() + open(path, "rb").read() + f"\r\n--{b}--\r\n".encode()
    try:
        req = urllib.request.Request(f"https://graph.facebook.com/v21.0/{PHONE_ID}/media", data=body,
                                     headers={"Authorization": f"Bearer {TOKEN}", "Content-Type": f"multipart/form-data; boundary={b}"})
        mid = json.load(urllib.request.urlopen(req, timeout=120))["id"]
        return post({"messaging_product": "whatsapp", "to": to, "type": "document", "document": {"id": mid, "filename": name}})
    except Exception as e:
        print("document send failed:", e, flush=True)
        return None


UNSUPPORTED = ("🙏 I can't read images or voice notes yet. Please type it instead, e.g. `saffola gold 1l mumbai`. "
               "You can also send an Excel or CSV of product names. Here's the menu:")
PENDING_SKIP = {}  # sender -> product names from an upload that matched nothing (shown on the confirm card)


def handle_unsupported(sender):
    """Image, voice note, video, sticker: say so politely and open the menu."""
    try:
        send(sender, UNSUPPORTED)
        post(voice.menu(sender, name_of(sender), now_ist().hour))
    except Exception as e:
        print("unsupported handler error:", e, flush=True)


def fetch_media(media_id):
    """Download a WhatsApp media file (two calls: id -> url -> bytes, both with the token)."""
    auth = {"Authorization": f"Bearer {TOKEN}"}
    meta = json.load(urllib.request.urlopen(urllib.request.Request(f"https://graph.facebook.com/v21.0/{media_id}", headers=auth), timeout=30))
    return urllib.request.urlopen(urllib.request.Request(meta["url"], headers=auth), timeout=60).read(5 << 20)


def handle_document(sender, doc):
    """A forwarded Excel/CSV of product names (+ optional caption like 'check these in top 10 cities')."""
    try:
        fn = doc.get("filename", "")
        if not re.search(r"\.(xlsx|xlsm|csv|tsv|txt)$", fn, re.I):
            return handle_unsupported(sender)
        names = nlu.read_names(fetch_media(doc["id"]), fn)
        if not names:
            return send(sender, "🤔 I couldn't find product names in that file. Put one name per row, with a header like `product`.")
        extra, miss = nlu.names_to_spec(names, CATALOG)
        if not os.path.exists(MAP): refresh_map()
        cap = nlu.rewrite(doc.get("caption", ""), load_map(MAP), CATALOG)["spec"]
        if not cap: return send(sender, f"📎 Got {len(names)} products. Which cities? Reply with the same file caption, e.g. `top 10 cities` or `mumbai delhi`.")
        start_job(sender, f"{cap} {extra}".strip(), confirmed=False, skipped=miss)
    except Exception as e:
        print("document error:", e, flush=True)
        send(sender, f"❌ Couldn't read that file: {e}")


def finish_ok(job, took, csvp, url):
    """Price-consistency snapshot first, then the files as WhatsApp documents (store x product detail, per-product summary)."""
    sender, jid = job["sender"], job["jid"]
    det = csvp[:-4] + "-prices.csv"; summ = csvp[:-4] + "-products.csv"
    try:
        res = analysis.audit(csvp, job["labels"], job["ids"])
        analysis.write_audit(res, det, summ)
        lines = analysis.audit_lines(res, METRICS, TOP_PRODUCTS)
        if job.get("target"):
            tl = analysis.target_line(csvp, job["target"], set(job["ids"]))
            if tl: lines.insert(0, tl)
        try: CATALOG.learn(csvp)
        except Exception as e: print("catalog learn failed:", e, flush=True)
    except Exception as e:
        print("audit failed:", e, flush=True)
        lines = [f"📍 {job['n']} stores crawled"]; det = csvp; summ = None
    tail = "📎 Two files attached: every store, and one row per product. Stores that differ come first." + (" Excel next." if job["xlsx"] else "") + "\nReply *again* to re-run, ⭐ to save."
    text = voice.done_text(name_of(sender), job["title"], took, lines, tail)
    DB.d["last"][sender] = {"spec": job["spec"], "summary": text}; DB.save()
    DB.remember_msg(send(sender, text), job["spec"])
    day = datetime.now(IST).strftime("%d%b").lower()
    slug = re.sub(r"[^a-z0-9]+", "-", job["title"].lower()).strip("-")
    base = f"yellow-spider-{slug}-{day}"
    if os.path.exists(det):
        wamid = send_document(sender, det, base + "-stores.csv", "text/csv")
        if wamid: DB.remember_msg(wamid, job["spec"])
        elif url: send(sender, f"ℹ️ Couldn't attach the file. Download: {url}")
        if summ and os.path.exists(summ): send_document(sender, summ, base + "-products.csv", "text/csv")
    elif url:
        send(sender, f"📄 File: {url}")
    if job["xlsx"] and os.path.exists(det):
        xp = det[:-4] + ".xlsx"
        if not analysis.make_xlsx(det, xp, job["city"]):
            send(sender, "ℹ️ Excel needs `python3-openpyxl` on the server. The CSVs above have everything.")
        elif not send_document(sender, xp, base + ".xlsx"):
            send(sender, "ℹ️ Couldn't send the Excel file. The CSVs above have everything.")


def worker():
    while True:
        job = jobs.get()
        sender, jid, d, n = job["sender"], job["jid"], job["dir"], job["n"]
        state["running"] = {"jid": jid, "n": n, "t0": time.time()}; state["cancel"] = False
        eta = voice.fmt_dur(voice.eta_seconds(n, job.get("n_prids", 0), PER_STORE))
        send(sender, f"🚀 *Started* · `{jid}`\n📍 {n} stores · ~{eta}\nI'll send the file right here. `progress` shows how far, `cancel` stops it.")
        t0 = time.time()
        stop = threading.Event()
        threading.Thread(target=ticker, args=(job, stop), daemon=True).start()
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
                finish_ok(job, time.time() - t0, csvp, url)
            else:
                tail = "\n".join(outtxt.splitlines()[-4:])
                send(sender, f"❌ *Failed* · `{jid}`\nExit {pr.returncode} after {took}\n```{tail}```"
                     + (f"\n📄 Partial CSV: {url}" if url else ""))
        except Exception as e:
            send(sender, f"❌ *Error* · `{jid}`\n{e}")
        stop.set()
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
                    v = c.get("value", {})
                    for ct in v.get("contacts", []):
                        PROFILE[ct.get("wa_id", "")] = (ct.get("profile") or {}).get("name", "")
                    for m in v.get("messages", []):
                        if m["id"] in seen: continue
                        seen.add(m["id"])
                        sender = m.get("from", "")
                        if sender not in ALLOWED:
                            print("ignored non-allowed sender", flush=True); continue
                        if m.get("type") == "text":
                            ctx = (m.get("context") or {}).get("id")
                            threading.Thread(target=handle_text, args=(sender, m["text"]["body"], ctx), daemon=True).start()
                        elif m.get("type") in ("image", "audio", "voice", "video", "sticker"):
                            threading.Thread(target=handle_unsupported, args=(sender,), daemon=True).start()
                        elif m.get("type") == "document":
                            d = dict(m["document"]); d["caption"] = d.get("caption", "")
                            threading.Thread(target=handle_document, args=(sender, d), daemon=True).start()
                        elif m.get("type") == "interactive":
                            i = m["interactive"]; r = i.get("button_reply") or i.get("list_reply") or {}
                            if r.get("id"):
                                threading.Thread(target=handle_action, args=(sender, r["id"]), daemon=True).start()
        except Exception as ex:
            print("bad payload:", ex, flush=True)


if __name__ == "__main__":
    if not (TOKEN and PHONE_ID and VERIFY and SECRET and ALLOWED):
        sys.exit("Set WA_TOKEN, WA_PHONE_ID, WA_VERIFY_TOKEN, WA_APP_SECRET, WA_ALLOWED in /etc/blinkit-crawl.env")
    threading.Thread(target=worker, daemon=True).start()
    threading.Thread(target=scheduler, daemon=True).start()
    ThreadingHTTPServer(("127.0.0.1", int(E("WA_PORT", "8787"))), H).serve_forever()
