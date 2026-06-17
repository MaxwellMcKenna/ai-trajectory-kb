"""The custom unified trajectory timeline.

`--init`  apply schema.
`--build` (re)seed the timeline from whatever sources are loaded.

This is the ~20% no open-source project maintains since Papers With Code
died (Jul 2025): one dated, sourced row per trajectory event, joining
model releases / papers / benchmark deltas into a single queryable spine.
"""
from __future__ import annotations
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from structure.db import connect, init_db  # noqa: E402


def build() -> None:
    with connect() as conn:
        conn.execute("DELETE FROM timeline")

        # 1) model_release events from CANONICAL model_releases (entity-
        #    resolved, Epoch-source-backed via provenance) — not raw rows
        conn.execute(
            """
            INSERT INTO timeline
              (event_date, event_type, title, org, ref_epoch_model,
               metric, value, unit, source, notes)
            SELECT r.release_date, 'model_release', r.name, r.org_id,
                   r.epoch_model_key, 'training_compute_flop',
                   r.training_compute_flop, 'FLOP',
                   'Epoch (conf=' || COALESCE(r.confidence,'Unknown') || ')',
                   'release_id=' || r.release_id ||
                   '; params=' || COALESCE(CAST(r.params AS TEXT),'?')
            FROM model_releases r
            WHERE r.release_date IS NOT NULL AND r.release_date != ''
            """
        )

        # 1b) primary_source events — the qualitative trajectory layer
        conn.execute(
            """
            INSERT INTO timeline (event_date, event_type, title, org,
                                  source, notes)
            SELECT COALESCE(published_date, substr(fetched_at,1,10)),
                   'primary_source', title, org_id, url, kind
            FROM sources
            WHERE kind IN ('blog','release_notes','system_card',
                           'model_card','api_changelog','report')
            """
        )

        # 2) benchmark_delta events from HELM (if loaded)
        conn.execute(
            """
            INSERT INTO timeline
              (event_date, event_type, title, org, metric, value, source)
            SELECT run_date, 'benchmark_delta',
                   scenario || ' / ' || model, NULL, metric, value, 'HELM'
            FROM helm_results
            WHERE run_date IS NOT NULL AND run_date != ''
            """
        )

        # 3) capability/metric events from AI Index (if loaded)
        conn.execute(
            """
            INSERT INTO timeline
              (event_date, event_type, title, metric, value, unit, source, notes)
            SELECT CAST(year AS TEXT) || '-12-31', 'capability_claim',
                   chapter || ': ' || metric, metric, value, unit,
                   'Stanford HAI AI Index', edition
            FROM ai_index_metrics
            WHERE year IS NOT NULL
            """
        )

        n = conn.execute("SELECT COUNT(*) FROM timeline").fetchone()[0]
        by_type = conn.execute(
            "SELECT event_type, COUNT(*) FROM timeline GROUP BY event_type ORDER BY 2 DESC"
        ).fetchall()
    print(f"[timeline] built {n} events: " +
          ", ".join(f"{t}={c}" for t, c in by_type))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--init", action="store_true", help="apply schema")
    ap.add_argument("--build", action="store_true", help="(re)seed the unified timeline")
    args = ap.parse_args()
    if args.init or not (args.init or args.build):
        init_db()
    if args.build:
        build()
