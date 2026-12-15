"""Product text -> Blinkit PRIDs through Blinkit's own search page. Plain requests only (same client as the crawler):
no proxies beyond the crawler's own exit node, no header spoofing. If Blinkit blocks the search we say so and stop.
Results are cached 24 h in a JSON file, keyed by the lower-cased query."""
import json, os, re, threading, time, urllib.parse, urllib.request

URL = "https://blinkit.com/s/?"
TTL = 24 * 3600
BLOCKED = "blocked"  # search() returns this when Blinkit refuses the request (403/429/network): not the same as "no match"
DEFAULT_LATLON = (19.0760, 72.8777)  # Mumbai, when no store is known yet
_LINK = re.compile(r"/prn/([a-z0-9-]+)/prid/(\d+)", re.I)
_PACK = re.compile(r"-(\d+(?:-\d+)?)-?(kg|g|gm|ml|l|ltr|pcs?|pack)(?:-|$)", re.I)
_lock = threading.Lock()


def _get(url, lat, lon):
    """-> html text, or None on any failure. Uses requests (with the crawler's exit-node proxy) when installed, else urllib."""
    hdr = {"lat": str(lat), "lon": str(lon)}
    try:
        import requests
        px = os.environ.get("WA_SEARCH_PROXY", "socks5h://127.0.0.1:1055")
        r = requests.get(url, headers=hdr, timeout=15, proxies={"http": px, "https": px} if px else None)
        return r.text if r.status_code == 200 else None
    except ImportError:
        pass
    except Exception as e:
        print("search failed:", e, flush=True); return None
    try:
        return urllib.request.urlopen(urllib.request.Request(url, headers=hdr), timeout=15).read().decode("utf-8", "replace")
    except Exception as e:
        print("search failed:", e, flush=True); return None


def parse_results(html):
    """Product links on a search page -> [{prid, title, pack}] in page order, de-duplicated.
    The title comes from the link slug ('snackible-ragi-chips-50-g' -> 'Snackible Ragi Chips 50 g')."""
    out, seen = [], set()
    for slug, prid in _LINK.findall(html or ""):
        if prid in seen: continue
        seen.add(prid)
        m = _PACK.search(slug + "-")
        pack = f"{m.group(1).replace('-', '.')} {m.group(2).lower()}" if m else ""
        out.append({"prid": prid, "title": " ".join(w if w.isdigit() else w.capitalize() for w in slug.split("-")), "pack": pack})
    return out


def relevant(results, query, limit=5):
    """Keep results whose title holds every query word (a missing letter or two is fine). Order kept."""
    import difflib
    want = [w for w in re.findall(r"[a-z0-9]+", query.lower()) if len(w) >= 3]
    if not want: return []
    keep = []
    for r in results:
        have = re.findall(r"[a-z0-9]+", r["title"].lower())
        if all(w in have or difflib.get_close_matches(w, have, 1, 0.8) for w in want): keep.append(r)
    return keep[:limit]


class Search:
    def __init__(self, cache_path):
        self.path = cache_path
        try:
            with open(cache_path) as f: self.cache = json.load(f)
        except Exception:
            self.cache = {}

    def __call__(self, query, lat=None, lon=None):
        """-> list of matches ([] = Blinkit answered, nothing matched), or BLOCKED when search could not be reached."""
        key = re.sub(r"\s+", " ", query.strip().lower())
        hit = self.cache.get(key)
        if hit and time.time() - hit["t"] < TTL:
            return hit["r"]
        la, lo = (lat, lon) if lat is not None else DEFAULT_LATLON
        html = _get(URL + urllib.parse.urlencode({"q": query}), la, lo)
        if html is None:
            return BLOCKED
        res = relevant(parse_results(html), query)
        with _lock:
            self.cache[key] = {"t": time.time(), "r": res}
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            with open(self.path + ".tmp", "w") as f: json.dump(self.cache, f)
            os.replace(self.path + ".tmp", self.path)
        return res
