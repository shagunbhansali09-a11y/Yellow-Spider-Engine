#!/usr/bin/env python3
"""One-time, offline enrichment of location_map.csv with locality / neighbourhood / pincode / state
via free OpenStreetMap Nominatim reverse geocoding (max 1 request/second, per their usage policy).
Resumable: every answer is cached in CACHE (jsonl) so a rerun only asks for missing stores.
Usage: enrich_map.py location_map.csv location_map_enriched.csv cache.jsonl [--limit N]
Standard library only. No AI. The bot reads the new columns; it never calls Nominatim itself."""
import csv, json, os, sys, time, urllib.parse, urllib.request

UA = "blinkit-map-enrich/1.0 (one-time offline job)"
NEW = ["locality", "neighbourhood", "pincode", "state"]


def pick(a, *keys):
    for k in keys:
        if a.get(k):
            return a[k]
    return ""


def reverse(lat, lon):
    q = urllib.parse.urlencode({"format": "jsonv2", "addressdetails": 1, "zoom": 16, "accept-language": "en", "lat": lat, "lon": lon})
    req = urllib.request.Request("https://nominatim.openstreetmap.org/reverse?" + q, headers={"User-Agent": UA})
    a = json.load(urllib.request.urlopen(req, timeout=30)).get("address", {})
    return {"locality": pick(a, "suburb", "city_district", "village", "town", "county"),
            "neighbourhood": pick(a, "neighbourhood", "quarter", "residential", "hamlet"),
            "pincode": a.get("postcode", "").replace(" ", ""), "state": a.get("state", "")}


def main(src, dst, cache_path, limit=0):
    cache = {}
    if os.path.exists(cache_path):
        for l in open(cache_path):
            d = json.loads(l); cache[d["id"]] = d
    rows = list(csv.DictReader(open(src, newline="", encoding="utf-8")))
    cf = open(cache_path, "a")
    asked = 0
    for r in rows:
        if r["id"] in cache or (limit and asked >= limit):
            continue
        t0 = time.time()
        for attempt in range(4):
            try:
                d = reverse(r["lat"], r["lon"]); break
            except Exception as e:
                print("retry", r["id"], e, flush=True); time.sleep(5 * (attempt + 1)); d = None
        if d is None:
            continue
        d["id"] = r["id"]; cache[r["id"]] = d
        cf.write(json.dumps(d) + "\n"); cf.flush(); asked += 1
        if asked % 50 == 0:
            print(f"{len(cache)}/{len(rows)}", flush=True)
        time.sleep(max(0.0, 1.05 - (time.time() - t0)))  # at most 1 request/second, latency included
    fields = [k for k in rows[0].keys() if k not in NEW] + NEW
    with open(dst, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fields); w.writeheader()
        for r in rows:
            w.writerow({**r, **{k: cache.get(r["id"], {}).get(k, "") for k in NEW}})
    print(f"wrote {dst}: {sum(1 for r in rows if r['id'] in cache)}/{len(rows)} enriched")


if __name__ == "__main__":
    a = [x for x in sys.argv[1:] if not x.startswith("--")]
    lim = int(sys.argv[sys.argv.index("--limit") + 1]) if "--limit" in sys.argv else 0
    if lim: a = [x for x in a if x != str(lim)]
    main(a[0], a[1], a[2], lim)
