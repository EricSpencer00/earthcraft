#!/usr/bin/env bash
# Runs one atlas attempt and starts it again after a failure while the run's time budget lasts, so a
# passing problem (a network error, a Hugging Face 429 or 5xx, a GitHub outage, a crash mid-page)
# costs a short wait instead of the rest of the hour. atlas_runner.sh calls this; it is not meant to
# be run by hand.
#
#   EARTHCRAFT_ATLAS_BUDGET       minutes for the whole run, all attempts together (default 50)
#   EARTHCRAFT_ATLAS_TRIES        attempts at most (default 4)
#   EARTHCRAFT_ATLAS_RETRY_WAIT   seconds before the first restart; doubles each time (default 60)
#   EARTHCRAFT_ATLAS_MIN_MINUTES  no restart with fewer minutes left than this (default 8)
#
# Each attempt gets EARTHCRAFT_ATLAS_ATTEMPT (1, 2, ...) and EARTHCRAFT_ATLAS_BUDGET set to the
# minutes still left. The exit code is the last attempt's.
set -uo pipefail
BUDGET=${EARTHCRAFT_ATLAS_BUDGET:-50}
TRIES=${EARTHCRAFT_ATLAS_TRIES:-4}
WAIT=${EARTHCRAFT_ATLAS_RETRY_WAIT:-60}
MIN_LEFT=${EARTHCRAFT_ATLAS_MIN_MINUTES:-8}
start=$(date +%s)
minutes_left() { awk -v b="$BUDGET" -v e="$(( $(date +%s) - start ))" -v w="${1:-0}" 'BEGIN{printf "%.1f", b-(e+w)/60}'; }

attempt=1
while :; do
  left=$(minutes_left)
  EARTHCRAFT_ATLAS_ATTEMPT=$attempt EARTHCRAFT_ATLAS_BUDGET=$left "$@"
  code=$?
  [ "$code" -eq 0 ] && exit 0
  wait=$(( WAIT * (1 << (attempt - 1)) ))
  after=$(minutes_left "$wait")
  if [ "$attempt" -ge "$TRIES" ] || awk -v a="$after" -v m="$MIN_LEFT" 'BEGIN{exit !(a < m)}'; then
    echo "{\"event\":\"atlas_run_gave_up\",\"attempts\":$attempt,\"exit\":$code,\"minutes_left\":$(minutes_left)}"
    exit "$code"
  fi
  echo "{\"event\":\"atlas_run_retry\",\"attempt\":$attempt,\"exit\":$code,\"wait_seconds\":$wait,\"minutes_left\":$after}"
  sleep "$wait"
  attempt=$(( attempt + 1 ))
done
