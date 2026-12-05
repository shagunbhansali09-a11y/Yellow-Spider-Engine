#!/usr/bin/env bash
# Fetch PIDs from the PRIVATE repo and pick this machine's share.
#   fetch_pids.sh <shard> <shards>    -> share number <shard> of <shards> (contiguous chunk, grouped by pincode)
#   fetch_pids.sh rescue <shards>     -> every PID the crawl machines did not finish
# Writes pids/full.txt and pids/test.txt (work items "pincode:prid") and sets the step output "count".
# Prints counts only.
set -euo pipefail
cd "$(dirname "$0")/.."
who="$1"; shards="$2"
mode="${CRAWL_MODE:-full}"; limit="${LIMIT:-0}"; key="${RUN_KEY:?}"
mkdir -p pids .state
# Private inputs: pids/prids_<mode>.txt (one PRID per line) and pids/pincodes_<mode>.txt (one pincode per line).
# A work item is one PRID at one pincode ("560001:12345"). The list is grouped by pincode so each
# machine switches location as rarely as possible.
gh api "repos/$GH_REPO/contents/pids/pincode_gps.txt" -H "Accept: application/vnd.github.raw" > .state/pincode_gps.txt 2>/dev/null \
  || : > .state/pincode_gps.txt
gh api "repos/$GH_REPO/contents/pids/probe_links.b64" -H "Accept: application/vnd.github.raw" 2>/dev/null | base64 -d > .state/probe_links.txt \
  || : > .state/probe_links.txt
for f in full test; do
  for kind in prids pincodes; do
    gh api "repos/$GH_REPO/contents/pids/${kind}_$f.txt" -H "Accept: application/vnd.github.raw" > ".state/${kind}_$f.txt" 2>/dev/null \
      || : > ".state/${kind}_$f.txt"
  done
  python3 scripts/crawl_merge.py cross ".state/prids_$f.txt" ".state/pincodes_$f.txt" ".state/list_$f.txt" "$limit" > /dev/null
done

share() { python3 scripts/crawl_merge.py chunk ".state/list_$2.txt" "$1" "$shards" /dev/stdout; }

shards_leftovers() {  # everything the crawl machines left -> .state/rescue.txt
  # [MIDRUN v1] A machine can have three kinds of files: its own latest list (what it kept),
  # a claim takeover (h<i>: a standby took the whole leftover), and a mid-run cut (c<i>: a
  # standby took the end of the list). Each PID is counted once; the awk at the end dedupes.
  local dl="$1" i latest own hand cutp concl jobs_json cutpid
  jobs_json="$(GH_TOKEN="${PUBLIC_TOKEN:-}" GH_REPO="${GITHUB_REPOSITORY:-}" gh api \
    "repos/${GITHUB_REPOSITORY:-x}/actions/runs/${GITHUB_RUN_ID:-0}/attempts/${GITHUB_RUN_ATTEMPT:-1}/jobs?per_page=50" 2>/dev/null || echo '{}')"
  : > .state/rescue.txt
  for i in $(seq 1 "$shards"); do
    own="$(ls "$dl"/missing-"$key"-"$i"-*.txt 2>/dev/null | sort | tail -1 || true)"
    hand="$(ls "$dl"/missing-"$key"-h"$i"-*.txt 2>/dev/null | sort | tail -1 || true)"
    cutp="$(ls "$dl"/missing-"$key"-c"$i"-*.txt 2>/dev/null | sort | tail -1 || true)"
    concl="$(printf '%s' "$jobs_json" | python3 -c "import json,sys
try: j=json.load(sys.stdin)
except Exception: j={}
print(next((x.get('conclusion') or '' for x in j.get('jobs',[]) if x.get('name')=='crawl ($i)'),''))" 2>/dev/null || true)"
    # Own list: skip it when a standby took the whole leftover and reported (h<i> covers it).
    if [ -n "$own" ] && { [ ! -f "$dl/claim-$key-$i.txt" ] || [ -z "$hand" ]; }; then
      grep -v '^#' "$own" >> .state/rescue.txt || true
    fi
    [ -n "$hand" ] && { grep -v '^#' "$hand" >> .state/rescue.txt || true; }
    if [ -n "$cutp" ]; then
      grep -v '^#' "$cutp" >> .state/rescue.txt || true
    elif [ -f "$dl/cut-$key-$i.txt" ]; then
      # A standby took the end but never reported (it died early): its part is the tail from the cut.
      cutpid="$(awk 'NR==1{print $1}' "$dl/cut-$key-$i.txt")"
      share "$i" "$mode" | awk -v c="$cutpid" 'f||$0==c{f=1} f' >> .state/rescue.txt || true
      echo "Machine $i: a standby took the end of its list and left no report; that tail goes to the rescue machine."
    fi
    if [ -z "$own" ] && [ -z "$hand" ] && [ -z "$cutp" ] && [ ! -f "$dl/cut-$key-$i.txt" ]; then
      if [ "$concl" = "success" ]; then
        echo "::warning::Machine $i finished but left no progress file; not re-crawling its share (avoids duplicates)."
      else
        echo "Machine $i (${concl:-unknown}) left no progress file; its whole share goes to the rescue machine."
        share "$i" "$mode" >> .state/rescue.txt
      fi
    fi
  done
}

if [ "$who" != "rescue" ] && [ "$who" != "rescue2" ]; then
  for f in full test; do share "$who" "$f" > "pids/$f.txt"; done
else
  dl="$(mktemp -d)"
  gh release download runs -p "missing-$key-*" -D "$dl" > /dev/null 2>&1 || true
  gh release download runs -p "cut-$key-*" -D "$dl" > /dev/null 2>&1 || true
  gh release download runs -p "claim-$key-*" -D "$dl" > /dev/null 2>&1 || true
  first="$(ls "$dl"/missing-"$key"-rescue-*.txt 2>/dev/null | sort | tail -1 || true)"
  if [ "$who" = "rescue2" ] && [ -n "$first" ]; then
    grep -v '^#' "$first" > .state/rescue.txt || true
  else
    shards_leftovers "$dl"
  fi
  awk 'NF && !/^#/ && !seen[$0]++' .state/rescue.txt > "pids/$mode.txt"
  other=$([ "$mode" = full ] && echo test || echo full); : > "pids/$other.txt"
  rm -rf "$dl"
fi
count="$(grep -c . "pids/$mode.txt" || true)"
echo "${who^} machine: ${count:-0} items ($mode)."
echo "count=${count:-0}" >> "${GITHUB_OUTPUT:-/dev/null}"
