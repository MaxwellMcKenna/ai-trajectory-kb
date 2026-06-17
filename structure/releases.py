"""Populate the canonical entity layer from Epoch (kills schema-theater #1).

epoch_models (wide raw) -> orgs + model_releases + provenance, with a real
`sources` row for the Epoch dataset so every Epoch-derived fact is
source-backed at Epoch's own stated confidence. NOT a narrative timeline —
resolved entities first (Codex revision).
"""
from __future__ import annotations
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from structure.db import connect, init_db  # noqa: E402

EPOCH_SOURCE_ID = "epoch-data-on-ai-models"


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (s or "").lower()).strip("-") or "unknown"


def family_of(model: str) -> str:
    """Heuristic family: drop trailing version/size tokens. Best-effort,
    confidence-flagged; refined later by primary-source resolution."""
    m = re.split(r"[\s\-_]+", model or "")
    keep = []
    for tok in m:
        if re.fullmatch(r"v?\d[\d.]*[a-z]?|\d+[bm]|small|medium|large|mini|"
                        r"pro|flash|preview|base|chat|instruct|turbo", tok, re.I):
            break
        keep.append(tok)
    return slug(" ".join(keep) or model)


def build() -> None:
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with connect() as c:
        for t in ("provenance", "model_releases", "model_families", "orgs"):
            c.execute(f"DELETE FROM {t}")
        c.execute(
            "INSERT OR REPLACE INTO sources(source_id,kind,org_id,title,url,"
            "published_date,fetched_at,content_path,sha256,meta_json) VALUES "
            "(?,?,?,?,?,?,?,?,?,?)",
            (EPOCH_SOURCE_ID, "dataset", "epoch", "Epoch AI — Data on AI Models",
             "https://epoch.ai/data/ai-models", None, now, None, None,
             '{"license":"CC-BY","ingest":"public CSV"}'))

        rows = c.execute(
            "SELECT model,organization,publication_date,parameters,"
            "training_compute_flop,model_accessibility,confidence,"
            "country_of_organization,organization_categorization FROM epoch_models"
        ).fetchall()

        orgs, fams, rels, provs = {}, {}, [], []
        for (model, org, date, params, flop, acc, conf, country, cat) in rows:
            if not model:
                continue
            oid = slug(org)
            orgs.setdefault(oid, (oid, org, "[]", country,
                                  (cat or "").split(",")[0].strip().lower() or None))
            fid = f"{oid}/{family_of(model)}"
            fams.setdefault(fid, (fid, family_of(model).replace("-", " "), oid))
            rid = f"{oid}/{slug(model)}"
            ekey = f"{model}||{org}||{date}"
            rels.append((rid, fid, oid, model, None, date, acc, params, flop,
                         ekey, None, conf, None))
            provs.append(("model_release", rid, EPOCH_SOURCE_ID, "*",
                          conf or "Unknown"))

        c.executemany("INSERT OR REPLACE INTO orgs VALUES (?,?,?,?,?)",
                       list(orgs.values()))
        c.executemany("INSERT OR REPLACE INTO model_families VALUES (?,?,?)",
                       list(fams.values()))
        c.executemany(
            "INSERT OR REPLACE INTO model_releases VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            rels)
        c.executemany("INSERT INTO provenance VALUES (?,?,?,?,?)", provs)

        n_o = c.execute("SELECT COUNT(*) FROM orgs").fetchone()[0]
        n_f = c.execute("SELECT COUNT(*) FROM model_families").fetchone()[0]
        n_r = c.execute("SELECT COUNT(*) FROM model_releases").fetchone()[0]
        n_p = c.execute("SELECT COUNT(*) FROM provenance").fetchone()[0]
    print(f"[releases] orgs={n_o} families={n_f} releases={n_r} provenance={n_p} "
          f"(all Epoch-backed via {EPOCH_SOURCE_ID})")


if __name__ == "__main__":
    init_db()
    build()
