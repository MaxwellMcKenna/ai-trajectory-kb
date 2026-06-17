#!/usr/bin/env bash
# Daily incremental refresh — watermark-driven, idempotent, $0.
# Catches anything new on arXiv since the last successful run (typically
# yesterday's submissions across all configured AI/robotics/compute/energy
# categories), re-indexes FTS, and consolidates the DB.
#
# Safe to run manually anytime: ./refresh.sh
# Run from cron / launchd for true daily freshness.

set -euo pipefail
ROOT="/Volumes/CrucialX9/Win/ai-trajectory-kb"
cd "$ROOT"
LOG="$ROOT/data/raw/refresh.log"
TS() { date -u +"%Y-%m-%dT%H:%M:%SZ"; }

mkdir -p "$ROOT/data/raw"
echo "[$(TS)] === refresh start ===" >> "$LOG"

# Abort gracefully if the external drive isn't mounted (sleeping Mac, drive
# unplugged, etc.). The cron/launchd entry will just re-fire next interval.
if [[ ! -d "$ROOT/.venv" ]]; then
  echo "[$(TS)] external drive not mounted, skipping" >> "$LOG"; exit 0
fi

PY="$ROOT/.venv/bin/python"
KB="$ROOT/.venv/bin/kb"

# Pick up secrets (e.g. S2_API_KEY) from the shared external-drive .env so
# the LaunchAgent and any S2-touching steps work without per-shell exports.
if [[ -f "/Volumes/CrucialX9/Win/.env" ]]; then
  set -a; . "/Volumes/CrucialX9/Win/.env"; set +a
fi

# 1) Incremental harvest from the stored watermark (NOT --full).
"$PY" -u -m sources.arxiv >> "$LOG" 2>&1

# 2) Re-index FTS so today's new papers are searchable.
"$KB" build >> "$LOG" 2>&1

# 3) WAL consolidate for clean on-disk state.
"$PY" -c "import sqlite3;c=sqlite3.connect('$ROOT/data/kb.sqlite');c.execute('PRAGMA wal_checkpoint(TRUNCATE)');c.close()"

echo "[$(TS)] === refresh done ===" >> "$LOG"
