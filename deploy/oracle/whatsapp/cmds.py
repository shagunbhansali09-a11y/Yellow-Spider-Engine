"""Chat command grammar. Pure functions: text -> (command, args) or None."""
import re

IST_TIME = re.compile(r"^(?:every\s*day|daily|everyday)\s*(?:at\s*)?(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\s+(.+)$", re.I | re.S)
SAVE = re.compile(r"^save\s+([a-z][a-z0-9_-]{1,20})\s*=\s*(.+)$", re.I | re.S)
SIMPLE = {"help": "help", "?": "help", "hi": "menu", "hello": "menu", "hey": "menu", "menu": "menu", "start": "menu",
          "again": "again", "repeat": "again", "rerun": "again", "re-run": "again", "🔁": "again",
          "fav": "fav", "favourite": "fav", "favorite": "fav", "save this": "fav", "⭐": "fav",
          "favs": "favs", "favourites": "favs", "favorites": "favs", "last": "last", "last results": "last", "status": "status", "progress": "progress",
          "cancel": "cancel", "cancel all": "cancel_all", "groups": "groups", "schedules": "schedules"}


def parse_time(h, m, ap):
    h, m = int(h), int(m or 0)
    if ap:
        if not 1 <= h <= 12: return None
        h = h % 12 + (12 if ap.lower() == "pm" else 0)
    return f"{h:02d}:{m:02d}" if h < 24 and m < 60 else None


def command(text):
    """-> (name, args dict) for chat commands, or None when the text is a crawl request."""
    t = text.strip()
    low = re.sub(r"\s+", " ", t.lower())
    if low in SIMPLE:
        return SIMPLE[low], {}
    if m := re.match(r"^(?:fav|favourite|favorite)\s+(\d+)$", low):
        return "runfav", {"n": int(m.group(1))}
    if m := SAVE.match(t):
        return "save", {"name": m.group(1).lower(), "spec": m.group(2).strip()}
    if m := re.match(r"^(?:delete|forget|unsave)\s+([a-z0-9_-]+)$", low):
        return "unsave", {"name": m.group(1)}
    if m := re.match(r"^unschedule\s+(\d+)$", low):
        return "unschedule", {"id": int(m.group(1))}
    if m := IST_TIME.match(t):
        hhmm = parse_time(m.group(1), m.group(2), m.group(3))
        return ("schedule", {"time": hhmm, "spec": m.group(4).strip()}) if hhmm else ("badtime", {})
    if m := re.match(r"^(?:crawl|check|run)\s+(.+)$", t, re.I | re.S):
        return "crawl", {"spec": m.group(1)}
    return None
