"""Tiny JSON store for saved groups, alerts and schedules. Atomic writes, thread safe."""
import json, os, threading

_lock = threading.Lock()
EMPTY = {"groups": {}, "schedules": [], "next": 1, "last": {}, "favs": {}, "msgspec": {}}


class Store:
    def __init__(self, path):
        self.path = path
        try:
            with open(path) as f:
                self.d = json.load(f)
        except Exception:
            self.d = json.loads(json.dumps(EMPTY))
        for k, v in EMPTY.items():
            self.d.setdefault(k, json.loads(json.dumps(v)))

    def save(self):
        with _lock:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w") as f:
                json.dump(self.d, f, indent=1)
            os.replace(tmp, self.path)

    def remember_msg(self, wamid, spec, cap=200):
        """Map a sent message id to the request behind it, so replying 'again' to an old result re-runs it."""
        if not wamid: return
        m = self.d["msgspec"]; m[wamid] = spec
        while len(m) > cap: m.pop(next(iter(m)))
        self.save()

    def new_id(self):
        n = self.d["next"]; self.d["next"] = n + 1
        return n

    def add(self, kind, item):
        item["id"] = self.new_id()
        self.d[kind].append(item); self.save()
        return item["id"]

    def remove(self, kind, i):
        before = len(self.d[kind])
        self.d[kind] = [x for x in self.d[kind] if x["id"] != i]
        self.save()
        return len(self.d[kind]) < before
