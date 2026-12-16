"""Offline PRID index: product name -> Blinkit PRID without ever calling Blinkit's /s/ search.
Sources (all plain, public, robots.txt-respecting, low rate): sitemaps listed in robots.txt, brand/category pages,
"similar product" links on pages we already fetch (harvest), and a web-search fallback (see web_search).
Product URLs look like /prn/<slug>/prid/<id>: the slug carries the name and pack size. Zero AI, zero requests per query
once the index is built. Weekly refresh: python3 prindex.py build   (state/prindex.json)."""
import gzip, json, os, re, sys, threading, time, urllib.parse, urllib.request, urllib.robotparser

HOST = "https://blinkit.com"
UA = "YellowSpiderBot/1.0 (price research; plain GET, honours robots.txt)"
MIN_GAP = float(os.environ.get("PRINDEX_GAP", "2.5"))  # seconds between requests to one host
MAX_URLS = int(os.environ.get("PRINDEX_MAX_URLS", "400"))  # sitemap files + pages per build run
LINK = re.compile(r"/prn/([a-z0-9][a-z0-9-]*)/prid/(\d+)", re.I)
PRID_ONLY = re.compile(r"^\s*(?:prid\s*[:=]?\s*)?(\d{4,9})\s*$", re.I)
PACK = re.compile(r"-(\d+(?:-\d+)?)-?(kg|g|gm|ml|l|ltr|pcs?|pack)(?:-|$)", re.I)
_lock, _last = threading.Lock(), {}
_robots = {}


def title_of(slug):
    return " ".join(w if w.isdigit() else w.capitalize() for w in slug.split("-"))


def pack_of(slug):
    m = PACK.search(slug + "-")
    return f"{m.group(1).replace('-', '.')} {m.group(2).lower()}" if m else ""


def words(s):
    return re.findall(r"[a-z0-9]+", s.lower())


def from_text(text):
    """Pasted Blinkit link(s) or bare PRID(s) -> [{prid, slug}] (slug '' for a bare PRID)."""
    out = {m[1]: m[0].lower() for m in LINK.findall(text or "")}
    if not out and PRID_ONLY.match(text or ""):
        out[PRID_ONLY.match(text).group(1)] = ""
    return [{"prid": p, "slug": s} for p, s in out.items()]


def fetch(url, timeout=20, raw=False):
    """Polite GET: robots.txt checked per host, MIN_GAP between requests. -> text/bytes or None."""
    p = urllib.parse.urlparse(url)
    if p.path != "/robots.txt" and not allowed(url): return None
    with _lock:
        wait = _last.get(p.netloc, 0) + MIN_GAP - time.time()
        if wait > 0: time.sleep(wait)
        _last[p.netloc] = time.time()
    try:
        px = os.environ.get("WA_SEARCH_PROXY", "")
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Encoding": "gzip"})
        op = urllib.request.build_opener(urllib.request.ProxyHandler({"http": px, "https": px} if px else {}))
        with op.open(req, timeout=timeout) as r:
            b = r.read()
        if b[:2] == b"\x1f\x8b": b = gzip.decompress(b)
        return b if raw else b.decode("utf-8", "replace")
    except Exception as e:
        print("fetch failed:", url, e, flush=True); return None


def allowed(url):
    p = urllib.parse.urlparse(url); base = f"{p.scheme}://{p.netloc}"
    rp = _robots.get(base)
    if rp is None:
        rp = urllib.robotparser.RobotFileParser()
        txt = fetch(base + "/robots.txt")
        if txt is None: rp = False  # cannot read robots.txt: do not crawl this host
        else:
            rp.parse(txt.splitlines()); rp.text = txt
        _robots[base] = rp
    return bool(rp) and rp.can_fetch(UA, url)


def sitemaps_from_robots(base=HOST):
    allowed(base + "/")  # loads robots
    rp = _robots.get(base)
    found = re.findall(r"(?im)^\s*sitemap:\s*(\S+)", getattr(rp, "text", "") or "")
    return found or [base + "/sitemap.xml"]


class Index:
    def __init__(self, path):
        self.path, self.d = path, {}
        try:
            with open(path) as f: self.d = json.load(f)
        except Exception: pass

    def __len__(self): return len(self.d)

    def add_html(self, html):
        """Harvest every /prn/<slug>/prid/<id> link in any page text (sitemap XML, brand page, similar-products, search results)."""
        n = 0
        for slug, prid in LINK.findall(html or ""):
            slug = slug.lower()
            if slug in ("x", "") : continue  # placeholder slug used by the crawler's own URLs
            if self.d.get(prid) != slug: n += self.d.get(prid) is None; self.d[prid] = slug
        return n

    def add_catalog(self, text):
        """Crawler catalog lines `prid<TAB>name<TAB>unit<TAB>brand` (from http_crawl.py PRINDEX_CATALOG) -> slugs. Needs no Blinkit request."""
        n = 0
        for line in (text or "").splitlines():
            f = line.split("\t")
            if len(f) < 2 or not f[0].isdigit(): continue
            slug = "-".join(words(f[1] + " " + (f[2] if len(f) > 2 else "")))
            if slug and self.d.get(f[0]) != slug: n += self.d.get(f[0]) is None; self.d[f[0]] = slug
        return n

    def save(self):
        os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
        with open(self.path + ".tmp", "w") as f: json.dump(self.d, f, separators=(",", ":"))
        os.replace(self.path + ".tmp", self.path)

    def lookup(self, query, limit=5):
        """Fuzzy match, locally: every query word (>=3 chars, a letter or two off is fine) must appear in the slug.
        Best (fewest extra words) first."""
        import difflib
        want = [w for w in words(query) if len(w) >= 3]
        if not want: return []
        hits = []
        for prid, slug in self.d.items():
            have = slug.split("-")
            if all(w in have or difflib.get_close_matches(w, have, 1, 0.8) for w in want):
                hits.append((len(have), prid, slug))
        hits.sort()
        return [{"prid": p, "title": title_of(s), "pack": pack_of(s)} for _, p, s in hits[:limit]]

    def build(self, extra_pages=()):
        """Sitemap crawl (robots-listed, nested indexes followed) + optional brand/category page URLs. -> (new, total, fetched)."""
        todo, seen, new, got = list(sitemaps_from_robots()) + list(extra_pages), set(), 0, 0
        while todo and got < MAX_URLS:
            u = todo.pop(0)
            if u in seen: continue
            seen.add(u)
            body = fetch(u)
            if body is None: continue
            got += 1; new += self.add_html(body)
            if "<sitemapindex" in body[:2000].lower():
                todo += [x for x in re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", body) if x not in seen]
        self.save()
        return new, len(self.d), got


def web_search(query, limit=10):
    """Fallback: `site:blinkit.com/prn <query>` via Brave Search API (BRAVE_API_KEY, free tier) or DuckDuckGo HTML.
    -> [{prid, slug}] or None if no engine answered. Caller caches 24 h."""
    q = f"site:blinkit.com/prn {query}"
    key = os.environ.get("BRAVE_API_KEY")
    bodies = []
    if key:
        try:
            req = urllib.request.Request("https://api.search.brave.com/res/v1/web/search?" + urllib.parse.urlencode({"q": q, "count": limit}),
                                         headers={"X-Subscription-Token": key, "Accept": "application/json", "User-Agent": UA})
            bodies.append(urllib.request.urlopen(req, timeout=15).read().decode("utf-8", "replace"))
        except Exception as e: print("brave failed:", e, flush=True)
    if not bodies:
        h = fetch("https://html.duckduckgo.com/html/?" + urllib.parse.urlencode({"q": q}))
        if h: bodies.append(urllib.parse.unquote(h))  # result links are uddg-encoded
    if not bodies: return None
    return from_text(" ".join(bodies))[:limit] and [x for x in from_text(" ".join(bodies)) if x["slug"]][:limit]


if __name__ == "__main__":
    path = os.environ.get("PRINDEX_PATH", "state/prindex.json")
    ix = Index(path)
    if len(sys.argv) > 1 and sys.argv[1] == "build":
        pages = [l.strip() for l in open(sys.argv[2])] if len(sys.argv) > 2 else []
        print("new %d, total %d, files fetched %d" % ix.build(pages))
    elif len(sys.argv) > 2 and sys.argv[1] == "harvest":  # harvest a saved page: prindex.py harvest page.html
        print("new", ix.add_html(open(sys.argv[2], errors="replace").read())); ix.save()
    elif len(sys.argv) > 2 and sys.argv[1] == "catalog":  # prindex.py catalog FILE: merge the crawler's catalog, then truncate it
        print("new", ix.add_catalog(open(sys.argv[2], encoding="utf-8", errors="replace").read())); ix.save(); open(sys.argv[2], "w").close()
    elif len(sys.argv) > 2 and sys.argv[1] == "find":
        for r in ix.lookup(" ".join(sys.argv[2:])): print(r)
    else:
        print("usage: prindex.py build [pages.txt] | harvest FILE | catalog FILE | find QUERY; stats:", len(ix), "products")
