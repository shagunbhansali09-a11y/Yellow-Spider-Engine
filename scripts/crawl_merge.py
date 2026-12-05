#!/usr/bin/env python3
"""Helpers for crawl retry rounds.

A work item is one product (PRID) at one pincode, written "560001:12345" (pincode first).

  crawl_merge.py remaining LIST OUT CSV...      items in LIST that no CSV has a row for (in LIST order)
  crawl_merge.py combine OUT CSV...             one CSV: first file's header, all files' rows
  crawl_merge.py pids CSV                       print the item key of every row of a CSV
  crawl_merge.py remaining-pids LIST OUT DONE   items in LIST not listed in DONE
  crawl_merge.py batches LIST OUTDIR SIZE       split LIST into batch files of up to SIZE items,
                                                never mixing pincodes (the app switches location per
                                                pincode, so one batch = one pincode)
  crawl_merge.py cross PRIDS PINCODES OUT [N]   PINCODES x PRIDS as items, grouped by pincode
                                                (first N items only when N > 0)
  crawl_merge.py chunk LIST I N OUT             contiguous share I (1-based) of N of LIST

A CSV row with a pincode but no PRID (the app writes one when a pincode is unserviceable or its
location could not be set) is reported as "560001:*": every item of that pincode counts as handled,
so the rescue step does not retry a pincode that is simply not served.
"""
import csv
import re
import sys


def read(path):
    with open(path, newline="", encoding="utf-8-sig", errors="replace") as f:
        rows = [r for r in csv.reader(f) if any(c.strip() for c in r)]
    return (rows[0], rows[1:]) if rows else ([], [])


def key_of(text):
    nums = re.findall(r"\d+", text or "")
    if len(nums) >= 2:
        return f"{nums[0]}:{nums[1]}"
    return (text or "").strip()


def pincode_of(item):
    return item.split(":", 1)[0]


def columns(header):
    def find(*names):
        for i, h in enumerate(header):
            if any(n in h.strip().lower() for n in names):
                return i
        return None
    return find("pincode", "pin code"), find("prid", "pid", "sku", "product id")


def csv_keys(path):
    header, rows = read(path)
    pin_col, prid_col = columns(header)
    keys = []
    for r in rows:
        pin = re.search(r"\d{6}", r[pin_col]) if pin_col is not None and len(r) > pin_col else None
        prid = re.search(r"\d+", r[prid_col]) if prid_col is not None and len(r) > prid_col else None
        if pin and prid:
            keys.append(f"{pin.group(0)}:{prid.group(0)}")
        elif pin and not any("switch failed" in c.lower() for c in r):
            # A failed location switch is not an answer: those items stay "still to crawl".
            keys.append(f"{pin.group(0)}:*")
    return keys


def items_of(path):
    with open(path, encoding="utf-8") as f:
        return [key_of(l) for l in f if l.strip() and not l.lstrip().startswith("#")]


def left_after(items, done):
    wild = {k.split(":", 1)[0] for k in done if k.endswith(":*")}
    return [i for i in items if i not in done and pincode_of(i) not in wild]


def write(path, items):
    with open(path, "w", encoding="utf-8") as f:
        f.write("".join(i + "\n" for i in items))


def main():
    cmd, args = sys.argv[1], sys.argv[2:]
    if cmd == "remaining":
        lst, out, csvs = args[0], args[1], args[2:]
        done = set()
        for c in csvs:
            done.update(csv_keys(c))
        items = items_of(lst)
        left = left_after(items, done)
        write(out, left)
        print(f"{len(items) - len(left)} done, {len(left)} remaining")
    elif cmd == "pids":
        for k in csv_keys(args[0]):
            print(k)
    elif cmd == "remaining-pids":
        lst, out, done_file = args[0], args[1], args[2]
        with open(done_file, encoding="utf-8") as f:
            done = {l.strip() for l in f if l.strip()}
        items = items_of(lst)
        left = left_after(items, done)
        write(out, left)
        print(f"{len(items) - len(left)} done, {len(left)} remaining")
    elif cmd == "combine":
        out, csvs = args[0], args[1:]
        header, all_rows = None, []
        for c in csvs:
            h, rows = read(c)
            header = header or h
            all_rows.extend(rows)
        with open(out, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            if header:
                w.writerow(header)
            w.writerows(all_rows)
        print(f"combined {len(csvs)} files, {len(all_rows)} rows")
    elif cmd == "batches":
        lst, outdir, size = args[0], args[1], int(args[2])
        n, cur, cur_pin = 0, [], None
        def flush():
            nonlocal n, cur
            if cur:
                write(f"{outdir}/q{n:04d}", cur)
                n += 1
                cur = []
        for it in items_of(lst):
            pin = pincode_of(it)
            if cur and (pin != cur_pin or len(cur) >= size):
                flush()
            cur_pin = pin
            cur.append(it)
        flush()
        print(n)
    elif cmd == "cross":
        prids_f, pins_f, out = args[0], args[1], args[2]
        limit = int(args[3]) if len(args) > 3 else 0
        def clean(path, pat):
            seen, res = set(), []
            try:
                lines = open(path, encoding="utf-8-sig").read().splitlines()
            except FileNotFoundError:
                lines = []
            for l in lines:
                l = l.strip()
                if not l or l.startswith("#"):
                    continue
                for tok in re.split(r"[,\s]+", l):
                    m = re.search(pat, tok)
                    if m and m.group(0) not in seen:
                        seen.add(m.group(0)); res.append(m.group(0))
            return res
        pins = clean(pins_f, r"\d{6}")
        prids = clean(prids_f, r"\d+")
        items = [f"{p}:{r}" for p in pins for r in prids]
        if limit > 0:
            items = items[:limit]
        write(out, items)
        print(len(items))
    elif cmd == "chunk":
        lst, i, n, out = args[0], int(args[1]), int(args[2]), args[3]
        items = items_of(lst)
        total = len(items)
        lo, hi = (i - 1) * total // n, i * total // n
        write(out, items[lo:hi])
    else:
        sys.exit("unknown command")


if __name__ == "__main__":
    main()
