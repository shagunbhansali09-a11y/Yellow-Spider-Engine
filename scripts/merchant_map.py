#!/usr/bin/env python3
"""Persistent store -> merchant_id map so duplicate stores cost 0 pages.
  split  MAP STORES REPS FOLLOWERS   crawl only one store per known merchant (REPS); FOLLOWERS = json {sid: [rep_sid, lat, lon]}
  expand CSV FOLLOWERS               append each follower's rows as copies of its rep's rows
  learn  MAP CSV                     record each crawled store's merchant (most common merchant_id in its rows)
MAP json: {sid: {"m": merchant_id, "d": "YYYY-MM-DD"}}. Entries older than MAX_AGE_DAYS are ignored (re-verified by a real crawl)."""
import csv, json, sys
from collections import Counter
from datetime import date, timedelta

MAX_AGE_DAYS = 14


def load(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def split(mp, stores, reps, followers):
    m, cutoff = load(mp), str(date.today() - timedelta(days=MAX_AGE_DAYS))
    first, fol, out = {}, {}, []
    for line in open(stores, encoding="utf-8"):
        p = line.split()
        if len(p) < 3:
            continue
        e = m.get(p[0])
        if e and e.get("d", "") >= cutoff and e["m"] in first:
            fol[p[0]] = [first[e["m"]], p[1], p[2]]
        else:
            if e and e.get("d", "") >= cutoff:
                first[e["m"]] = p[0]
            out.append(line if line.endswith("\n") else line + "\n")
    open(reps, "w", encoding="utf-8").writelines(out)
    json.dump(fol, open(followers, "w"))
    print(f"{len(out)} stores to crawl, {len(fol)} copied from a store with the same merchant")


def expand(csv_path, followers):
    fol = json.load(open(followers))
    if not fol:
        return
    with open(csv_path, newline="", encoding="utf-8") as f:
        rd = csv.DictReader(f); names = rd.fieldnames; rows = list(rd)
    by = {}
    for r in rows:
        by.setdefault(r["location_id"], []).append(r)
    add = [dict(r, location_id=sid, lat=lat, lon=lon) for sid, (rep, lat, lon) in fol.items() for r in by.get(rep, [])]
    with open(csv_path, "a", newline="", encoding="utf-8") as f:
        csv.DictWriter(f, names).writerows(add)
    print(f"{len(add)} rows copied to {len(fol)} stores")


def learn(mp, csv_path):
    m, today = load(mp), str(date.today())
    cnt = {}
    with open(csv_path, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            cnt.setdefault(r["location_id"], Counter())[r["merchant_id"]] += 1
    for sid, c in cnt.items():
        m[sid] = {"m": c.most_common(1)[0][0], "d": today}
    json.dump(m, open(mp, "w"), separators=(",", ":"))
    print(f"map has {len(m)} stores")


if __name__ == "__main__":
    {"split": split, "expand": expand, "learn": learn}[sys.argv[1]](*sys.argv[2:])
