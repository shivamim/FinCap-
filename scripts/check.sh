#!/usr/bin/env sh
set -eu
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
python -m compileall -q app.py agents.py ensemble.py critical_agents.py engine.py v2.py market.py intelligence.py accounting.py execution.py security.py alerts.py operations.py delivery.py final_release.py recovery.py preflight.py manage.py
for f in static/*.js; do node --check "$f"; done
python -m unittest discover -s tests -v
