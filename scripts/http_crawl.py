#!/usr/bin/env python3
"""Plain-HTTP Blinkit crawl: one product page per (store, seed PRID) returns ~30 products
(price, MRP, stock, pack size) for that store. A seed is skipped when an earlier page for the
same store already listed it, so a store needs far fewer pages than PRIDs.

  http_crawl.py --stores STORES --prids PRIDS --out OUT.csv [--shard I --shards N] [--limit-stores K]

STORES: lines "<location id> <lat> <lon>". PRIDS: one PRID per line (# comments ok); order = seed priority.
Only identifies itself with the default requests User-Agent; paces with jitter; backs off on 403/429.
"""
import argparse, csv, json, os, random, re, sys, time
from datetime import datetime, timedelta, timezone

import requests

URL = os.environ.get("BLINKIT_URL", "https://blinkit.com/prn/x/prid/{}")
CART = re.compile(rb'"cart_item":(\{[^{}]*\})')  # bytes: skip decoding the ~550 KB page to str
FIELDS = ["date", "time", "location_id", "lat", "lon", "merchant_id", "product_id", "name", "unit",
          "price", "mrp", "inventory", "brand", "seed_prid"]
IST = timezone(timedelta(hours=5, minutes=30))


def read_list(path):
    with open(path, encoding="utf-8") as f:
        return [l.split("#")[0].strip() for l in f if l.split("#")[0].strip()]


def parse(html):  # html: bytes or str
    if isinstance(html, str):
        html = html.encode()
    out = {}
    for m in CART.finditer(html):
        try:
            d = json.loads(m.group(1))
        except ValueError:
            continue
        pid = str(d.get("product_id", ""))
        if pid:
            out[(str(d.get("merchant_id", "")), pid)] = d
    return out


def _path(d, k):
    return os.path.join(d, re.sub(r"[^\w.-]", "_", k))


def _read(d, k):
    try:
        with open(_path(d, k), encoding="utf-8") as f:
            return f.read()
    except OSError:
        return None


def _write(d, k, text):  # atomic: concurrent workers never see half a file
    tmp = f"{_path(d, k)}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, _path(d, k))


def _fresh(d, merchant, ttl):
    p = _path(d, f"m-{merchant}")
    try:
        if time.time() - os.path.getmtime(p) > ttl:
            return None
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def own_m(rows):
    from collections import Counter
    return Counter(r["merchant_id"] for r in rows).most_common(1)[0][0]


class Blocked(Exception):
    pass


HARVEST = os.environ.get("PRINDEX_HARVEST", "")  # file: product links seen on fetched pages, merged into the bot's PRID index
_LINK = re.compile(rb"/prn/([a-z0-9][a-z0-9-]*)/prid/(\d+)", re.I)


def harvest(content):
    if not HARVEST: return
    found = {m for m in _LINK.findall(content) if m[0].lower() != b"x"}
    if found:
        with open(HARVEST, "a") as f: f.write("".join(f"/prn/{a.decode().lower()}/prid/{b.decode()}\n" for a, b in found))


CATALOG = os.environ.get("PRINDEX_CATALOG", "")  # file: every product (id, name, unit, brand) seen on fetched pages -> the bot's PRID index


def catalog(items):
    if not CATALOG or not items: return
    seen = {}
    for d in items.values():
        pid, name = str(d.get("product_id", "")), str(d.get("product_name", "")).strip()
        if pid and name: seen[pid] = "\t".join((pid, name.replace("\t", " "), str(d.get("unit", "")).replace("\t", " "), str(d.get("brand", "")).replace("\t", " ")))
    with open(CATALOG, "a", encoding="utf-8") as f: f.write("\n".join(seen.values()) + "\n")


def fetch(sess, prid, lat, lon, stats, pace):
    wait = 60
    for attempt in range(4):
        r = sess.get(URL.format(prid), headers={"lat": lat, "lon": lon}, timeout=40)
        stats["req"] += 1
        stats["bytes"] += int(r.headers.get("Content-Length") or len(r.content) // 9)
        if r.status_code == 200:
            pace["clean"] += 1
            harvest(r.content)
            if pace["clean"] >= 40:  # 40 clean pages in a row: recover from backoff, then ease down to the floor
                pace["mult"] = max(pace["floor"], pace["mult"] * 0.8); pace["clean"] = 0
            return r.content
        if r.status_code in (403, 429) or r.status_code >= 500:
            stats["blocked"] += 1
            pace["mult"] = min(pace["mult"] * 2, 6.0)  # slow down for the rest of this job
            pace["clean"] = 0
            print(f"  HTTP {r.status_code} for {prid}; backing off {wait}s", file=sys.stderr, flush=True)
            time.sleep(wait + random.uniform(0, 10))
            wait *= 2
            continue
        return b""  # 404 etc: product not listed
    raise Blocked(prid)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stores", required=True)
    ap.add_argument("--prids", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--seeds", help="optional file of seed PRIDs in fetch order (from plan_seeds.py); any PRIDs, any brand")
    ap.add_argument("--exhaustive", action="store_true", help="fetch every seed even if already seen (for the planning pilot)")
    ap.add_argument("--sample", type=int, default=0, help="use N stores spread evenly over the whole list (planning pilot across cities)")
    ap.add_argument("--hubs", type=int, default=0, help="planning pilot: after the PRID pages, also fetch the K non-listed products that appear most often in carousels, to find hub pages")
    ap.add_argument("--proxy", help="e.g. socks5h://127.0.0.1:1055 (Tailscale userspace exit node)")
    ap.add_argument("--coverage", help="append one JSON line per page: store, seed, product ids listed (for plan_seeds.py)")
    ap.add_argument("--shard", type=int, default=1)
    ap.add_argument("--shards", type=int, default=1)
    ap.add_argument("--limit-stores", type=int, default=0)
    ap.add_argument("--delay", type=float, default=3.0, help="mean seconds between requests (jitter 0.5x-1.5x)")
    ap.add_argument("--merchant-cache", help="shared dir: stores served by the same merchant_id reuse one crawl (prices are per merchant, not per lat/lon)")
    ap.add_argument("--merchant-ttl", type=int, default=1800, help="seconds a cached merchant crawl stays valid")
    ap.add_argument("--min-mult", type=float, default=1.0, help="adaptive pace floor: delay multiplier may fall from 1.0 to this while all responses are 200 (default 1.0 = off)")
    ap.add_argument("--keep-all-brands", action="store_true", help="also keep products that are not in the PRID list (any brand)")
    a = ap.parse_args()

    stores = [l.split() for l in read_list(a.stores)]
    if a.sample:
        step = max(1, len(stores) // a.sample)
        stores = stores[::step][:a.sample]
    stores = stores[a.shard - 1::a.shards]
    if a.limit_stores:
        stores = stores[:a.limit_stores]
    wanted = set(read_list(a.prids))
    seeds = (read_list(a.seeds) if a.seeds else []) + read_list(a.prids)
    cov = open(a.coverage, "a", encoding="utf-8") if a.coverage else None
    sess = requests.Session()
    if a.proxy:
        sess.proxies = {"http": a.proxy, "https": a.proxy}
    stats = {"req": 0, "bytes": 0, "blocked": 0, "stores": 0, "rows": 0, "missing": 0, "shared": 0}
    pace = {"mult": 1.0, "clean": 0, "floor": a.min_mult}
    mc = a.merchant_cache
    if mc:
        os.makedirs(mc, exist_ok=True)
    consecutive_fail = 0
    stopped = False
    with open(a.out, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, FIELDS)
        w.writeheader()
        for sid, lat, lon in stores:
            seen, rows, hub_log = set(), [], []
            shared = None
            try:
                known = _read(mc, f"s-{sid}") if mc else None  # earlier run: this store's merchant
                if known and (shared := _fresh(mc, known, a.merchant_ttl)) is not None:
                    seen = set(wanted)
                for seed in seeds:
                    if not a.exhaustive and not wanted - seen:
                        break  # every PRID on the list was seen at this store
                    if seed in seen and not a.exhaustive:
                        continue
                    time.sleep(a.delay * pace["mult"] * random.uniform(0.5, 1.5))
                    html = fetch(sess, seed, lat, lon, stats, pace)
                    items = parse(html)
                    catalog(items)
                    # the store's own merchant is the one serving the seed itself
                    own = next((m for (m, p) in items if p == seed), None)
                    if own is None:
                        own = max({m for m, _ in items} or {""}, key=lambda m: sum(1 for k in items if k[0] == m))
                    if mc and own and shared is None and not a.exhaustive and not a.hubs:
                        _write(mc, f"s-{sid}", own)
                        shared = _fresh(mc, own, a.merchant_ttl)  # another store already crawled this merchant
                    hub_log.append({p for (m, p) in items if m == own})
                    if cov:
                        cov.write(json.dumps({"store": sid, "seed": seed, "pids": sorted({p for (m, p) in items if m == own})}) + "\n")
                    for (m, p), d in items.items():
                        if m == own:
                            seen.add(p)
                        brand = str(d.get("brand", ""))
                        if p not in wanted and not a.keep_all_brands:
                            continue
                        now = datetime.now(IST)
                        rows.append({"date": now.strftime("%Y-%m-%d"), "time": now.strftime("%H:%M:%S"),
                                     "location_id": sid, "lat": lat, "lon": lon, "merchant_id": m, "product_id": p,
                                     "name": d.get("product_name", ""), "unit": d.get("unit", ""),
                                     "price": d.get("price", ""), "mrp": d.get("mrp", ""),
                                     "inventory": d.get("inventory", ""), "brand": brand, "seed_prid": seed})
                    consecutive_fail = 0
                    if shared is not None:
                        break
                if a.hubs:
                    cnt = {}
                    for line in hub_log:
                        for p in line:
                            if p not in wanted:
                                cnt[p] = cnt.get(p, 0) + 1
                    for hp in sorted(cnt, key=cnt.get, reverse=True)[:a.hubs]:
                        time.sleep(a.delay * pace["mult"] * random.uniform(0.5, 1.5))
                        html = fetch(sess, hp, lat, lon, stats, pace)
                        items = parse(html)
                        own = next((m for (m, p) in items if p == hp), None)
                        if own is None:
                            continue
                        if cov:
                            cov.write(json.dumps({"store": sid, "seed": hp, "pids": sorted({p for (m, p) in items if m == own})}) + "\n")
            except Blocked as e:
                consecutive_fail += 1
                print(f"store {sid}: blocked on {e}", file=sys.stderr, flush=True)
                if consecutive_fail >= 3:
                    print("3 stores in a row blocked; stopping this shard", file=sys.stderr)
                    w.writerows(rows); stopped = True; break
            except requests.RequestException as e:
                print(f"store {sid}: {e}", file=sys.stderr, flush=True)
            if shared is not None:
                stats["shared"] += 1
                rows = [dict(r, location_id=sid, lat=lat, lon=lon) for r in shared]
            elif mc and rows and not stopped:
                m = own_m(rows)
                _write(mc, f"m-{m}", json.dumps([r for r in rows if r["merchant_id"] == m]))
            uniq = {(r["merchant_id"], r["product_id"]): r for r in rows}
            w.writerows(uniq.values()); f.flush()
            stats["stores"] += 1; stats["rows"] += len(uniq)
            stats["missing"] += len(wanted - {r["product_id"] for r in uniq.values()})
            if stats["stores"] % 10 == 0:
                print(json.dumps(stats), flush=True)
    if cov:
        cov.close()
    print("done", json.dumps(stats), flush=True)
    if stopped:
        sys.exit(3)  # blocked: the workflow raises an alert
    sys.exit(0 if stats["stores"] else 1)


if __name__ == "__main__":
    main()
