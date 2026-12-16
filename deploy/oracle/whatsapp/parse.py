"""Turn a WhatsApp text into store ids. Pure functions, no network."""
import csv, random, re
import places, prindex
from olc import decode, km
from regions import region_of, state_of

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


# ---- request grammar: selection + filters + options -------------------------------------------------
_P = r"[23456789CFGHJMPQRVWX]{4,8}\+[23456789CFGHJMPQRVWX]{2,3}"
RE_PRID = re.compile(r"\bprids?\s*[:=]?\s*(\d[\d\s,]*)", re.I)
RE_NEAR = re.compile(r"\b(?:nearest|closest|near)\s*(\d+)?\s*(?:stores?\s*)?(?:to|of)?\s*(" + _P + r")", re.I)
RE_WITHIN = re.compile(r"\bwithin\s+(\d+(?:\.\d+)?)\s*km\s*(?:of|from)?\s*(" + _P + r")", re.I)
RE_PER = re.compile(r"\b(one|\d+)\s*(?:stores?\s*|pin\s*codes?\s*|pincodes?\s*)?(?:per|in each|for each|each)\s*city\b", re.I)
RE_RANDOM = re.compile(r"\b(?:random|sample)\s*(\d+)\b", re.I)
RE_STATE = re.compile(r"\bstate\s+([a-z&]+(?: [a-z&]+)?)", re.I)
RE_REGION = re.compile(r"\bregion\s+(north ?east|north|south|east|west|central)\b", re.I)
RE_PIN = re.compile(r"\bpin(?:code)?s?\s*(?:prefix|starting(?: with)?|starts? with)?\s*(\d{2,6})\b", re.I)
STOP = r"(?:pack|size|in ?stock|discount|prid|xlsx|state|region|pin|random|sample|near|within|nearest|top|area|brand|place|product|unk|target|\d+\s*per)"
RE_BRAND = re.compile(r"\bbrand\s+([a-z0-9&' |]+?)(?=\s+" + STOP + r"\b|$)", re.I)
RE_PLACE = re.compile(r"\bplace\s+([a-z0-9][a-z0-9&'. -]*?)(?=\s+" + STOP + r"\b|$)", re.I)
RE_PRODUCT = re.compile(r"\bproduct\s+([a-z0-9][a-z0-9&'. -]*?)(?=\s+" + STOP + r"\b|$)", re.I)
RE_UNK = re.compile(r"\bunk\s+([a-z0-9][a-z0-9&'. -]*?)(?=\s+" + STOP + r"\b|$)", re.I)
RE_PACK = re.compile(r"\b(?:pack|size)\s+(\d+(?:\.\d+)?\s*(?:kg|g|gm|gms|ml|l|ltr|litre|liter|pcs?|pc)s?)\b", re.I)
RE_INSTOCK = re.compile(r"\bin[ -]?stock(?: only)?\b", re.I)
RE_DISC = re.compile(r"\bdiscount\s*(?:>|over|above|more than|at least)?\s*(\d+(?:\.\d+)?)\s*%?", re.I)
RE_DENSE = re.compile(r"\btop\s+(\d+)\s+(?:densest|dense|dens)(?:\s+(?:areas?|clusters?|localit(?:y|ies)))?(\s+(?:per|in each|for each|each)\s+city)?\b", re.I)
RE_AREA = re.compile(r"\bareas?\b", re.I)
RE_LM1 = re.compile(r"\b(?:near|around)\s+([a-z][a-z0-9 &'.-]*?)\s+(\d+(?:\.\d+)?)\s*km\b", re.I)
RE_LM2 = re.compile(r"\b(\d+(?:\.\d+)?)\s*km\s*(?:of|from|around)\s+([a-z][a-z0-9 &'.-]*?)(?=\s+(?:pack|size|in ?stock|discount|prid|xlsx|state|region|pin|random|sample|nearest|within|top|area|brand|\d+\s*per)\\b|$)", re.I)
RE_XLSX = re.compile(r"\b(?:xlsx|excel)\b", re.I)
RE_TARGET = re.compile(r"\btarget(?: price)?\s*₹?\s*(\d+(?:\.\d+)?)\b", re.I)


def _take(rx, t):
    m = rx.search(t)
    return (m, rx.sub(" ", t, count=1)) if m else (None, t)


def expand_groups(text, groups):
    """Replace saved group names with their stored spec."""
    for name, spec in (groups or {}).items():
        text = re.sub(rf"\b{re.escape(name)}\b", f" {spec} ", text, flags=re.I)
    return text


def narrow_prids(rowf, catalog=None, index=None):
    """PRIDs whose name/brand/pack match the brand/pack filters, from the local catalog (learned from crawls) and the
    PRID index (slugs). [] = nothing known. Lets the bot fetch only matching products instead of all of them."""
    brands = [re.findall(r"[a-z0-9]+", b.lower()) for b in (rowf.get("brand") or "").split("|") if b.strip()]
    pack = re.sub(r"[^a-z0-9.]", "", (rowf.get("pack") or "").lower())
    if not brands and not pack:
        return []
    cands = {}  # prid -> (words, normalised pack text)
    for p, (nm, unit, br) in (getattr(catalog, "items", None) or {}).items():
        cands[p] = (set(re.findall(r"[a-z0-9]+", f"{nm} {br}".lower())), re.sub(r"[^a-z0-9.]", "", f"{unit} {nm}".lower()))
    for p, slug in (getattr(index, "d", None) or {}).items():
        if p not in cands:
            cands[p] = (set(slug.split("-")), re.sub(r"[^a-z0-9.]", "", prindex.pack_of(slug)))
    out = []
    for p, (ws, pk) in cands.items():
        if brands and not any(all(w in ws for w in b) for b in brands if b): continue
        if pack and pack not in pk: continue
        out.append(p)
    return out


def parse_request(text, rows, groups=None, rng=None, geocode=None, psearch=None, catalog=None):
    """Full request -> dict(stores, unknown, prids, xlsx, rowfilter, notes, bad, target).
    Grammar (all optional, any order):
      ids / plus codes / city names / saved group names   -> base set (none given + a filter -> all stores)
      prid 111, 222                                       -> only these products
      1 per city | 3 per city | random 50 | sample 50      -> sampling
      state maharashtra | region south | pin 560           -> filters (pin/area need the enriched map)
      area Bandra, Koramangala                             -> named areas (locality/neighbourhood)
      top 3 dense | top 2 dense per city                   -> the areas with the most stores
      place kalina mumbai                                  -> the nearest 1-3 stores (within 5 km) of a landmark, via free geocoding
      product snackible ragi chips | unk <text>            -> look the product up on Blinkit search (unk: place or product, whichever fits)
      nearest 5 6JWRCWRV+HR4 | within 10 km 6JWRCWRV+HR4  -> by distance to a plus code
      brand saffola | pack 1l | in stock | discount > 10%  -> row filters on the output CSV
      target 199                                           -> report the share of listings priced at ₹199
      xlsx                                                 -> Excel output (one sheet per city)"""
    rng = rng or random
    t = expand_groups(text, groups)
    notes, bad = [], []
    pasted = [x["prid"] for x in prindex.from_text(t) if x["slug"]]  # pasted Blinkit product links
    t = re.sub(r"(?:https?://)?(?:www\.)?blinkit\.com/prn/\S+", " ", t)
    m, t = _take(RE_PLACE, t); place = m.group(1).strip() if m else None
    m, t = _take(RE_PRODUCT, t); prod_q = m.group(1).strip() if m else None
    m, t = _take(RE_UNK, t); unk = m.group(1).strip() if m else None
    m, t = _take(RE_PRID, t)
    prids = list(dict.fromkeys(pasted + (re.findall(r"\d+", m.group(1)) if m else [])))
    if prids:
        notes.append(f"{len(prids)} product(s)")
    xlsx = bool(RE_XLSX.search(t)); t = RE_XLSX.sub(" ", t)
    m, t = _take(RE_TARGET, t)
    target = float(m.group(1)) if m else None
    if target: notes.append(f"target ₹{target:g}")
    rowf = {}
    m, t = _take(RE_DISC, t)
    if m: rowf["discount"] = float(m.group(1)); notes.append(f"discount > {m.group(1)}%")
    m, t = _take(RE_INSTOCK, t)
    if m: rowf["instock"] = True; notes.append("in stock only")
    m, t = _take(RE_PACK, t)
    if m: rowf["pack"] = re.sub(r"\s+", "", m.group(1).lower()); notes.append(f"pack {rowf['pack']}")
    m, t = _take(RE_BRAND, t)
    if m: rowf["brand"] = m.group(1).strip().lower(); notes.append(f"brand {rowf['brand']}")
    near = within = per = rnd = pin = dense = None
    state = region = None
    m, t = _take(RE_DENSE, t); dense = (int(m.group(1)), bool(m.group(2))) if m else None
    area_terms, has_area = [], bool(RE_AREA.search(t))
    if has_area:
        area_terms, rest = places.find_names(RE_AREA.sub(" ", t), {n for r in rows for n in area_names(r)})
        if area_terms: t = rest
    lm = None
    m, t = _take(RE_LM1, t)
    if m: lm = (m.group(1).strip(), float(m.group(2)))
    else:
        m, t = _take(RE_LM2, t)
        if m: lm = (m.group(2).strip(), float(m.group(1)))
    if lm:  # "Phoenix Mall mumbai" -> landmark "Phoenix Mall" + city mumbai (city narrows the stores and the lookup)
        words = f" {lm[0].lower()} "
        for c in sorted({r["city"].strip().lower() for r in rows}, key=len, reverse=True):
            if f" {c} " in words:
                words = words.replace(f" {c} ", " "); t += f" {c}"
        name = " ".join(w for w in lm[0].split() if f" {w.lower()} " in words)
        lm = (name or lm[0], lm[1])
    m, t = _take(RE_WITHIN, t); within = (float(m.group(1)), m.group(2)) if m else None
    m, t = _take(RE_NEAR, t); near = (int(m.group(1) or 1), m.group(2)) if m else None
    m, t = _take(RE_PER, t)
    if m: per = 1 if m.group(1).lower() == "one" else int(m.group(1))
    m, t = _take(RE_RANDOM, t); rnd = int(m.group(1)) if m else None
    m, t = _take(RE_REGION, t); region = m.group(1).lower().replace(" ", "") if m else None
    m, t = _take(RE_STATE, t); state = m.group(1).strip().lower() if m else None
    m, t = _take(RE_PIN, t); pin = m.group(1) if m else None
    filtered = bool(area_terms or place or unk) or any(x is not None for x in (near, within, per, rnd, pin, state, region, dense, lm))
    base, unknown = parse(t, rows)
    if not base and filtered:
        base = list(rows)
    if has_area:
        if not any(r.get("locality") or r.get("neighbourhood") for r in rows):
            bad.append("This location map has no area data yet (run enrich_map.py), so area can't work.")
        elif not area_terms:
            bad.append("No known area found in your message. Check the spelling, e.g. area Bandra.")
        else:
            base = [r for r in base if set(area_names(r)) & set(area_terms)]
            notes.append("area " + ", ".join(area_terms))
    if state:
        base = [r for r in base if state_of(r).lower() == state]
        notes.append(f"state {state}")
    if region:
        base = [r for r in base if region_of(r) == region]
        notes.append(f"region {region}")
    if pin:
        if not any(r.get("pincode") for r in rows):
            bad.append("This location map has no pincode column yet, so pin filters can't work.")
        base = [r for r in base if (r.get("pincode") or "").startswith(pin)]
        notes.append(f"pin {pin}*")
    for code, k in ((near and near[1], None), (within and within[1], None)):
        if code:
            try: decode(code)
            except ValueError: bad.append(f"Bad plus code: {code}")
    if near and not bad:
        c = decode(near[1])
        base = sorted(base, key=lambda r: km(c, (float(r["lat"]), float(r["lon"]))))[:near[0]]
        notes.append(f"nearest {near[0]} to {near[1]}")
    if within and not bad:
        c = decode(within[1])
        base = [r for r in base if km(c, (float(r["lat"]), float(r["lon"]))) <= within[0]]
        notes.append(f"within {within[0]:g} km of {within[1]}")
    if dense:
        base = densest(base, dense[0], dense[1])
        notes.append(f"top {dense[0]} dense areas" + (" per city" if dense[1] else ""))
    if lm:
        hint = {r["city"].strip().lower() for r in base}
        hit = geocode(lm[0], hint.copy().pop() if len(hint) == 1 and len(base) != len(rows) else "") if geocode else None
        if not hit:
            bad.append(f"Couldn't find landmark \"{lm[0]}\". Try adding the city, e.g. near Phoenix Mall mumbai {lm[1]:g} km.")
        else:
            base = [r for r in base if km(hit[:2], (float(r["lat"]), float(r["lon"]))) <= lm[1]]
            notes.append(f"within {lm[1]:g} km of {lm[0]} ({hit[2].split(',')[0]}, {hit[2].split(',')[-3].strip() if hit[2].count(',') > 3 else ''})".replace(", )", ")"))
    place_note = None
    if (place or unk) and not bad:
        q, hit = place or unk, None
        hint = {r["city"].strip().lower() for r in base}
        hint = hint.pop() if len(hint) == 1 and len(base) != len(rows) else ""
        if geocode:
            ws = q.split()
            for k in range(len(ws)):  # the full phrase first, then without its leading words (min. 2 words)
                cand = " ".join(ws[k:])
                if k and len(ws) - k < 2: break
                hit = geocode(cand, "" if hint in cand.lower() else hint)
                if hit and (place or places.plausible(cand, hit[2])): break
                hit = None
        if hit:
            near_ = sorted(((km(hit[:2], (float(r["lat"]), float(r["lon"]))), r) for r in base), key=lambda x: x[0])
            pick = [r for d, r in near_ if d <= PLACE_KM][:PLACE_MAX] or [r for d, r in near_[:1] if d <= PLACE_FAR_KM]
            if not pick:
                bad.append(f"No Blinkit store within {PLACE_FAR_KM:g} km of {q.title()}.")
            else:
                base = pick
                label = q.title() + ("" if hint and hint in q.lower() else f", {pick[0]['city'].strip().title()}")
                place_note = f"Near {label} (nearest {len(pick)} store{'s' if len(pick) != 1 else ''})"
                notes.append(place_note)
        elif place:
            bad.append(f"I couldn't find \"{q}\" on the map. Try adding the city, e.g. {q} mumbai.")
        else:
            prod_q = unk  # not a place after all: it is a product
    products = []
    if prod_q and not bad:
        la, lo = (float(base[0]["lat"]), float(base[0]["lon"])) if base and len(base) != len(rows) else (None, None)
        res = psearch(prod_q, la, lo) if psearch else None
        if res == "blocked":
            bad.append("My product index is empty and web search didn't answer, so I can't look that up yet. Paste the Blinkit product link or send a PRID, e.g. prid 476608.")
        elif not res:
            bad.append(f"I couldn't find any Blinkit products matching '{prod_q}' in my index. Try a shorter name, or paste the Blinkit product link or a PRID.")
        else:
            products = res; prids = list(dict.fromkeys(prids + [x["prid"] for x in res]))
            notes.append(f"{len(res)} matching product{'s' if len(res) != 1 else ''}")
    if (rowf.get("brand") or rowf.get("pack")) and not prids and not bad:  # narrow the product list BEFORE crawling
        hit = narrow_prids(rowf, catalog, getattr(psearch, "index", None))
        if hit:
            prids = hit
            notes.append(f"only {len(hit)} matching product{'s' if len(hit) != 1 else ''} fetched")
    if per:
        base = per_city(base, per)
        notes.append(f"{per} per city")
    if rnd:
        base = rng.sample(base, min(rnd, len(base)))
        notes.append(f"random {rnd}")
    if bad:
        base = []
    order = {r["id"]: i for i, r in enumerate(rows)}
    base = sorted({r["id"]: r for r in base}.values(), key=lambda r: order[r["id"]])
    return {"stores": base, "unknown": unknown, "prids": prids, "xlsx": xlsx, "rowfilter": rowf,
            "notes": notes, "bad": bad, "target": target, "products": products, "place": place_note}


PLACE_KM, PLACE_MAX, PLACE_FAR_KM = 5.0, 3, 15.0


def per_city(rows, n=1):
    """n stores per city. n=1 -> the one closest to the city's centre; n>1 -> evenly spread over the list."""
    by = {}
    for r in rows:
        by.setdefault(r["city"].strip().lower(), []).append(r)
    out = []
    for rs in by.values():
        if n == 1 and len(rs) > 1:
            c = (sum(float(r["lat"]) for r in rs) / len(rs), sum(float(r["lon"]) for r in rs) / len(rs))
            out.append(min(rs, key=lambda r: km(c, (float(r["lat"]), float(r["lon"])))))
        elif len(rs) <= n:
            out.extend(rs)
        else:
            out.extend(rs[int(i * len(rs) / n)] for i in range(n))
    return out


def area_names(r):
    """Lower-case locality / neighbourhood names of a store (from the enriched map)."""
    return [x.strip().lower() for x in (r.get("locality", ""), r.get("neighbourhood", "")) if x and x.strip()]


def area_key(r):
    """Natural area of a store: its locality (or neighbourhood); a ~2 km grid cell when the map has no area data."""
    a = (r.get("locality") or r.get("neighbourhood") or "").strip().lower()
    return (r["city"].strip().lower(), a or f"cell {round(float(r['lat']) / 0.02)},{round(float(r['lon']) / 0.02)}")


def densest(rows, n, per_city=False):
    """Stores of the n areas holding the most stores (overall, or n per city)."""
    groups = {}
    for r in rows:
        groups.setdefault(area_key(r), []).append(r)
    ranked = sorted(groups.items(), key=lambda kv: (-len(kv[1]), kv[0]))
    if per_city:
        seen, keep = {}, []
        for k, v in ranked:
            if seen.get(k[0], 0) < n:
                seen[k[0]] = seen.get(k[0], 0) + 1; keep.append(v)
    else:
        keep = [v for _, v in ranked[:n]]
    return [r for v in keep for r in v]
