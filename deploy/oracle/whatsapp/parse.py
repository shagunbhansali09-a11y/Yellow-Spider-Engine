"""Turn a WhatsApp text into store ids. Pure functions, no network."""
import csv, re

PLUS = re.compile(r"\b[23456789CFGHJMPQRVWX]{4,8}\+[23456789CFGHJMPQRVWX]{2,3}\b", re.I)
ID = re.compile(r"\b9\d{5}\b")


def load_map(path):
    """-> list of dicts with id, plus_code, city, lat, lon"""
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def parse(text, rows):
    """Return (selected rows in map order, unknown tokens). Accepts location IDs (900001),
    plus codes, and city names (a city selects all its stores)."""
    by_id = {r["id"]: r for r in rows}
    by_plus = {r["plus_code"].upper(): r for r in rows}
    cities = {}
    for r in rows:
        cities.setdefault(r["city"].strip().lower(), []).append(r)
    t = text.strip()
    picked, unknown = {}, []
    for m in PLUS.findall(t):
        r = by_plus.get(m.upper())
        (picked.__setitem__(r["id"], r) if r else unknown.append(m))
    rest = PLUS.sub(" ", t)
    for m in ID.findall(rest):
        r = by_id.get(m)
        (picked.__setitem__(m, r) if r else unknown.append(m))
    rest = ID.sub(" ", rest)
    low = " " + re.sub(r"[^a-z0-9 ]+", " ", rest.lower()) + " "
    low = re.sub(r"\s+", " ", low)
    for city, rs in cities.items():
        if f" {city} " in low:
            for r in rs:
                picked[r["id"]] = r
            low = low.replace(f" {city} ", " ")
    # leftover words that look like attempted codes/ids
    for w in re.findall(r"\b\d{5,7}\b", low):
        unknown.append(w)
    order = {r["id"]: i for i, r in enumerate(rows)}
    return sorted(picked.values(), key=lambda r: order[r["id"]]), unknown
