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


# ---- client headline: configurable metrics (WA_METRICS="cheapest,discount,stock") -----------------------
def collect(path, label_of):
    """One pass over a CSV -> stats dict (memory-light: per-product aggregates only)."""
    st = {"listings": 0, "ok": 0, "stores": set(), "prod": {}, "best_disc": None, "disc_sum": 0.0, "disc_n": 0}
    for r in read_rows(path):
        st["listings"] += 1; st["stores"].add(r["location_id"])
        if not in_stock(r):
            continue
        st["ok"] += 1
        p, mrp = num(r["price"]), num(r.get("mrp"))
        name = " ".join(((r.get("name") or "").strip() or f"#{r.get('product_id', '?')}").split())
        a = st["prod"].setdefault(name, {"n": 0, "lo": (p, r["location_id"]), "hi": (p, r["location_id"])})
        a["n"] += 1
        if p < a["lo"][0]: a["lo"] = (p, r["location_id"])
        if p > a["hi"][0]: a["hi"] = (p, r["location_id"])
        if mrp > 0 and p <= mrp:
            d = 100 * (mrp - p) / mrp
            st["disc_sum"] += d; st["disc_n"] += 1
            if st["best_disc"] is None or d > st["best_disc"][0]:
                st["best_disc"] = (d, name, r["location_id"])
    st["label"] = label_of
    return st


def _hero(st):
    return max(st["prod"].items(), key=lambda kv: (kv[1]["n"], kv[0]), default=(None, None))


def _lbl(st, i): return st["label"].get(i, "") or i


def m_cheapest(st):
    n, a = _hero(st)
    return f"💰 Cheapest {n}: ₹{a['lo'][0]:g} ({_lbl(st, a['lo'][1])})" if n else None


def m_priciest(st):
    n, a = _hero(st)
    return f"💎 Priciest {n}: ₹{a['hi'][0]:g} ({_lbl(st, a['hi'][1])})" if n else None


def m_spread(st):
    n, a = _hero(st)
    return f"↔️ {n}: ₹{a['lo'][0]:g} to ₹{a['hi'][0]:g} across {a['n']} stores" if n and a["n"] > 1 else None


def m_discount(st):
    b = st["best_disc"]
    return f"📉 Biggest discount: {b[0]:.0f}% off {b[1]} ({_lbl(st, b[2])})" if b and b[0] >= 1 else None


def m_avg_discount(st):
    return f"🏷️ Average discount: {st['disc_sum'] / st['disc_n']:.0f}%" if st["disc_n"] else None


def m_stock(st):
    return f"🟢 In stock at {100 * st['ok'] / st['listings']:.0f}% of listings" if st["listings"] else None


def m_stores(st):
    return f"📍 {len(st['stores'])} stores · {st['listings']} listings"


METRICS = {"cheapest": m_cheapest, "priciest": m_priciest, "spread": m_spread, "discount": m_discount,
           "avg_discount": m_avg_discount, "stock": m_stock, "stores": m_stores}
DEFAULT_METRICS = "cheapest,discount,stock"


def headline(path, label_of, metrics=DEFAULT_METRICS):
    """Result lines for the Done message, in the order configured. Unknown metric names are skipped."""
    st = collect(path, label_of)
    if not st["ok"]:
        return ["No in-stock listings found in this run."]
    names = [m.strip() for m in (metrics or DEFAULT_METRICS).split(",") if m.strip() in METRICS]
    lines = [l for l in (METRICS[m](st) for m in names) if l]
    return lines or ["No in-stock listings found in this run."]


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
