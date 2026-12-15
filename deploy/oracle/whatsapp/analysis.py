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
    lines = [f"📊 *Summary* · {len(stores)} store{"s" if len(stores) != 1 else ""}, {n} listing{"s" if n != 1 else ""}",
             f"✅ In stock: {100 * ok / n:.0f}% ({ok}/{n})"]
    if prices:
        lines.append(f"💰 Avg price: ₹{statistics.fmean(prices):.0f} (median ₹{statistics.median(prices):.0f})")
        avg = {s: store_sum[s] / store_n[s] for s in store_n if store_n[s] >= 3}
        if len(avg) > 1:
            lo, hi = min(avg, key=avg.get), max(avg, key=avg.get)
            lines.append(f"⬇️ Cheapest store: {lo} {city_of.get(lo, '')} (avg ₹{avg[lo]:.0f})")
            lines.append(f"⬆️ Costliest store: {hi} {city_of.get(hi, '')} (avg ₹{avg[hi]:.0f})")
    return "\n".join(lines)


# ---- brand price audit: how consistent is each product's selling price across stores? ----------------
from collections import Counter

DEFAULT_METRICS = "overall,price,range,oos,notlisted"  # WA_METRICS: lines/segments of the Done headline, in order
DIFF_FIELDS = ["status", "store", "location_id", "product_id", "name", "unit", "price", "mrp", "discount_pct", "stock", "common_price", "diff", "diff_pct", "brand"]
SUM_FIELDS = ["product_id", "name", "unit", "stores_priced", "common_price", "at_common_pct", "min_price", "max_price", "mrp", "below_mrp_pct",
              "avg_discount_pct", "out_of_stock", "not_listed", "stores_differing"]
ST_ORDER = {"DIFFERS": 0, "SAME": 1, "OOS": 2, "NOT LISTED": 3}


def _mode(vals):
    """Most common value; ties go to the lower one."""
    c = Counter(vals)
    return min(c, key=lambda v: (-c[v], v)) if c else 0.0


def audit(path, label_of, store_ids=()):
    """One pass over a crawl CSV -> dict(products=[...worst consistency first], rows=[...], overall, stores).
    Per product: most common price and its share of priced listings, min/max, MRP, share below MRP, OOS and not-listed counts.
    Per store x product row: live price, MRP, discount, stock, difference from the most common price (stores that differ sort first)."""
    by, seen, stores = {}, set(), set(store_ids)
    for r in read_rows(path):
        key = (r["location_id"], r.get("product_id", ""))
        stores.add(r["location_id"])
        if key in seen: continue
        seen.add(key)
        by.setdefault(r.get("product_id", ""), []).append(r)
    products, rows = [], []
    for pid, rs in by.items():
        priced = [num(r["price"]) for r in rs if in_stock(r)]
        common = _mode(round(p, 2) for p in priced)
        mrps = [num(r.get("mrp")) for r in rs if num(r.get("mrp")) > 0]
        mrp = _mode(mrps)
        name = next((r["name"].strip() for r in rs if (r.get("name") or "").strip()), f"#{pid}")
        unit = next((r["unit"].strip() for r in rs if (r.get("unit") or "").strip()), "")
        listed = {r["location_id"] for r in rs}
        diff_stores = []
        prod_rows = []
        for r in rs:
            p, m = num(r["price"]), num(r.get("mrp"))
            x = {"store": label_of.get(r["location_id"], r["location_id"]), "location_id": r["location_id"], "product_id": pid, "name": name, "unit": unit, "price": "", "mrp": f"{m:g}" if m else "",
                 "discount_pct": "", "stock": "OUT OF STOCK", "common_price": f"{common:g}" if common else "", "diff": "", "diff_pct": "",
                 "brand": r.get("brand", ""), "status": "OOS"}
            if in_stock(r):
                d = p - common
                x.update(price=f"{p:g}", stock="IN STOCK", diff=f"{d:+.2f}", diff_pct=f"{100 * d / common:+.1f}" if common else "",
                         discount_pct=f"{100 * (m - p) / m:.1f}" if m > 0 and p <= m else "", status="SAME" if abs(d) < 0.005 else "DIFFERS")
                if x["status"] == "DIFFERS": diff_stores.append((abs(d), x["store"], p))
            prod_rows.append(x)
        nl = [s for s in stores if s not in listed] if store_ids else []
        for sid in nl:
            prod_rows.append({"store": label_of.get(sid, sid), "location_id": sid, "product_id": pid, "name": name, "unit": unit, "price": "", "mrp": "", "discount_pct": "",
                              "stock": "NOT LISTED", "common_price": f"{common:g}" if common else "", "diff": "", "diff_pct": "", "brand": "", "status": "NOT LISTED"})
        prod_rows.sort(key=lambda x: (ST_ORDER[x["status"]], -abs(num(x["diff"])), x["store"]))
        at = sum(1 for p in priced if abs(p - common) < 0.005)
        disc = [100 * (m - p) / m for r in rs if in_stock(r) for p, m in [(num(r["price"]), num(r.get("mrp")))] if m > 0 and p <= m]
        products.append({"product_id": pid, "name": name, "unit": unit, "n": len(priced), "common": common, "share": 100 * at / len(priced) if priced else 0.0,
                         "min": min(priced, default=0), "max": max(priced, default=0), "mrp": mrp,
                         "below_mrp": 100 * sum(1 for r in rs if in_stock(r) and mrp > 0 and num(r["price"]) < mrp) / len(priced) if priced else 0.0,
                         "avg_disc": sum(disc) / len(disc) if disc else 0.0,
                         "oos": sum(1 for r in rs if not in_stock(r)), "not_listed": len(nl), "differing": len(diff_stores),
                         "worst": [(lbl, p) for _, lbl, p in sorted(diff_stores, reverse=True)[:2]]})
        rows.extend(prod_rows)
    products.sort(key=lambda p: (p["share"] if p["n"] else 101, p["name"]))
    order = {p["product_id"]: i for i, p in enumerate(products)}
    rows.sort(key=lambda x: order[x["product_id"]])  # stable: products worst first, inside each the differing stores first
    n_priced = sum(p["n"] for p in products)
    overall = sum(p["share"] * p["n"] for p in products) / n_priced if n_priced else 0.0
    return {"products": products, "rows": rows, "overall": overall, "stores": len(stores)}


def write_audit(res, detail_path, summary_path):
    with open(detail_path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, DIFF_FIELDS, extrasaction="ignore"); w.writeheader(); w.writerows(res["rows"])
    with open(summary_path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f); w.writerow(SUM_FIELDS)
        for p in res["products"]:
            w.writerow([p["product_id"], p["name"], p["unit"], p["n"], f"{p['common']:g}", f"{p['share']:.0f}", f"{p['min']:g}", f"{p['max']:g}",
                        f"{p['mrp']:g}" if p["mrp"] else "", f"{p['below_mrp']:.0f}", f"{p['avg_disc']:.1f}", p["oos"], p["not_listed"], p["differing"]])


def _rng(a, b): return f"₹{a:g}" if a == b else f"₹{a:g}–{b:g}"


PRODUCT_SEGMENTS = {  # one short segment per product, shown in the configured order
    "price": lambda p: f"₹{p['common']:g} at {p['share']:.0f}%" if p["n"] else "no price",
    "range": lambda p: f"range {_rng(p['min'], p['max'])}" if p["n"] and p["min"] != p["max"] else None,
    "mrp": lambda p: f"MRP ₹{p['mrp']:g}" if p["mrp"] else None,
    "below_mrp": lambda p: f"{p['below_mrp']:.0f}% below MRP" if p["mrp"] and p["n"] else None,
    "discount": lambda p: f"avg {p['avg_disc']:.0f}% off" if p["avg_disc"] else None,
    "differs": lambda p: f"{p['differing']} differ" if p["differing"] else None,
    "oos": lambda p: f"{p['oos']} OOS" if p["oos"] else None,
    "notlisted": lambda p: f"{p['not_listed']} not listed" if p["not_listed"] else None}


def audit_lines(res, metrics=DEFAULT_METRICS, top=3, name_len=34):
    """Done-message body: an overall line, then the top N least consistent products with the configured segments and the stores that differ."""
    names = [m.strip() for m in metrics.split(",") if m.strip()]
    ps = res["products"]
    if not ps: return ["No listings found in this run."]
    lines = []
    if "overall" in names:
        lines.append(f"📍 {res['stores']} store{'' if res['stores'] == 1 else 's'} · {len(ps)} product{'s' if len(ps) != 1 else ''} · {res['overall']:.0f}% of listings at their most common price")
    segs = [m for m in names if m in PRODUCT_SEGMENTS]
    for p in ps[:top]:
        nm = p["name"] if len(p["name"]) <= name_len else p["name"][:name_len - 1] + "…"
        parts = [t for m in segs if (t := PRODUCT_SEGMENTS[m](p))]
        lines.append("• " + " · ".join([nm] + parts))
        if p["worst"]:
            lines.append("   ↳ differs: " + ", ".join(f"{lbl} ₹{pr:g}" for lbl, pr in p["worst"]))
    if len(ps) > top:
        lines.append(f"…and {len(ps) - top} more in the file")
    return lines


def target_line(path, target, ids=None):
    """Share of in-stock listings priced exactly at the target (₹), as one Done-summary line. None when nothing is in stock."""
    n = hit = 0
    for r in read_rows(path, ids):
        if in_stock(r):
            n += 1; hit += abs(num(r.get("price")) - target) < 0.005
    if not n: return None
    return f"🎯 {100 * hit / n:.0f}% of listings at ₹{target:g} ({hit}/{n} in stock)" + ("" if hit == n else f" · {n - hit} differ")


def norm_pack(s):
    return re.sub(r"[^a-z0-9.]", "", (s or "").lower())


def row_ok(r, f):
    """f: dict(brand, pack, instock, discount). Case-insensitive; brand/pack are substring matches."""
    if f.get("brand"):  # "a|b" = any of
        hay = f"{(r.get('brand') or '').lower()} {(r.get('name') or '').lower()}"
        if not any(b.strip() and b.strip() in hay for b in f["brand"].split("|")):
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
