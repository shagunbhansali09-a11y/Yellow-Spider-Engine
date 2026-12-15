#!/usr/bin/env bash
# One-off crawl for a subset of stores. Usage: run_adhoc.sh JOBDIR JOBID  (JOBDIR/stores.txt exists)
# Separate from the daily run: own output dir, own lock (one ad-hoc job at a time), few workers.
# Last stdout line is the release URL.
set -uo pipefail
cd /opt/blinkit-crawl
jd="$1"; jid="$2"; out="out/adhoc-$jid"; mkdir -p "$out"
exec 9>/var/lock/blinkit-adhoc.lock; flock 9
api="https://api.github.com/repos/$PRIVATE_REPO"
for f in prids.txt seeds.txt; do
  curl -fsS -H "Authorization: Bearer $GH_TOKEN" -H "Accept: application/vnd.github.raw" "$api/contents/pids/http/$f" -o "$jd/$f" || : > "$jd/$f"
done
# product filter from WhatsApp ("prid 1, 2"): crawl only those, no seed pages
if [ -s "$jd/prids.custom" ]; then cp "$jd/prids.custom" "$jd/prids.txt"; : > "$jd/seeds.txt"; fi
seedarg=""; [ -s "$jd/seeds.txt" ] && seedarg="--seeds $jd/seeds.txt"
# persistent store->merchant map (private repo): crawl one store per known merchant, copy rows to the rest
mm="$jd/merchants.json"; mp="https://api.github.com/repos/$PRIVATE_REPO/contents/pids/http/merchants.json"
curl -fsS -H "Authorization: Bearer $GH_TOKEN" -H "Accept: application/vnd.github.raw" "$mp" -o "$mm" || echo '{}' > "$mm"
cp "$jd/stores.txt" "$jd/stores.all"
python3 engine/scripts/merchant_map.py split "$mm" "$jd/stores.all" "$jd/stores.txt" "$jd/followers.json" || cp "$jd/stores.all" "$jd/stores.txt"
c="$(curl -s --max-time 30 -x socks5h://127.0.0.1:1055 https://ipinfo.io/country | tr -cd 'A-Z' | head -c 2)"
[ "$c" = "IN" ] || { echo "Not an Indian connection ($c). Is the home PC on?"; exit 1; }
w="${ADHOC_WORKERS:-6}"; n="$(wc -l < "$jd/stores.txt")"; [ "$n" -lt "$w" ] && w="$n"
pids=()
for i in $(seq 1 "$w"); do
  ./venv/bin/python engine/scripts/http_crawl.py --stores "$jd/stores.txt" --prids "$jd/prids.txt" $seedarg \
    --out "$out/rows-$i.csv" --shard "$i" --shards "$w" --delay "${ADHOC_DELAY:-1.2}" --merchant-cache "$out/mc" --min-mult "${ADHOC_MIN_MULT:-0.7}" \
    --proxy socks5h://127.0.0.1:1055 > "$out/log-$i.txt" 2>&1 &
  pids+=($!)
done
rc=0; for p in "${pids[@]}"; do wait "$p" || rc=$?; done
f="$out/adhoc-$jid.csv"; first=1
for r in "$out"/rows-*.csv; do [ -f "$r" ] || continue
  if [ "$first" = 1 ]; then cat "$r" > "$f"; first=0; else tail -n +2 "$r" >> "$f"; fi; done
[ -s "$f" ] || { echo "no rows produced (exit $rc)"; exit "${rc/0/1}"; }
# learn merchants from the real crawl, then copy rows to follower stores
python3 engine/scripts/merchant_map.py learn "$mm" "$f" > /dev/null 2>&1 && {
  sha="$(curl -fsS -H "Authorization: Bearer $GH_TOKEN" "$mp" 2>/dev/null | python3 -c 'import sys,json;print(json.load(sys.stdin).get("sha",""))' 2>/dev/null)"
  python3 - "$mm" "$sha" > "$jd/mapput.json" <<'PY'
import sys,json,base64
print(json.dumps({"message":"update store-merchant map","content":base64.b64encode(open(sys.argv[1],"rb").read()).decode(),**({"sha":sys.argv[2]} if sys.argv[2] else {})}))
PY
  curl -fsS -X PUT -H "Authorization: Bearer $GH_TOKEN" "$mp" -d @"$jd/mapput.json" > /dev/null 2>&1 || true; }
[ -s "$jd/followers.json" ] && python3 engine/scripts/merchant_map.py expand "$f" "$jd/followers.json"
# row filters from WhatsApp (brand / pack / in stock / discount), applied before upload
if [ -s "$jd/rowfilter.json" ]; then
  python3 whatsapp/analysis.py filter "$f" "$f.tmp" "$jd/rowfilter.json" && mv "$f.tmp" "$f"
  [ "$(wc -l < "$f")" -gt 1 ] || { echo "no rows matched the filters"; exit 1; }
fi
tag="adhoc-$jid"
curl -fsS -X POST -H "Authorization: Bearer $GH_TOKEN" "$api/releases" -d "{\"tag_name\":\"$tag\",\"name\":\"$tag\"}" > /dev/null 2>&1 || true
rel="$(curl -fsS -H "Authorization: Bearer $GH_TOKEN" "$api/releases/tags/$tag")"
rid="$(printf '%s' "$rel" | python3 -c 'import sys,json;print(json.load(sys.stdin)["id"])')"
curl -fsS -X POST -H "Authorization: Bearer $GH_TOKEN" -H "Content-Type: text/csv" \
  "https://uploads.github.com/repos/$PRIVATE_REPO/releases/$rid/assets?name=$(basename "$f")" --data-binary @"$f" > /dev/null || { echo "upload failed"; exit 1; }
echo "https://github.com/$PRIVATE_REPO/releases/tag/$tag"
exit "$rc"
