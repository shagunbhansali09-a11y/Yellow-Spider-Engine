"""Yellow Spider's voice: every client-facing string and WhatsApp interactive payload. Pure functions, no network, no AI."""
import difflib, math, re

BRAND = "🕷️ *Yellow Spider*"
FULL_PRIDS = 116  # products in a full pass; scales the ETA of a run with custom prids


def parse_users(s):
    """'919111:Asha, 919222:Ravi, 919333' -> {'919111': 'Asha', '919222': 'Ravi', '919333': ''}"""
    out = {}
    for part in (s or "").split(","):
        bits = part.split(":")
        num = re.sub(r"\D", "", bits[0])
        if num:
            out[num] = bits[1].strip() if len(bits) > 1 else ""
    return out


def parse_brands(s):
    """'919111:Asha:Saffola, 919222:Ravi' -> {'919111': 'Saffola'} (optional default brand per number)."""
    out = {}
    for part in (s or "").split(","):
        bits = part.split(":")
        num = re.sub(r"\D", "", bits[0])
        if num and len(bits) > 2 and bits[2].strip():
            out[num] = bits[2].strip()
    return out


def greeting(name, hour=None):
    """Same all day: no 'Good morning' at 3 a.m. (hour is kept for callers, unused)."""
    return f"Hi {name}" if name else "Hi"


def plural(n, word):
    """plural(1, 'store') -> '1 store'; plural(116, 'product') -> '116 products'."""
    return f"{n} {word}{'' if n == 1 else 's'}"


def fmt_dur(sec):
    sec = int(sec)
    if sec < 60:
        return f"{max(sec, 1)}s"
    m, s = divmod(sec, 60)
    if m >= 60:
        return f"{m // 60}h {m % 60}m"
    return f"{m}m {s:02d}s" if m < 10 else f"{m}m"


def bar(pct, width=10):
    k = max(0, min(width, round(width * pct / 100)))
    return "▓" * k + "░" * (width - k)


SEC_PER_ITEM = 1.1  # observed: about 1.1 s per product per store; the bot refines this from finished runs
ETA_OVERHEAD = 1.5


def eta_seconds(n_stores, n_prids, per_item=SEC_PER_ITEM):
    """Run time = stores x products x seconds per item (+ a little start-up). 1 store x 116 products is about 2 minutes, 1 x 3 about 5 s."""
    return math.ceil(ETA_OVERHEAD + n_stores * (n_prids or FULL_PRIDS) * per_item)


# ---- Cloud API payloads ---------------------------------------------------------------------------
def _clip(s, n):
    return s if len(s) <= n else s[:n - 1] + "…"


def buttons(to, body, btns):
    """Up to 3 reply buttons: btns = [(id, title)]; titles max 20 chars."""
    return {"messaging_product": "whatsapp", "to": to, "type": "interactive", "interactive": {
        "type": "button", "body": {"text": body[:1024]},
        "action": {"buttons": [{"type": "reply", "reply": {"id": i, "title": _clip(t, 20)}} for i, t in btns[:3]]}}}


def list_msg(to, body, button, rows, title="Pick one", sections=None):
    """Pick-list: rows = [(id, title, description)], up to 10 in total; title max 24, description max 72.
    sections = [(section title, rows)] groups them into native WhatsApp sections instead."""
    secs = sections or [(title, rows)]
    out, left = [], 10
    for st, rs in secs:
        rs = rs[:left]; left -= len(rs)
        if rs: out.append({"title": _clip(st, 24), "rows": [
            {"id": i, "title": _clip(t, 24), **({"description": _clip(d, 72)} if d else {})} for i, t, d in rs]})
    return {"messaging_product": "whatsapp", "to": to, "type": "interactive", "interactive": {
        "type": "list", "body": {"text": body[:1024]}, "action": {"button": _clip(button, 20), "sections": out}}}


MENU_SECTIONS = [
    ("Run a Check", [("m:new", "✅ New price check", "Quick picks: 1 per city, regions, or dense areas"),
                     ("m:cities", "📍 Pick a city", "Check all Blinkit stores in a specific city"),
                     ("m:again", "🔁 Run last again", "Repeat your most recent price check")]),
    ("Saved & Automated", [("m:favs", "⭐ Saved checks", "Run your favourited store or SKU lists"),
                           ("m:sched", "⏰ Schedules", "Set up daily price checks on autopilot"),
                           ("m:last", "📊 Last report", "View your most recent price check result")]),
    ("Support", [("m:help", "❓ Help & examples", "Quick start, filters, Excel uploads, and tips")])]
MENU_ROWS = [r for _, rs in MENU_SECTIONS for r in rs]
QUICK = [("1 per city", "1 store per city", "Fast pulse of every city"), ("3 per city", "3 stores per city", "Wider spread"),
         ("region north", "Region North", None), ("region south", "Region South", None), ("region east", "Region East", None),
         ("region west", "Region West", None), ("region central", "Region Central", None),
         ("top 5 dense", "Top 5 dense areas", "Where Blinkit is thickest"), ("random 50", "Random 50 stores", "Unbiased sample")]


def welcome_text(name):
    return (f"{greeting(name)}, *Yellow Spider* here. 🕷️\n"
            "Check live Blinkit prices and stock across any city or dark store.\n"
            "Type what you need (e.g., _\"saffola gold 1l mumbai\"_) or tap below.")


def menu(to, name, hour=None):
    return list_msg(to, welcome_text(name), "Open menu", None, sections=MENU_SECTIONS)


HELP_QUICK = ("*Quick start*\n"
              "Just type what you want, like _saffola gold 1l mumbai_ or _snackible ragi chips in Kalina_.\n"
              "Say a city, an area, a landmark or a store ID, and optionally a product.\n"
              "No product named? I check the 116 Marico products.\n"
              "Reply *again* to repeat a check, or type *menu* any time.\n\n"
              "Tap a topic for more:")
HELP_SHEETS = {
    "h:loc": ("*Locations*\n"
              "• Cities: pune mumbai, or 1 per city, 3 per city\n"
              "• Areas: area Bandra, or just Santacruz West (spacing does not matter)\n"
              "• Landmarks: Kalina, Mumbai University, near Phoenix Mall mumbai 3 km. I find the nearest stores for you\n"
              "• Store IDs like 900001 or plus codes like 6JWRCWRV+HR4\n"
              "• nearest 5 6JWRCWRV+HR4 · within 10 km 6JWRCWRV+HR4\n"
              "• state maharashtra · region south · pin 560\n"
              "• top 5 dense · top 2 dense per city · random 50\n"
              "• Save a group: save north = delhi, noida. Then: check north"),
    "h:filt": ("*Filters and Excel*\n"
               "• A product name: snackible ragi chips. I look it up on Blinkit and check only the matches\n"
               "• product - ragi chips, or search for ragi chips\n"
               "• prid 12345, 67890 for exact products (fastest)\n"
               "• brand saffola · pack 1l · in stock · discount > 10%\n"
               "• target 199 shows the share of listings at ₹199\n"
               "• Add xlsx for Excel, one sheet per city\n"
               "• Send an Excel or CSV of product names with a caption like top 10 cities\n"
               "Tap Edit on any plan to change just one part of it."),
    "h:sched": ("*Schedules and runs*\n"
                "• every day 9am north runs that check daily (IST)\n"
                "• schedules lists them · unschedule 2 removes one\n"
                "• fav saves your last check · favs lists them · fav 2 runs one\n"
                "• status or progress shows how far a run is · cancel stops it · cancel all clears the queue")}


def help_card(to):
    return buttons(to, HELP_QUICK, [("h:loc", "📍 Locations"), ("h:filt", "📊 Filters & Excel"), ("h:sched", "⏰ Schedules")])


def quick_menu(to):
    rows = [(f"q:{s}", t, d) for s, t, d in QUICK] + [("q:custom", "✍️ Type my own", "e.g. pune prid 476608")]
    return list_msg(to, "Where should I check? You can add filters on the next step.", "Choose", rows, "New price check")


def city_menu(to, cities):
    """cities: [(name, n_stores)] top first."""
    rows = [(f"q:{c}", c.title(), plural(n, "store")) for c, n in cities[:9]] + [("q:custom", "✍️ Type my own", "several cities, filters…")]
    return list_msg(to, "Which city?", "Choose", rows, "Cities")


def confirm_card(to, name, plan, pid=""):
    """plan: dict(n, n_prids, eta, notes, label, matched, products). pid keeps each plan's buttons tied to that plan."""
    sfx = f":{pid}" if pid else ""
    lines = [f"*{plan['label']}*", f"📍 {plural(plan['n'], 'store')}"]
    if plan.get("matched") and plan["n_prids"]:
        lines.append(f"🛒 {plural(plan['n_prids'], 'matching product')}")
        for p in plan.get("products", [])[:3]:
            lines.append(f"   · {p['title']}" + (f" ({p['pack']})" if p.get("pack") and p["pack"] not in p["title"].lower() else ""))
    else:
        lines.append(f"🛒 {plural(plan['n_prids'], 'product')}" if plan["n_prids"] else f"🛒 All {FULL_PRIDS} products")
    lines.append(f"⏱️ ~{fmt_dur(plan['eta'])}")
    if plan.get("notes"):
        lines.append("🎯 " + " · ".join(plan["notes"]))
    if plan.get("skipped"):
        lines.append(f"⚠️ Skipped: {', '.join(plan['skipped'][:6])}")
    body = (f"Here's the plan{', ' + name if name else ''}:\n\n" + "\n".join(lines))
    return buttons(to, body, [(f"go{sfx}", "▶️ Start"), (f"edit{sfx}", "✏️ Edit"), (f"x{sfx}", "✖ Cancel")])


def plan_label(spec, cities):
    """Short headline for a request: the city if only one, else the spec itself."""
    if len(cities) == 1:
        return next(iter(cities)).title()
    return spec if len(spec) <= 60 else spec[:57] + "…"


def progress_text(done, n, elapsed, eta_left):
    pct = 100 * done // n if n else 0
    left = f" · ~{fmt_dur(eta_left)} left" if eta_left else ""
    return f"{bar(pct)} {pct}%\n{done}/{plural(n, 'store')} · {fmt_dur(elapsed)} in{left}"


def done_text(name, title, took, lines, tail):
    head = f"📋 *{title} checked in {fmt_dur(took)}*" + (f", {name}" if name else "")
    return "\n".join([head, *lines, tail])


# ---- did-you-mean (stdlib difflib, no AI) ------------------------------------------------------------
KEYWORDS = set("""crawl run per city cities each every random sample state region north south east west central northeast pin pincode
prefix area areas top dense densest nearest closest near within around brand pack size stock discount over above prid prids xlsx excel
target store stores save delete again repeat help status progress cancel all day daily schedule schedules groups group favourite favourites
favorites fav last menu hello hi hey the and for with only more than least from this that please show give crawl mall place product search""".split())
import nlu
KEYWORDS |= nlu.WORDS | set(nlu.PARENTS)


def suggest(text, vocab, known=()):
    """Words in text that look like typos of a vocabulary word. -> [(token, match)] (fuzzy, case-insensitive).
    known = place names (areas, cities) the message already matches in full, in any spacing: their words are never second-guessed,
    so "santa cruz west" is not 'corrected' to Satna."""
    import places
    _, text = places.find_names(text, known)
    words = {w for v in vocab for w in re.findall(r"[a-z]+", v.lower()) if len(w) >= 4}
    out, seen = [], set()
    for tok in re.findall(r"[a-z]{4,}", re.sub(r"[23456789CFGHJMPQRVWX]{4,8}\+[23456789CFGHJMPQRVWX]{2,3}", " ", text, flags=re.I).lower()):
        if tok in words or tok in KEYWORDS or tok in seen:
            continue
        seen.add(tok)
        m = difflib.get_close_matches(tok, words, n=1, cutoff=0.82)
        if m:
            out.append((tok, m[0]))
    return out


def apply_fixes(text, fixes):
    for tok, m in fixes:
        text = re.sub(rf"\b{re.escape(tok)}\b", m, text, flags=re.I)
    return text


def did_you_mean(to, fixes):
    tok, m = fixes[0]
    return buttons(to, f"Did you mean *{m.title()}*? I couldn't find “{tok}”.", [("fix:y", "✅ Yes"), ("fix:n", "✖ No")])
