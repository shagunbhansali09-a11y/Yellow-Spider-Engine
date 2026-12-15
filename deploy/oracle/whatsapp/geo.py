"""Landmark -> (lat, lon) via free OpenStreetMap Nominatim, cached on disk. No AI. 1 request/s, India only."""
import json, os, threading, time, urllib.parse, urllib.request

UA = "blinkit-landmark-lookup/1.0"
_lock, _last = threading.Lock(), [0.0]


class Geocoder:
    def __init__(self, cache_path):
        self.path = cache_path
        try:
            with open(cache_path) as f:
                self.cache = json.load(f)
        except Exception:
            self.cache = {}

    def __call__(self, name, city_hint=""):
        """-> (lat, lon, display_name) or None."""
        key = f"{name.strip().lower()}|{city_hint.strip().lower()}"
        if key in self.cache:
            v = self.cache[key]
            return tuple(v) if v else None
        q = f"{name}, {city_hint}, India" if city_hint else f"{name}, India"
        url = "https://nominatim.openstreetmap.org/search?" + urllib.parse.urlencode(
            {"q": q, "format": "jsonv2", "limit": 1, "countrycodes": "in"})
        with _lock:
            time.sleep(max(0.0, 1.1 - (time.time() - _last[0])))
            try:
                res = json.load(urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=20))
            except Exception as e:
                print("geocode failed:", e, flush=True)
                return None  # not cached: network trouble, try again next time
            _last[0] = time.time()
        v = [float(res[0]["lat"]), float(res[0]["lon"]), res[0].get("display_name", "")[:80]] if res else None
        self.cache[key] = v
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        with open(self.path + ".tmp", "w") as f:
            json.dump(self.cache, f)
        os.replace(self.path + ".tmp", self.path)
        return tuple(v) if v else None
