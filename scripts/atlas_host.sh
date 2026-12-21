#!/usr/bin/env bash
# A spare Linux host builds atlas pages past the runner's front, one page at a time, forever.
# Never writes the runner's ledger: each page is recorded in the breadth ledger the map reads.
# Needs /etc/earthcraft/hf_token (a dataset write token). configs/oci/cloud-init.yaml installs it as a service.
set -uo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
cd "$ROOT"
WORK=${EARTHCRAFT_ATLAS_WORK:-$ROOT/runs/scratch/host}
PY=$ROOT/.venv/bin/python
export HF_TOKEN=${HF_TOKEN:-$(cat /etc/earthcraft/hf_token 2>/dev/null)} PYTHONPATH=$ROOT/scripts
[ -x "$PY" ] || python3 -m venv "$ROOT/.venv"
while true; do
  git fetch -q origin main && git checkout -q --detach origin/main
  "$PY" -m pip install -q -r requirements-atlas.txt
  rm -rf "$WORK" && mkdir -p "$WORK/records"
  # Far past the front so GitHub's breadth jobs (30 pages past it) and other hosts rarely pick the same page.
  page=$("$PY" scripts/atlas_page.py breadth-pick --pages 1 --skip $((400 + RANDOM % 600)) \
         | "$PY" -c 'import sys, json; print((json.load(sys.stdin) or [""])[0])')
  if [ -n "$page" ] && "$PY" -u scripts/atlas_page.py breadth --page "$page" --work "$WORK/build" \
       --budget-minutes 300 --record "$WORK/records/record.json"; then
    "$PY" scripts/atlas_page.py breadth-index --records "$WORK/records" --work "$WORK/index"
  else
    sleep 300   # a failed page or a Hub outage: wait, then take another page
  fi
done
