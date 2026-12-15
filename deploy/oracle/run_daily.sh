#!/usr/bin/env bash
# One daily pass: pull inputs, run WORKERS parallel slices through the home exit node, upload CSVs.
set -uo pipefail
cd /opt/blinkit-crawl
day="$(TZ=Asia/Kolkata date +%F)"; out="out/$day"; mkdir -p "$out" state
git -C engine pull -q --ff-only || true
api="https://api.github.com/repos/$PRIVATE_REPO"
for f in stores.txt prids.txt seeds.txt; do
  curl -fsS -H "Authorization: Bearer $GH_TOKEN" -H "Accept: application/vnd.github.raw" "$api/contents/pids/http/$f" -o "state/$f" || : > "state/$f"
done
seedarg=""; [ -s state/seeds.txt ] && seedarg="--seeds state/seeds.txt"
# the exit node must be reachable and Indian before we start
c="$(curl -s --max-time 30 -x socks5h://127.0.0.1:1055 https://ipinfo.io/country | tr -cd 'A-Z' | head -c 2)"
[ "$c" = "IN" ] || { echo "Not an Indian connection ($c). Is the home PC on and the exit node approved?"; exit 1; }
pids=()
for i in $(seq 1 "$WORKERS"); do
  ./venv/bin/python engine/scripts/http_crawl.py --stores state/stores.txt --prids state/prids.txt $seedarg \
    --out "$out/rows-$i.csv" --shard "$i" --shards "$WORKERS" --limit-stores "${LIMIT_STORES:-0}" --delay "${DELAY:-2.6}" \
    --proxy socks5h://127.0.0.1:1055 > "$out/log-$i.txt" 2>&1 &
  pids+=($!)
done
rc=0; for p in "${pids[@]}"; do wait "$p" || rc=$?; done
# upload to a daily release of the private repo (data stays private)
tag="http-$day"
curl -fsS -X POST -H "Authorization: Bearer $GH_TOKEN" "$api/releases" -d "{\"tag_name\":\"$tag\",\"name\":\"$tag\"}" > /dev/null 2>&1 || true
rid="$(curl -fsS -H "Authorization: Bearer $GH_TOKEN" "$api/releases/tags/$tag" | python3 -c 'import sys,json;print(json.load(sys.stdin)["id"])')"
for f in "$out"/rows-*.csv; do
  curl -fsS -X POST -H "Authorization: Bearer $GH_TOKEN" -H "Content-Type: text/csv" \
    "https://uploads.github.com/repos/$PRIVATE_REPO/releases/$rid/assets?name=$(basename "$f")" --data-binary @"$f" > /dev/null || echo "upload failed: $f"
done
[ "$rc" = 3 ] && echo "ALERT: Blinkit blocked at least one slice (exit 3). Check $out/log-*.txt"
exit "$rc"
