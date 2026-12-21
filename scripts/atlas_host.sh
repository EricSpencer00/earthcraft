#!/usr/bin/env bash
# A machine that builds the atlas forever, updating itself from main between pages.
#   atlas_host.sh front   the runner: the next unfinished pages, recorded in the runner's ledger.
#                         One machine at a time (configs/atlas-host.plist on the Mac).
#   atlas_host.sh         pages past the front, one at a time, recorded in the breadth ledger the map
#                         reads; any number of spare hosts. Setup: docs/HOSTS.md.
# Token: HF_TOKEN, else /etc/earthcraft/hf_token, else ~/.config/earthcraft/hf_token.
set -uo pipefail
MODE=${1:-past}
ROOT=$(cd "$(dirname "$0")/.." && pwd)
cd "$ROOT"
WORK=${EARTHCRAFT_ATLAS_WORK:-$ROOT/runs/scratch/host}
PY=$ROOT/.venv/bin/python
HF_TOKEN=${HF_TOKEN:-$(cat /etc/earthcraft/hf_token 2>/dev/null || cat "$HOME/.config/earthcraft/hf_token" 2>/dev/null)}
export HF_TOKEN PYTHONPATH=$ROOT/scripts
[ -x "$PY" ] || "$(command -v python3.11 || command -v python3)" -m venv "$ROOT/.venv"
while true; do
  git fetch -q origin main && git checkout -q --detach origin/main
  if [ "$MODE" = front ]; then
    EARTHCRAFT_ATLAS_BUDGET=55 scripts/atlas_runner.sh || sleep 120   # retries inside; a bad hour waits, then goes on
    continue
  fi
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
