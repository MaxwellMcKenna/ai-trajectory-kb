"""Load Epoch AI 'Data on AI Models' (CC-BY) into kb.sqlite.

Uses the PUBLIC CSV endpoints (no auth, $0) — NOT the `epochai` pip client,
which requires a private Airtable personal-access token.
"""
from __future__ import annotations
import json
import math
import sys
from pathlib import Path

import pandas as pd
import requests
from tenacity import retry, stop_after_attempt, wait_exponential

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from structure.db import ROOT, connect, init_db, load_config, set_meta, snake  # noqa: E402

CSV_BASE = "https://epoch.ai/data"
DATASETS = {
    "notable": "notable_ai_models.csv",      # curated trajectory set (default)
    "frontier": "frontier_ai_models.csv",    # frontier subset
}

# Promoted columns in epoch_models (everything else is preserved in raw_json).
PROMOTED = [
    "model", "organization", "publication_date", "domain", "task", "parameters",
    "training_compute_flop", "training_dataset", "training_dataset_size_total",
    "confidence", "link", "reference", "citations", "authors", "abstract",
    "organization_categorization", "country_of_organization", "notability_criteria",
    "training_time_hours", "training_hardware", "hardware_quantity",
    "training_compute_cost_2023_usd", "training_power_draw_w", "base_model",
    "model_accessibility", "frontier_model", "open_model_weights",
]
NUMERIC = {
    "parameters", "training_compute_flop", "citations", "training_time_hours",
    "hardware_quantity", "training_compute_cost_2023_usd", "training_power_draw_w",
}


@retry(stop=stop_after_attempt(4), wait=wait_exponential(multiplier=1, max=20))
def _download(name: str, dest: Path) -> Path:
    url = f"{CSV_BASE}/{name}"
    r = requests.get(url, timeout=60)
    r.raise_for_status()
    dest.write_bytes(r.content)
    return dest


def _clean(v):
    if v is None:
        return None
    if isinstance(v, float) and math.isnan(v):
        return None
    return v


def load(dataset: str = "notable") -> int:
    cfg = load_config()
    if not cfg["sources"]["epoch"]["enabled"]:
        print("[epoch] disabled in config")
        return 0
    raw_dir = ROOT / cfg["paths"]["raw"]
    raw_dir.mkdir(parents=True, exist_ok=True)
    csv_name = DATASETS[dataset]
    path = _download(csv_name, raw_dir / f"epoch_{csv_name}")
    df = pd.read_csv(path)
    df = df.where(pd.notnull(df), None)

    # original header -> snake; build per-row promoted dict + raw_json
    snake_map = {col: snake(col) for col in df.columns}
    rows = []
    for _, r in df.iterrows():
        rec = {sc: None for sc in PROMOTED}
        full = {}
        for col in df.columns:
            val = _clean(r[col])
            full[col] = val
            sc = snake_map[col]
            if sc in rec:
                if sc in NUMERIC and val is not None:
                    try:
                        val = float(val)
                    except (TypeError, ValueError):
                        val = None
                rec[sc] = val
        rec["raw_json"] = json.dumps(full, ensure_ascii=False, default=str)
        rows.append(tuple(rec[c] for c in PROMOTED + ["raw_json"]))

    cols = PROMOTED + ["raw_json"]
    placeholders = ",".join("?" * len(cols))
    with connect() as conn:
        conn.execute("DELETE FROM epoch_models")
        conn.executemany(
            f"INSERT OR REPLACE INTO epoch_models ({','.join(cols)}) VALUES ({placeholders})",
            rows,
        )
    set_meta(f"epoch.{dataset}.rows", str(len(rows)))
    set_meta("epoch.source_csv", f"{CSV_BASE}/{csv_name}")
    print(f"[epoch] loaded {len(rows)} '{dataset}' models -> epoch_models")
    return len(rows)


if __name__ == "__main__":
    init_db()
    ds = sys.argv[1] if len(sys.argv) > 1 else "notable"
    load(ds)
