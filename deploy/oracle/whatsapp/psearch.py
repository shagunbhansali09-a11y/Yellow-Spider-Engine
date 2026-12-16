"""Product text -> Blinkit PRIDs WITHOUT Blinkit's /s/ search (it is blocked for us and we do not bypass it).
Order: 1) local PRID index (prindex.py: sitemap + brand/category pages + links harvested from crawled pages), 0 requests;
2) web-search fallback (Brave API free tier or DuckDuckGo HTML, `site:blinkit.com/prn`), cached 24 h, hits are added to the index.
Pasted Blinkit links / PRIDs are handled in parse.py and never reach here. Zero AI."""
import json, os, re, threading, time
import prindex

TTL = 24 * 3600
BLOCKED = "blocked"  # no index yet AND no search engine answered: not the same as "no match"
_lock = threading.Lock()
parse_results = None  # kept so old imports do not break


def _get(url, lat=None, lon=None):
    """Polite fetch (robots.txt, rate limit). Tests replace this."""
    return prindex.fetch(url)


class Search:
    def __init__(self, cache_path, index_path=None):
        self.path = cache_path
        self.index = prindex.Index(index_path or os.environ.get("PRINDEX_PATH") or os.path.join(os.path.dirname(cache_path), "prindex.json"))
        try:
            with open(cache_path) as f: self.cache = json.load(f)
        except Exception:
            self.cache = {}

    def reload(self):  # after the weekly build / harvest merge
        self.index = prindex.Index(self.index.path)

    def merge_harvest(self, path):
        try:
            with open(path) as f: n = self.index.add_html(f.read())
            if n: self.index.save()
            open(path, "w").close()
            return n
        except OSError:
            return 0

    def __call__(self, query, lat=None, lon=None):
        """-> list of {prid,title,pack} ([] = searched, nothing matched), or BLOCKED when there is no index and no engine answered."""
        key = re.sub(r"\s+", " ", query.strip().lower())
        hit = self.cache.get(key)
        if hit and time.time() - hit["t"] < TTL:
            return hit["r"]
        res = self.index.lookup(query)
        if not res:
            found = prindex.web_search(query) if os.environ.get("PRINDEX_WEB", "1") != "0" else None
            if found:
                self.index.add_html(" ".join(f"/prn/{x['slug']}/prid/{x['prid']}" for x in found)); self.index.save()
                res = self.index.lookup(query)
            elif found is None and not len(self.index):
                return BLOCKED
        if not res:
            return res  # never cache "nothing": the index fills daily and an empty hit would hide it for 24 h
        with _lock:
            self.cache[key] = {"t": time.time(), "r": res}
            os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
            with open(self.path + ".tmp", "w") as f: json.dump(self.cache, f)
            os.replace(self.path + ".tmp", self.path)
        return res
