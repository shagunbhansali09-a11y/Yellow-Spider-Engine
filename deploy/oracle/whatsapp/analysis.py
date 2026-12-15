"""Plain-code post-processing of crawl CSVs: row filters, summary, xlsx. No AI, low memory."""
import csv, re, statistics
from collections import defaultdict


def num(x):
    try: return float(x)
    except (TypeError, ValueError): return 0.0


def read_rows(path, ids=None):
    """Yield dict rows, optionally only for a set of location ids."""
    with open(path, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if ids is None or r["location_id"] in ids:
                yield r


def in_stock(r):
    return num(r.get("inventory")) > 0 and num(r.get("price")) > 0


def summary(path, city_of):
    """Short text summary of one CSV. city_of: location_id -> city."""
    n = ok = 0
    store_sum, store_n, prices = defaultdict(float), defaultdict(int), []
    stores = set()
    for r in read_rows(path):
        n += 1; stores.add(r["location_id"])
        if in_stock(r):
            ok += 1; p = num(r["price"]); prices.append(p)
            store_sum[r["location_id"]] += p; store_n[r["location_id"]] += 1
    if not n:
        return "No rows."
    lines = [f"📊 *Summary* · {len(stores)} stores, {n} listings",
             f"✅ In stock: {100 * ok / n:.0f}% ({ok}/{n})"]
    if prices:
        lines.append(f"💰 Avg price: ₹{statistics.fmean(prices):.0f} (median ₹{statistics.median(prices):.0f})")
        avg = {s: store_sum[s] / store_n[s] for s in store_n if store_n[s] >= 3}
        if len(avg) > 1:
            lo, hi = min(avg, key=avg.get), max(avg, key=avg.get)
            lines.append(f"⬇️ Cheapest store: {lo} {city_of.get(lo, '')} (avg ₹{avg[lo]:.0f})")
            lines.append(f"⬆️ Costliest store: {hi} {city_of.get(hi, '')} (avg ₹{avg[hi]:.0f})")
    return "\n".join(lines)


def norm_pack(s):
    return re.sub(r"[^a-z0-9.]", "", (s or "").lower())


def row_ok(r, f):
    """f: dict(brand, pack, instock, discount). Case-insensitive; brand/pack are substring matches."""
    if f.get("brand") and f["brand"] not in (r.get("brand") or "").lower() and f["brand"] not in (r.get("name") or "").lower():
        return False
    if f.get("pack") and f["pack"] not in norm_pack(r.get("unit")):
        return False
    if f.get("instock") and not in_stock(r):
        return False
    if f.get("discount"):
        mrp, p = num(r.get("mrp")), num(r.get("price"))
        if not (mrp > 0 and p > 0 and 100 * (mrp - p) / mrp > f["discount"]):
            return False
    return True


def filter_csv(src, dst, f):
    """Write only rows passing f to dst. Returns (kept, total)."""
    kept = total = 0
    with open(src, newline="", encoding="utf-8") as fi, open(dst, "w", newline="", encoding="utf-8") as fo:
        rd = csv.DictReader(fi); w = csv.DictWriter(fo, rd.fieldnames); w.writeheader()
        for r in rd:
            total += 1
            if row_ok(r, f):
                w.writerow(r); kept += 1
    return kept, total


def make_xlsx(path, out_xlsx, city_of):
    """One sheet per city. Needs openpyxl; returns False if missing."""
    try:
        from openpyxl import Workbook
    except Exception:
        return False
    wb = Workbook(write_only=True); sheets = {}; head = None
    for r in read_rows(path):
        if head is None:
            head = list(r.keys())
        c = (city_of.get(r["location_id"], "other") or "other")[:31].replace("/", "-")
        if c not in sheets:
            sheets[c] = wb.create_sheet(c); sheets[c].append(head)
        sheets[c].append([r[k] for k in head])
    if not sheets:
        return False
    wb.save(out_xlsx)
    return True


if __name__ == "__main__":  # python3 analysis.py filter SRC DST FILTER.json  (used by run_adhoc.sh)
    import json, sys
    if len(sys.argv) == 5 and sys.argv[1] == "filter":
        k, t = filter_csv(sys.argv[2], sys.argv[3], json.load(open(sys.argv[4])))
        print(f"kept {k}/{t}")
