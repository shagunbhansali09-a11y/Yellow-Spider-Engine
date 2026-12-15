"""Plain-language messages -> the bot's request grammar. Rules only: no AI, no network, no state.

rewrite(text, rows, catalog) turns "Saffola Gold 1 L ka rate Lucknow mein kya hai" into
"lucknow brand saffola gold pack 1l", which parse_request already understands. Anything already written in the
grammar (prid 1, 3 per city, state x, brand y ...) is kept verbatim, so rewriting is idempotent and old specs still work."""
import csv, difflib, io, re, zipfile
import xml.etree.ElementTree as ET
import places
from parse import (PLUS, ID, RE_BRAND, RE_DENSE, RE_DISC, RE_INSTOCK, RE_LM1, RE_LM2, RE_NEAR, RE_PACK, RE_PER, RE_PIN, RE_PLACE,
                   RE_PRID, RE_PRODUCT, RE_RANDOM, RE_REGION, RE_STATE, RE_UNK, RE_WITHIN, RE_XLSX, area_names)

# ---- vocabulary ---------------------------------------------------------------------------------------
CITY_ALIAS = {
    "blr": "bangalore", "bengaluru": "bangalore", "bengalooru": "bangalore", "bangalor": "bangalore", "banglore": "bangalore",
    "hyd": "hyderabad", "secunderabad": "hyderabad", "bombay": "mumbai", "bom": "mumbai", "mum": "mumbai",
    "madras": "chennai", "chn": "chennai", "calcutta": "kolkata", "kol": "kolkata", "ccu": "kolkata",
    "poona": "pune", "pnq": "pune", "gurgaon": "gurugram", "ggn": "gurugram", "ahd": "ahmedabad", "amd": "ahmedabad",
    "trivandrum": "thiruvananthapuram", "tvm": "thiruvananthapuram", "cochin": "kochi", "vizag": "visakhapatnam",
    "lko": "lucknow", "jpr": "jaipur", "new delhi": "delhi", "nd": "delhi", "del": "delhi",
    "ncr": "delhi noida gurugram ghaziabad faridabad", "delhi ncr": "delhi noida gurugram ghaziabad faridabad",
}
METROS = "mumbai delhi bangalore hyderabad chennai kolkata"
TOP10 = "mumbai delhi bangalore hyderabad chennai kolkata pune ahmedabad jaipur lucknow"
TOP_CITIES = TOP10.split() + "surat kanpur nagpur indore bhopal patna".split()  # for "top 12 cities" etc.
ALL_CITIES = r"all cit(?:y|ies)|every cit(?:y|ies)|each cit(?:y|ies)|all over india|across india|pan[ -]?india|nationwide|everywhere|all locations|all places"
PARENTS = {"marico": "marico|saffola|parachute|nihar|livon|set wet|true elements|coco soul|mediker|revive|beardo|hair & care|veggie"}
BRANDS = "saffola parachute nihar livon marico mediker revive beardo oats honey oil".split()  # seeds; the catalog adds more

# Hindi / Hinglish and polite filler. Dropped from the product phrase.
HINDI = set("""ka ki ke ko mein me main se pe par ya aur kya hai hain h hoga hogi kitna kitni kitne rate bhav bhaav daam dam kimat keemat
dikhao dikha batao bata bataiye dekho dekh dekhna chahiye chahie zara jara abhi aaj kal sabhi sab saare sare har hamara hamare
humara humare apna apne hmare""".split())
FILLER = set("""pls plz please kindly hi hello hey hii helo namaste sir mam madam bro bhai can could would you u ya yaar need needs want wants
to get tell show give find look see check checks checking verify confirm price prices pricing priced cost costs mrp rates
for the of in at is are am was were our my we i me us it this that these those if whether any also then just ok okay thanks thank
thx across on over within by with from today now run do does did need some a an and or as be been has have there their
what whats how much many which same yesterday before earlier last time again prod product products item items sku skus area areas
 no only just rather instead per each city""".split())
WORDS = HINDI | FILLER | set("metros metro cities city all everywhere nationwide india pan".split())

_SIZE = re.compile(r"\b(\d+(?:\.\d+)?)\s*(kgs?|kilos?|kilograms?|gms?|grams?|g|mls?|ltrs?|litres?|liters?|lt|l)\b", re.I)
_UNIT = {"kg": "kg", "kgs": "kg", "kilo": "kg", "kilos": "kg", "kilogram": "kg", "kilograms": "kg", "g": "g", "gm": "g", "gms": "g",
         "gram": "g", "grams": "g", "ml": "ml", "mls": "ml", "l": "l", "lt": "l", "ltr": "l", "ltrs": "l", "litre": "l",
         "litres": "l", "liter": "l", "liters": "l"}
_TARGET = re.compile(r"(?:\bat\b|\bto be\b|\bis\b|\bare\b|@|₹|\brs\.?|\binr\b|\btarget(?: price)?\b)\s*₹?\s*(\d{2,5})(?:\.\d+)?\b(?!\s*(?:kg|gm|g|ml|l|ltr|litre)\b)", re.I)
_AGAIN = re.compile(r"\b(?:same\s+(?:as\s+)?(?:yesterday|before|earlier|last\s+time|again|one)|(?:run|do|send|repeat|redo)\s+(?:it\s+|that\s+|the\s+same\s+)?(?:again|once more)|"
                    r"again|repeat|rerun|re-run|once more|phir se|fir se|dobara|wahi(?: wala)?|same)\b", re.I)
_GREET = re.compile(r"^\s*(?:hi+|hello+|hey+|helo|hola|namaste|namaskar|good\s+(?:morning|afternoon|evening)|gm|menu|start|help me)\W*$", re.I)
_PROTECT = [RE_NEAR, RE_WITHIN, RE_PER, RE_RANDOM, RE_REGION, RE_STATE, RE_PIN, RE_BRAND, RE_PACK, RE_INSTOCK, RE_DISC,
            RE_DENSE, RE_LM1, RE_LM2, RE_XLSX, RE_PLACE, RE_PRODUCT, RE_UNK]
# words that say "this is a place, not a product"
PLACE_WORDS = set("""university college mall station airport hospital market road nagar chowk temple school park society tower
colony hotel complex stadium circle junction bridge terminus beach fort gate cinema theatre mandir masjid church campus institute plaza
square lake garden zoo museum bazaar bazar highway sector phase""".split())
PREPS = {"in", "at", "near", "nearby", "around", "mein", "for"}
_PRODMARK = re.compile(r"(?:\b(?:product|item|sku)\s*[-:–]\s*|\bsearch(?:\s+for)?\s+|\blooking\s+for\s+)(.+?)[\s?!.]*$", re.I)
_KIND = [("sample", re.compile(r"^(?:\d+ per city|one per city|random|sample|top)\b")), ("where", re.compile(r"^(?:area|place|nearest|within|near|around|state|region|pin|\d+(?:\.\d+)? ?km)\b")),
         ("prod", re.compile(r"^(?:brand|all brands|prid|product|unk)\b")), ("pack", re.compile(r"^pack\b")), ("stock", re.compile(r"^in[ -]?stock")),
         ("disc", re.compile(r"^discount\b")), ("target", re.compile(r"^target\b")), ("xlsx", re.compile(r"^(?:xlsx|excel)\b"))]


def kind(frag):
    """Which part of a request a fragment sets: where, sample, prod (what product), pack, stock, disc, target, xlsx."""
    f = frag.strip().lower()
    return next((k for k, rx in _KIND if rx.match(f)), "where")  # cities, ids and plus codes are 'where'


def merge(old, new):
    """Apply an edit message (new fragments) to the plan being edited (old fragments): a new location replaces the old one,
    a new product replaces the old product, everything else is kept. Both are lists of fragment strings -> merged list."""
    nk = {kind(f) for f in new}
    drop = set(nk)
    if "where" in nk: drop.add("sample")
    keep = [f for f in old if kind(f) not in drop]
    return keep + list(new)

_EMOJI = re.compile("[\U0001F000-\U0001FFFF☀-➿️‍]")


def intent(text):
    """'menu' for a bare greeting, 'again' for "same as yesterday" / "run again" (when nothing else is asked), else None."""
    if _GREET.match(text): return "menu"
    low = re.sub(r"[^a-z0-9 -]+", " ", _EMOJI.sub(" ", text.lower()))
    if _AGAIN.search(low):
        rest = _AGAIN.sub(" ", low).split()
        if all(w in FILLER or w in HINDI for w in rest): return "again"
    return None


def vocab_words(catalog=None):
    """Extra words the typo checker (did-you-mean) may suggest: city aliases and product/brand names."""
    v = set(CITY_ALIAS) - {"nd", "del", "kol", "bom", "mum"}
    v |= set(BRANDS)
    if catalog: v |= catalog.terms()
    return {w for w in v if len(w) >= 4}


class Catalog:
    """PRID <-> product names, learned from finished crawls (prid,name,unit,brand). Optional; everything works without it."""
    def __init__(self, path=None):
        self.path, self.items = path, {}  # prid -> (name, unit, brand)
        if path:
            try:
                with open(path, newline="", encoding="utf-8") as f:
                    for r in csv.DictReader(f): self.items[r["prid"]] = (r["name"], r.get("unit", ""), r.get("brand", ""))
            except OSError: pass

    def learn(self, csv_path):
        """Add products seen in a crawl CSV; returns how many are new."""
        n = 0
        try:
            with open(csv_path, newline="", encoding="utf-8") as f:
                for r in csv.DictReader(f):
                    p, nm = (r.get("product_id") or "").strip(), (r.get("name") or "").strip()
                    if p and nm and p not in self.items:
                        self.items[p] = (nm, r.get("unit", ""), r.get("brand", "")); n += 1
        except OSError: return 0
        if n and self.path:
            with open(self.path, "w", newline="", encoding="utf-8") as f:
                w = csv.writer(f); w.writerow(["prid", "name", "unit", "brand"])
                for p, (nm, u, b) in sorted(self.items.items()): w.writerow([p, nm, u, b])
        return n

    def terms(self):
        out = set()
        for nm, _, b in self.items.values():
            out.update(re.findall(r"[a-z]{4,}", f"{nm} {b}".lower()))
        return out - WORDS

    def match(self, name):
        """Best PRID for a free-text product name, or None. Needs every typed word to be in the product (fuzzy per word)."""
        want = _tokens(name)
        if not want: return None
        best, score = None, 0.0
        for p, (nm, unit, b) in self.items.items():
            have = _tokens(f"{nm} {unit}")
            if not have: continue
            hit = sum(1 for w in want if w in have or difflib.get_close_matches(w, have, 1, 0.84))
            s = hit / len(want) - 0.01 * max(0, len(have) - len(want))  # prefer the tighter name on ties
            if hit == len(want) and s > score: best, score = p, s
        return best


def _tokens(s):
    s = _SIZE.sub(lambda m: m.group(1) + _UNIT[m.group(2).lower()], s.lower())
    return [w for w in re.findall(r"[a-z0-9.]+", s) if w not in FILLER and w not in HINDI]


# ---- the rewrite ------------------------------------------------------------------------------------
def rewrite(text, rows, catalog=None):
    """-> dict(spec, target, notes, frags). spec is in the parse_request grammar; frags are its pieces as strings."""
    t = _EMOJI.sub(" ", text).replace("’", "'")
    kept = []  # (rank, text): the final spec lists fragments in a fixed order, so rewriting twice gives the same text
    order = _PROTECT + [PLUS, ID, RE_PRID]  # prid 1 2 last: its digit list would swallow a following number
    for rx in _PROTECT + [RE_PRID, PLUS, ID]:  # grammar the person already wrote stays exactly as written
        found = list(rx.finditer(t)) if rx in (PLUS, ID) else list(rx.finditer(t))[:1]
        kept.extend((order.index(rx), m.group(0).strip()) for m in found)
        t = rx.sub(" ", t) if rx in (PLUS, ID) else rx.sub(" ", t, count=1)
    kept = [k for k in kept if k[1]]
    marked = None  # "Product - Snackible ragi chips" / "search for snackible": the person says what the product is
    if not any(RE_PRODUCT.search(k) or RE_UNK.search(k) for _, k in kept) and (m := _PRODMARK.search(t)):
        marked = m.group(1); t = t[:m.start()] + " "
        mm = re.match(r"^(.*?)\s+((?:in|at|near|nearby|around|mein)\s+.+)$", marked, re.I)  # "Product - ragi chips in Kalina": the place stays a place
        if mm: marked, t = mm.group(1), t + " " + mm.group(2)
    low = " " + re.sub(r"\s+", " ", re.sub(r"[^\w₹@.&+ -]|_", " ", t.lower())) + " "
    low = re.sub(r"(?<=\d)\s*,\s*(?=\d)", "", low)
    notes, cities, per_city_default = [], [], False
    existing_per = any(RE_PER.search(k) for _, k in kept)
    # target price: "at 199", "₹199"
    target = None
    if (m := _TARGET.search(low)) and not _SIZE.match(low[m.end(1):].lstrip() or "x"):
        target = int(m.group(1)); low = low[:m.start()] + " " + low[m.end():]
    # pack sizes
    pack = None
    if not any(RE_PACK.search(k) for _, k in kept):
        m = _SIZE.search(low)
        if m:
            pack = m.group(1).rstrip("0").rstrip(".") if "." in m.group(1) else m.group(1)
            pack += _UNIT[m.group(2).lower()]; low = low[:m.start()] + " " + low[m.end():]
    # group words
    if m := re.search(r"\btop\s+(\d+)\s+cit(?:y|ies)\b", low):
        n = max(1, min(int(m.group(1)), len(TOP_CITIES))); cities += TOP_CITIES[:n]; per_city_default = True
        low = low[:m.start()] + " " + low[m.end():]
    if m := re.search(r"\b(?:all\s+|the\s+)?metro(?:s|\s+cit(?:y|ies))?\b", low):
        cities += METROS.split(); per_city_default = True; low = low[:m.start()] + " " + low[m.end():]
    allc = False
    if m := re.search(r"\b(?:" + ALL_CITIES + r")\b", low):
        allc = True; low = low[:m.start()] + " " + low[m.end():]
    known = {r["city"].strip().lower() for r in rows}
    low_pre = low
    # areas first: "santa cruz west" == "Santacruz West" whatever the spacing, and a whole area name is never cut into words
    areas, rest = places.find_names(low, [a for r in rows for a in area_names(r)])
    if areas: low = " " + rest + " "
    # cities: aliases first (longest first), then the map's own names
    names = sorted(set(CITY_ALIAS) | known, key=lambda s: (-len(s), s))
    for n in names:
        if re.search(rf"(?<![a-z0-9]){re.escape(n)}(?![a-z0-9])", low):
            low = re.sub(rf"(?<![a-z0-9]){re.escape(n)}(?![a-z0-9])", " ", low)
            for c in CITY_ALIAS.get(n, n).split() if n in CITY_ALIAS else [n]:
                if c in known or not known: cities.append(c)
    # "all our products" / "everything" -> all brands (cancels a client's default brand)
    all_brands = bool(re.search(r"\ball\s+(?:our\s+|the\s+|my\s+)?(?:products?|brands?|skus?|items?)\b|\beverything\b|\bsab kuch\b|\bsare products\b", low))
    if all_brands:
        low = re.sub(r"\ball\s+(?:our\s+|the\s+|my\s+)?(?:products?|brands?|skus?|items?)\b|\beverything\b|\bsab kuch\b|\bsare products\b", " ", low)
    # what is left, minus filler and Hindi, is a product or a place. "... price in Kalina": the words after in/at/near are the place.
    toks = [w for w in low.replace("&", " & ").split() if w != "&"]
    cut = max((i for i, w in enumerate(toks) if w in PREPS), default=-1)
    def keep_word(w): return w not in FILLER and w not in HINDI and not re.fullmatch(r"[\d.₹@+-]+", w) and len(w) > 1
    terms = vocab_words(catalog) | set(BRANDS)
    names_all = set(names)
    tail = [w for w in toks[cut + 1:] if keep_word(w)] if cut >= 0 else []
    if any(w in terms or w in PARENTS for w in tail): tail = []  # "price for saffola": not a place
    head = [w for w in (toks[:cut] if tail else toks) if keep_word(w)]
    product = place = unk = None
    if tail:
        if toks[cut] in ("near", "nearby", "around") and head and not marked:
            place = " ".join(head + tail)  # "Kalina near Mumbai University"
        else:
            place = " ".join(tail)
            if head: product = " ".join(head)
    elif head:
        phrase = " ".join(head)
        if any(w in PLACE_WORDS for w in head):  # keep the city words that sit in the phrase: "Mumbai University"
            cw = {n for n in names_all if " " not in n}
            place = " ".join(w for w in low_pre.split() if keep_word(w) and (w in head or w in cw))
        elif any(w in terms or w in PARENTS for w in head): product = phrase  # a known brand, handled below as brand/prid
        elif catalog and catalog.match(phrase): product = phrase
        else: unk = phrase
    if marked:
        product = " ".join(w for w in re.findall(r"[a-z0-9&'.-]+", marked.lower()) if w not in FILLER or w in terms)
        unk = None
    frags = []  # fragment strings, in the order they go into the spec
    if product:
        parts = [p.strip() for p in re.split(r"\s+(?:and|aur|&)\s+|,", product) if p.strip()]
        known_p = all(any(w in terms or w in PARENTS for w in p.split()) for p in parts)
        if known_p and not marked and not any(RE_BRAND.search(k) for _, k in kept):
            if len(parts) > 1: product = "|".join(parts)
            product = "|".join(PARENTS.get(p, p) for p in product.split("|"))
            kept.append((order.index(RE_BRAND), f"brand {product}"))
        elif catalog and (p := catalog.match(product)) and not any(RE_PRID.search(k) for _, k in kept):
            kept.append((order.index(RE_PRID), f"prid {p}"))
        elif not any(RE_PRODUCT.search(k) for _, k in kept):
            kept.append((order.index(RE_PRODUCT), f"product {product}"))
    if place and not any(RE_PLACE.search(k) for _, k in kept): kept.append((order.index(RE_PLACE), f"place {place}"))
    if unk and not any(RE_UNK.search(k) for _, k in kept): kept.append((order.index(RE_UNK), f"unk {unk}"))
    if not areas and re.search(r"\bareas?\b", text, re.I):  # an area we don't know: leave it for parse_request to complain about
        return {"spec": text.strip(), "target": target, "notes": notes, "frags": [text.strip()]}
    if areas: frags.append("area " + ", ".join(dict.fromkeys(areas)))
    frags += list(dict.fromkeys(cities))
    if allc and not cities and not areas: per_city_default = True
    if per_city_default and not existing_per and not any(x in " ".join(k for _, k in kept) for x in ("random", "dense")):
        kept.append((order.index(RE_PER), "1 per city"))
        notes.append("1 store per city")
    if all_brands: frags.append("all brands")
    if pack: kept.append((order.index(RE_PACK), f"pack {pack}"))
    if target: frags.append(f"target {target}")
    frags += [k for _, k in sorted(kept, key=lambda x: x[0])]
    spec = re.sub(r"\s+", " ", " ".join(frags)).strip()
    return {"spec": spec, "target": target, "notes": notes, "frags": [re.sub(r"\s+", " ", f).strip() for f in frags if f.strip()]}


# ---- uploaded product lists ---------------------------------------------------------------------------
def read_names(data, filename=""):
    """Product names from an uploaded CSV / TSV / TXT / XLSX (bytes). Header row skipped; name column picked by header else the first text column."""
    rows = _xlsx_rows(data) if filename.lower().endswith((".xlsx", ".xlsm")) or data[:2] == b"PK" else _csv_rows(data)
    rows = [[str(c).strip() for c in r] for r in rows if any(str(c).strip() for c in r)]
    if not rows: return []
    col, head = 0, [c.lower() for c in rows[0]]
    for i, h in enumerate(head):
        if re.search(r"product|item|name|sku|description|title", h): col = i; break
    header = any(re.search(r"product|item|name|sku|description|title|prid|id", h) for h in head) or not re.search(r"[a-z]", rows[0][col].lower())
    out = []
    for r in (rows[1:] if header else rows):
        v = r[col] if col < len(r) else ""
        if not col and not v and r: v = next((c for c in r if re.search(r"[A-Za-z]", c)), "")
        if v and not v.isdigit(): out.append(v)
    return list(dict.fromkeys(out))[:300]


def _csv_rows(data):
    s = data.decode("utf-8-sig", "replace")
    try: dialect = csv.Sniffer().sniff(s[:2000], delimiters=",;\t|")
    except csv.Error: dialect = csv.excel
    return list(csv.reader(io.StringIO(s), dialect))


def _xlsx_rows(data):
    """Tiny stdlib .xlsx reader (first sheet, shared strings). Enough for a list of names."""
    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    z = zipfile.ZipFile(io.BytesIO(data))
    sst = []
    if "xl/sharedStrings.xml" in z.namelist():
        for si in ET.fromstring(z.read("xl/sharedStrings.xml")).findall("m:si", ns):
            sst.append("".join(t.text or "" for t in si.iter("{%s}t" % ns["m"])))
    sheet = sorted(n for n in z.namelist() if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n))[0]
    rows = []
    for r in ET.fromstring(z.read(sheet)).iter("{%s}row" % ns["m"]):
        cells = {}
        for c in r.findall("m:c", ns):
            v = c.find("m:v", ns); i = c.find("m:is", ns)
            val = "".join(t.text or "" for t in i.iter("{%s}t" % ns["m"])) if i is not None else (v.text if v is not None else "")
            if c.get("t") == "s" and v is not None: val = sst[int(v.text)]
            col = re.match(r"[A-Z]+", c.get("r", "A")).group(0)
            idx = 0
            for ch in col: idx = idx * 26 + ord(ch) - 64
            cells[idx - 1] = val
        rows.append([cells.get(i, "") for i in range(max(cells) + 1)] if cells else [])
    return rows


def names_to_spec(names, catalog):
    """-> (extra spec, skipped names). Matched products become prid ... (fast); with no catalog hit the names become a brand/name filter."""
    prids, miss = [], []
    for n in names:
        p = catalog.match(n) if catalog else None
        (prids.append(p) if p else miss.append(n))
    prids = list(dict.fromkeys(prids))
    if prids: return "prid " + ", ".join(prids), miss
    terms = "|".join(re.sub(r"[^a-z0-9 ]+", " ", n.lower()).strip() for n in names[:30])
    return (f"brand {terms}" if terms else ""), []
