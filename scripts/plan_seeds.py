#!/usr/bin/env python3
"""Greedy set cover: choose the fewest seed pages that list every wanted PRID.

  plan_seeds.py PRIDS COVERAGE.jsonl OUT_SEEDS [--min-stores N]

COVERAGE.jsonl comes from http_crawl.py --coverage (a page = {"store","seed","pids"}). Works for any
brand mix. A candidate seed is scored by how many still-uncovered wanted PRIDs its page lists,
averaged over the stores where it was fetched (a seed must list a PRID in most sampled stores to count).
Seeds are written in pick order; wanted PRIDs no page covers are left to be fetched directly.
"""
import json, sys
from collections import defaultdict


def main():
    prids = [l.split("#")[0].strip() for l in open(sys.argv[1]) if l.split("#")[0].strip()]
    wanted = set(prids)
    pages = defaultdict(list)  # seed -> list of sets of listed pids (one per store)
    for line in open(sys.argv[2], encoding="utf-8"):
        d = json.loads(line)
        pages[d["seed"]].append(set(d["pids"]) & wanted)
    # per seed: fraction of sampled stores listing each wanted pid
    freq = {}
    for seed, sets in pages.items():
        c = defaultdict(int)
        for s in sets:
            for p in s:
                c[p] += 1
        freq[seed] = {p: n / len(sets) for p, n in c.items()}
    uncovered, picks = set(wanted), []
    while uncovered:
        best, gain = None, 0.0
        for seed, f in freq.items():
            g = sum(v for p, v in f.items() if p in uncovered and v >= 0.5)
            if g > gain:
                best, gain = seed, g
        if best is None or gain < 1:
            break
        picks.append(best)
        uncovered -= {p for p, v in freq[best].items() if v >= 0.5}
    with open(sys.argv[3], "w") as f:
        f.write("".join(p + "\n" for p in picks))
    stores = {json.loads(l)["store"] for l in open(sys.argv[2], encoding="utf-8")}
    print(f"{len(stores)} sampled stores; expected pages per store about {len(picks) + len(uncovered)} ({len(picks)} seeds + {len(uncovered)} direct)")
    print(f"{len(picks)} seeds cover {len(wanted) - len(uncovered)}/{len(wanted)} PRIDs; {len(uncovered)} left for direct fetch")


if __name__ == "__main__":
    main()
