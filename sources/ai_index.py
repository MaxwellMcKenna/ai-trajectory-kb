"""Stanford HAI AI Index public data (CC-BY) -> ai_index_metrics.

Honest design note: AI Index publishes its raw "Public Data" as a per-edition
Google Drive folder of spreadsheets, NOT a stable API. Auto-scraping Drive is
brittle and low-ROI for a few trend tables, so this is a robust DROP-IN loader:
download the edition's public-data spreadsheets (or export them to CSV) into
data/raw/ai_index/ and run this. Any CSV with year + value-ish columns is
ingested in long format; the filename becomes the chapter, the value column
the metric.
"""
from __future__ import annotations
import json
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from structure.db import ROOT, connect, init_db, load_config, set_meta  # noqa: E402


def _ingest_csv(path: Path, edition: str) -> int:
    df = pd.read_csv(path)
    df = df.where(pd.notnull(df), None)
    year_col = next((c for c in df.columns if c.strip().lower() in
                      ("year", "date", "yr")), None)
    if year_col is None:
        print(f"[ai_index] skip {path.name}: no year/date column")
        return 0
    chapter = path.stem
    val_cols = [c for c in df.columns if c != year_col]
    rows = []
    for _, r in df.iterrows():
        try:
            yr = int(str(r[year_col])[:4])
        except (TypeError, ValueError):
            continue
        for vc in val_cols:
            v = r[vc]
            try:
                v = float(v) if v is not None else None
            except (TypeError, ValueError):
                v = None
            if v is None:
                continue
            rows.append((edition, chapter, vc, yr, v, None,
                         "Stanford HAI AI Index",
                         json.dumps({k: r[k] for k in df.columns}, default=str)))
    with connect() as conn:
        conn.executemany(
            "INSERT INTO ai_index_metrics(edition,chapter,metric,year,value,unit,"
            "source,raw_json) VALUES (?,?,?,?,?,?,?,?)", rows)
    print(f"[ai_index] {path.name}: +{len(rows)} metric points")
    return len(rows)


def load(edition: str = "2026") -> int:
    cfg = load_config()
    if not cfg["sources"]["ai_index"]["enabled"]:
        print("[ai_index] disabled")
        return 0
    src = ROOT / cfg["paths"]["raw"] / "ai_index"
    src.mkdir(parents=True, exist_ok=True)
    csvs = sorted(src.glob("*.csv"))
    if not csvs:
        print(f"[ai_index] no CSVs in {src} — drop the {edition} public-data "
              f"spreadsheets (CSV) there. See hai.stanford.edu/ai-index. Skipping.")
        return 0
    total = 0
    with connect() as conn:
        conn.execute("DELETE FROM ai_index_metrics WHERE edition=?", (edition,))
    for p in csvs:
        total += _ingest_csv(p, edition)
    set_meta("ai_index.points", str(total))
    return total


if __name__ == "__main__":
    init_db()
    load(sys.argv[1] if len(sys.argv) > 1 else "2026")
