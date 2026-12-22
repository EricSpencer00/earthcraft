#!/usr/bin/env bash
# Builds the atlas until stopped, or for a number of minutes. Everything that keeps it going is here, so
# whoever starts it (launchd, systemd, a scheduled agent) only has to start it and read the last line.
#
#   atlas_host.sh front [MINUTES]   the runner: the next unfinished pages, on the runner's ledger. One machine.
#   atlas_host.sh past [MINUTES]    pages past the front, off that ledger. Any number of machines, each with
#                                   its own EARTHCRAFT_SHARE (docs/HOSTS.md).
#   atlas_host.sh auto [MINUTES]    past, or front once the runner has been silent for three hours.
#
# With MINUTES it stops on time and leaves the checkout alone. Without, it follows main between passes, and goes
# back to the last commit that worked when a new one fails. A pass that hangs is killed. Ends with one JSON line,
# {"event":"atlas_host_done",...}; exit 1 only if every pass failed.
# Token: HF_TOKEN, else /etc/earthcraft/hf_token, else ~/.config/earthcraft/hf_token.
set -uo pipefail
MODE=${1:-past} MINUTES=${2:-}
ROOT=$(cd "$(dirname "$0")/.." && pwd)
cd "$ROOT" || exit 1
WORK=${EARTHCRAFT_ATLAS_WORK:-$ROOT/runs/scratch/host}
STATE=$ROOT/runs/scratch/host-state
SHARE=${EARTHCRAFT_SHARE:-3/4}
PY=${EARTHCRAFT_PYTHON:-$ROOT/.venv/bin/python}
MINUTE=${EARTHCRAFT_HOST_MINUTE:-60}   # seconds; tests shorten it
HF_TOKEN=${HF_TOKEN:-$(cat /etc/earthcraft/hf_token 2>/dev/null || cat "$HOME/.config/earthcraft/hf_token" 2>/dev/null)}
export HF_TOKEN=${HF_TOKEN:-proxy-injected} PYTHONPATH=$ROOT/scripts
mkdir -p "$STATE"
started=$(date +%s) child='' ok=0 failed=0 streak=0
trap 'stop_child; exit 143' TERM INT

stop_child() {  # the pass and everything it started
  [ -n "$child" ] || return 0
  kill -TERM -- "-$child" 2>/dev/null
  for _ in $(seq 1 60); do kill -0 -- "-$child" 2>/dev/null || return 0; sleep 1; done
  kill -KILL -- "-$child" 2>/dev/null
}

limited() {  # SECONDS COMMAND...: run it in its own process group and kill the group if it overruns
  local until=$(( $(date +%s) + $1 )) code; shift
  set -m; "$@" & child=$!; set +m
  while kill -0 "$child" 2>/dev/null; do
    if [ "$(date +%s)" -ge "$until" ]; then
      echo "{\"event\":\"atlas_host_overrun\",\"mode\":\"$MODE\"}"; stop_child; child=''; return 124
    fi
    sleep 2
  done
  wait "$child"; code=$?; child=''
  return "$code"
}

left() {  # minutes left; plenty without a limit
  if [ -n "$MINUTES" ]; then echo $(( MINUTES - ($(date +%s) - started) / MINUTE )); else echo 100000; fi
}

follow_main() {  # newest main, unless it is the commit that just failed here
  local before target bad
  before=$(git hash-object scripts/atlas_host.sh)
  git fetch -q origin main || return 0
  target=$(git rev-parse origin/main) bad=$(cat "$STATE/bad" 2>/dev/null)
  [ "$target" = "$bad" ] && [ -s "$STATE/good" ] && target=$(cat "$STATE/good")
  git checkout -q --detach "$target" || return 0
  "$PY" -m pip install -q -r requirements-atlas.txt
  [ "$(git hash-object scripts/atlas_host.sh)" = "$before" ] || exec "$ROOT/scripts/atlas_host.sh" "$MODE"
}

judge() {  # CODE: remember which commits work here
  local head; head=$(git rev-parse HEAD)
  if [ "$1" -eq 0 ]; then echo "$head" > "$STATE/good"; rm -f "$STATE/bad"   # next pass gives main another try
  elif [ -s "$STATE/good" ] && [ "$(cat "$STATE/good")" != "$head" ]; then echo "$head" > "$STATE/bad"; fi
}

front_pass() {
  local budget=55; [ "$(left)" -lt 55 ] && budget=$(left)
  EARTHCRAFT_ATLAS_BUDGET=$budget limited $(( (budget + 45) * MINUTE )) scripts/atlas_runner.sh
}

past_pass() {
  local budget=300 page code; [ "$(left)" -lt 300 ] && budget=$(left)
  rm -rf "$WORK"; mkdir -p "$WORK/records"
  page=$("$PY" scripts/atlas_page.py breadth-pick --pages 1 --share "$SHARE" \
         | "$PY" -c 'import sys, json; print((json.load(sys.stdin) or [""])[0])') || return 1
  [ -n "$page" ] || return 1
  limited $(( (budget + 15) * MINUTE )) "$PY" -u scripts/atlas_page.py breadth --page "$page" --work "$WORK/build" \
    --budget-minutes "$budget" --record "$WORK/records/record.json"; code=$?
  [ -s "$WORK/records/record.json" ] \
    && limited $(( 15 * MINUTE )) "$PY" scripts/atlas_page.py breadth-index --records "$WORK/records" --work "$WORK/index"
  return "$code"
}

[ -x "$PY" ] || "$(command -v python3.11 || command -v python3)" -m venv "$ROOT/.venv"
if [ -n "$MINUTES" ]; then "$PY" -m pip install -q -r requirements-atlas.txt; fi
while [ "$(left)" -ge 10 ]; do
  [ -n "$MINUTES" ] || follow_main
  pass=$MODE began=$(date +%s)
  [ "$MODE" = auto ] && pass=$("$PY" scripts/atlas_page.py lane)
  echo "{\"event\":\"atlas_host_pass\",\"lane\":\"$pass\",\"commit\":\"$(git rev-parse --short HEAD)\"}"
  if [ "$pass" = front ]; then front_pass; else past_pass; fi
  code=$?
  if [ "$code" -eq 0 ]; then ok=$((ok + 1)) streak=0; else failed=$((failed + 1)) streak=$((streak + 1)); fi
  [ -n "$MINUTES" ] || judge "$code"
  wait=$(( MINUTE * (streak < 10 ? streak : 10) ))   # back off while passes fail, up to ten minutes
  # A pass that ends at once (a lock held elsewhere, a crash at start) must not spin.
  [ $(( $(date +%s) - began )) -lt "$MINUTE" ] && [ "$wait" -lt "$MINUTE" ] && wait=$MINUTE
  sleep "$wait" & wait $!
done
echo "{\"event\":\"atlas_host_done\",\"passes\":$ok,\"failed_passes\":$failed,\"minutes\":$(( ($(date +%s) - started) / MINUTE ))}"
[ "$ok" -gt 0 ] || [ "$failed" -eq 0 ]
