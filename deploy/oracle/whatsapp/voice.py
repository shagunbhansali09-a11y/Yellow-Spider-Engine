"""Yellow Spider's voice: every client-facing string and WhatsApp interactive payload. Pure functions, no network, no AI."""
import difflib, re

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


def greeting(name, hour):
    part = "Good morning" if hour < 12 else "Good afternoon" if hour < 17 else "Good evening"
    return f"{part}, {name}" if name else part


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


def eta_seconds(n_stores, n_prids, per_store=14.0):
    """Rough run time. per_store = seconds per store for a full 116-product pass (measured ~14 s with 6 workers)."""
    share = (n_prids / FULL_PRIDS) if n_prids else 1.0
    return n_stores * max(2.0, per_store * share)


# ---- Cloud API payloads ---------------------------------------------------------------------------
def _clip(s, n):
    return s if len(s) <= n else s[:n - 1] + "…"


def buttons(to, body, btns):
    """Up to 3 reply buttons: btns = [(id, title)]; titles max 20 chars."""
    return {"messaging_product": "whatsapp", "to": to, "type": "interactive", "interactive": {
        "type": "button", "body": {"text": body[:1024]},
        "action": {"buttons": [{"type": "reply", "reply": {"id": i, "title": _clip(t, 20)}} for i, t in btns[:3]]}}}


def list_msg(to, body, button, rows, title="Pick one"):
    """Pick-list: rows = [(id, title, description)], up to 10; title max 24, description max 72."""
    return {"messaging_product": "whatsapp", "to": to, "type": "interactive", "interactive": {
        "type": "list", "body": {"text": body[:1024]},
        "action": {"button": _clip(button, 20), "sections": [{"title": _clip(title, 24), "rows": [
            {"id": i, "title": _clip(t, 24), **({"description": _clip(d, 72)} if d else {})} for i, t, d in rows[:10]]}]}}}


MENU_ROWS = [("m:new", "✅ New price check", "Quick picks: 1 per city, regions, dense areas"),
             ("m:cities", "📍 Pick a city", "Tap a city to crawl all its stores"),
             ("m:again", "🔁 Run last again", "Same request as your previous crawl"),
             ("m:favs", "⭐ Favourites", "Your saved crawls"),
             ("m:last", "📊 Last report", "Re-read your most recent result"),
             ("m:sched", "⏰ Schedules", "Daily price checks on autopilot"),
             ("m:help", "❓ Everything I understand", "Filters, shortcuts, examples")]
QUICK = [("1 per city", "1 store per city", "Fast pulse of every city"), ("3 per city", "3 stores per city", "Wider spread"),
         ("region north", "Region North", None), ("region south", "Region South", None), ("region east", "Region East", None),
         ("region west", "Region West", None), ("region central", "Region Central", None),
         ("top 5 dense", "Top 5 dense areas", "Where Blinkit is thickest"), ("random 50", "Random 50 stores", "Unbiased sample")]


def menu(to, name, hour):
    body = (f"{greeting(name, hour)}. {BRAND} here. I check how your prices are really showing on Blinkit.\n"
            "Where shall we look? Tap below, or just type a request.")
    return list_msg(to, body, "Open menu", MENU_ROWS, "Yellow Spider")


def quick_menu(to):
    rows = [(f"q:{s}", t, d) for s, t, d in QUICK] + [("q:custom", "✍️ Type my own", "e.g. pune prid 476608")]
    return list_msg(to, "Where should I check? You can add filters on the next step.", "Choose", rows, "New crawl")


def city_menu(to, cities):
    """cities: [(name, n_stores)] top first."""
    rows = [(f"q:{c}", c.title(), f"{n} stores") for c, n in cities[:9]] + [("q:custom", "✍️ Type my own", "several cities, filters…")]
    return list_msg(to, "Which city?", "Choose", rows, "Cities")


def confirm_card(to, name, plan):
    """plan: dict(n, n_prids, eta, notes, label)"""
    lines = [f"*{plan['label']}*", f"📍 {plan['n']} store{'s' if plan['n'] != 1 else ''}"]
    lines.append(f"🛒 {plan['n_prids']} product{'s' if plan['n_prids'] != 1 else ''}" if plan["n_prids"] else f"🛒 All {FULL_PRIDS} products")
    lines.append(f"⏱️ ~{fmt_dur(plan['eta'])}")
    if plan.get("notes"):
        lines.append("🎯 " + " · ".join(plan["notes"]))
    if plan.get("skipped"):
        lines.append(f"⚠️ Skipped: {', '.join(plan['skipped'][:6])}")
    body = (f"Here's the plan{', ' + name if name else ''}:\n\n" + "\n".join(lines))
    return buttons(to, body, [("go", "▶️ Start"), ("edit", "✏️ Edit"), ("x", "✖ Cancel")])


def plan_label(spec, cities):
    """Short headline for a request: the city if only one, else the spec itself."""
    if len(cities) == 1:
        return next(iter(cities)).title()
    return spec if len(spec) <= 60 else spec[:57] + "…"


def progress_text(done, n, elapsed, eta_left):
    pct = 100 * done // n if n else 0
    left = f" · ~{fmt_dur(eta_left)} left" if eta_left else ""
    return f"{bar(pct)} {pct}%\n{done}/{n} stores · {fmt_dur(elapsed)} in{left}"


def done_text(name, title, took, lines, tail):
    head = f"📋 *{title} checked in {fmt_dur(took)}*" + (f", {name}" if name else "")
    return "\n".join([head, *lines, tail])


# ---- did-you-mean (stdlib difflib, no AI) ------------------------------------------------------------
KEYWORDS = set("""crawl run per city cities each every random sample state region north south east west central northeast pin pincode
prefix area areas top dense densest nearest closest near within around brand pack size stock discount over above prid prids xlsx excel
target store stores save delete again repeat help status progress cancel all day daily schedule schedules groups group favourite favourites
favorites fav last menu hello hi hey the and for with only more than least from this that please show give crawl mall""".split())
import nlu
KEYWORDS |= nlu.WORDS | set(nlu.PARENTS)


def suggest(text, vocab):
    """Words in text that look like typos of a vocabulary word. -> [(token, match)] (fuzzy, case-insensitive)."""
    words = {w for v in vocab for w in re.findall(r"[a-z]+", v.lower()) if len(w) >= 4}
    out, seen = [], set()
    for tok in re.findall(r"[a-z]{4,}", re.sub(r"[23456789CFGHJMPQRVWX]{4,8}\+[23456789CFGHJMPQRVWX]{2,3}", " ", text, flags=re.I).lower()):
        if tok in words or tok in KEYWORDS or tok in seen:
            continue
        seen.add(tok)
        m = difflib.get_close_matches(tok, words, n=1, cutoff=0.8)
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
