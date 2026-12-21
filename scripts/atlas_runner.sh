#!/usr/bin/env bash
# One unattended atlas run: set up (idempotent), check the Hugging Face token, build pages for a
# time budget, exit. A failed attempt starts again after a short wait while the budget lasts
# (scripts/atlas_supervise.sh). Made for an hourly scheduler on a fresh or reused machine
# (docs/PIPELINE.md).
#
#   scripts/atlas_runner.sh                    budget 50 min, 2 workers
#   EARTHCRAFT_ATLAS_BUDGET=25 EARTHCRAFT_WORKERS=1 scripts/atlas_runner.sh
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
cd "$ROOT"
WORK=${EARTHCRAFT_ATLAS_WORK:-$ROOT/runs/scratch/atlas}
PY=$ROOT/.venv/bin/python
JAR=$ROOT/vendor/minecraft-client-1.21.10.jar
LOCK=$WORK/run.lock
mkdir -p "$WORK" "$ROOT/vendor"

# The first call takes the lock and hands over to atlas_supervise.sh, which keeps the lock (fd 9) and
# runs this script again for each attempt, restarting it after a failure while time is left.
if [ -z "${EARTHCRAFT_ATLAS_ATTEMPT:-}" ]; then
  exec 9>"$LOCK"
  # flock(1) where it exists; elsewhere (macOS) the same BSD lock taken on fd 9 by Python.
  if command -v flock >/dev/null; then locked() { flock -n 9; }
  else locked() { python3 -c 'import fcntl; fcntl.flock(9, fcntl.LOCK_EX | fcntl.LOCK_NB)' 2>/dev/null; }; fi
  if ! locked; then echo '{"event":"atlas_run_skipped","reason":"another run holds the lock"}'; exit 0; fi
  exec "$ROOT/scripts/atlas_supervise.sh" "$ROOT/scripts/atlas_runner.sh"
fi
echo "{\"event\":\"atlas_attempt_start\",\"attempt\":$EARTHCRAFT_ATLAS_ATTEMPT,\"budget_minutes\":${EARTHCRAFT_ATLAS_BUDGET:-50}}"

if [ ! -x "$PY" ]; then
  if command -v uv >/dev/null; then uv venv -q -p python3.11 "$ROOT/.venv"
  else "$(command -v python3.11 || command -v python3)" -m venv "$ROOT/.venv"; fi
fi
if command -v uv >/dev/null; then uv pip install -q -p "$PY" -r requirements-atlas.txt
else "$PY" -m pip install -q -r requirements-atlas.txt; fi

# A cloud session's network proxy supplies the real token for huggingface.co; elsewhere set HF_TOKEN.
export HF_TOKEN=${HF_TOKEN:-proxy-injected}
"$PY" - <<'PY'
from huggingface_hub import HfApi
api = HfApi()
user = api.whoami()['name']
api.auth_check('EricSpencer00/earthcraft', repo_type='dataset')
print(f'{{"event":"atlas_token_ok","user":"{user}"}}')
PY

JAR="$JAR" WORK="$WORK" PYTHONPATH="$ROOT/scripts" "$PY" - <<'PY'
import hashlib, os
from pathlib import Path
import contribute, contributions, clean_templates
from hf_store import DEFAULT_REPO, DatasetReader
jar, work = Path(os.environ['JAR']), Path(os.environ['WORK'])
if not jar.is_file():
    contribute.download_client_jar(jar)
if hashlib.sha1(jar.read_bytes()).hexdigest() != contributions.CLIENT_SHA1:
    raise SystemExit(f'{jar} is not the official {contributions.CLIENT_VERSION} client.jar')
if not (work / 'templates').is_dir():
    clean_templates.fetch(work / 'templates', DatasetReader(DEFAULT_REPO))
PY

export EARTHCRAFT_CLIENT_JAR=$JAR EARTHCRAFT_WORLD_TEMPLATES=$WORK/templates EARTHCRAFT_HF_PYTHON=$PY
export PYTHONPATH=$ROOT/scripts
exec "$PY" -u scripts/atlas_page.py run --work "$WORK" --hf-python "$PY" \
  --budget-minutes "${EARTHCRAFT_ATLAS_BUDGET:-50}" ${EARTHCRAFT_WORKERS:+--workers "$EARTHCRAFT_WORKERS"}
