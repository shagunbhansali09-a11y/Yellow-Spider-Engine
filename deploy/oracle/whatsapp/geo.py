"""Place name -> (lat, lon, display_name). Free, no AI: Photon (Komoot) first, OSM Nominatim as backup, cached on disk.
Cache hits cost nothing. A failed lookup caused by network trouble is never cached."""
import json, os, threading, time, urllib.parse, urllib.request

UA = "yellow-spider-landmark-lookup/1.0 (price research bot)"
PHOTON = "https://photon.komoot.io/api/?"
NOMINATIM = "https://nominatim.openstreetmap.org/search?"
TIMEOUT = 3.0
_lock, _last = threading.Lock(), [0.0]


def _http_json(url, timeout):
    return json.load(urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=timeout))


def _photon(q, timeout):
    """-> hit or None. Raises on network errors."""
    res = _http_json(PHOTON + urllib.parse.urlencode({"q": q, "limit": 3}), timeout)
    for f in res.get("features", []):
        p, (lon, lat) = f.get("properties", {}), f["geometry"]["coordinates"][:2]
        if p.get("countrycode", "IN") != "IN": continue
        bits = [p.get(k) for k in ("name", "district", "city", "state") if p.get(k)]
        return [float(lat), float(lon), ", ".join(dict.fromkeys(bits))[:80]]
    return None


def _nominatim(q, timeout):
    with _lock:
        time.sleep(max(0.0, 1.1 - (time.time() - _last[0])))
        try:
            res = _http_json(NOMINATIM + urllib.parse.urlencode({"q": q, "format": "jsonv2", "limit": 1, "countrycodes": "in"}), timeout)
        finally:
            _last[0] = time.time()
    return [float(res[0]["lat"]), float(res[0]["lon"]), res[0].get("display_name", "")[:80]] if res else None


class Geocoder:
    def __init__(self, cache_path):
        self.path = cache_path
        try:
            with open(cache_path) as f: self.cache = json.load(f)
        except Exception:
            self.cache = {}

    def __call__(self, name, city_hint=""):
        """-> (lat, lon, display_name) or None."""
        key = f"{name.strip().lower()}|{city_hint.strip().lower()}"
        if key in self.cache:
            v = self.cache[key]
            return tuple(v) if v else None
        q = " ".join(x for x in (name.strip(), city_hint.strip()) if x) + " India"
        v, reached = None, False
        for fn, to in ((_photon, TIMEOUT), (_nominatim, 10)):
            try:
                v = fn(q, to); reached = True
            except Exception as e:
                print("geocode", fn.__name__, "failed:", e, flush=True); continue
            if v: break
        if not v and not reached:
            return None  # network trouble: try again next time
        self.cache[key] = v
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        with open(self.path + ".tmp", "w") as f: json.dump(self.cache, f)
        os.replace(self.path + ".tmp", self.path)
        return tuple(v) if v else None
