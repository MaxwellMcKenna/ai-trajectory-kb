"""FTS5 index over primary-source snapshots + Epoch abstracts.

No dense vectors (Codex: defer until FTS evals show recall gaps). This is the
real `kb search` backend that replaces the LIKE stub (kills schema-theater #2).
"""
from __future__ import annotations
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from structure.db import ROOT, connect, init_db  # noqa: E402


def build_fts() -> None:
    with connect() as c:
        c.execute("DROP TABLE IF EXISTS fts_docs")
        c.execute(
            "CREATE VIRTUAL TABLE fts_docs USING fts5("
            "doc_id UNINDEXED, kind UNINDEXED, title, body, "
            "url UNINDEXED, date UNINDEXED, tokenize='porter unicode61')")

        # 1) primary-source snapshots (the qualitative trajectory layer)
        src = c.execute(
            "SELECT source_id,kind,title,url,published_date,content_path "
            "FROM sources WHERE content_path IS NOT NULL").fetchall()
        n_src = 0
        for sid, kind, title, url, date, cpath in src:
            p = ROOT / cpath
            if not p.exists():
                continue
            body = p.read_text(encoding="utf-8", errors="ignore")
            if not body.strip():
                continue
            c.execute("INSERT INTO fts_docs VALUES (?,?,?,?,?,?)",
                      (f"source:{sid}", kind, title or url, body, url, date))
            n_src += 1

        # 2) Epoch abstracts (secondary quantitative spine, source-backed)
        rows = c.execute(
            "SELECT model,organization,publication_date,abstract,link "
            "FROM epoch_models WHERE abstract IS NOT NULL AND abstract != ''"
        ).fetchall()
        for model, org, date, abs, link in rows:
            c.execute("INSERT INTO fts_docs VALUES (?,?,?,?,?,?)",
                      (f"epoch:{model}", "epoch_abstract",
                       f"{model} — {org}", abs, link, date))

        n_epoch = c.execute("SELECT COUNT(*) FROM fts_docs "
                            "WHERE kind='epoch_abstract'").fetchone()[0]

        # 3) OpenAlex AI-slice papers (title + abstract), citation-weighted
        papers = c.execute(
            "SELECT openalex_id,title,abstract,publication_date,arxiv_id,"
            "cited_by_count FROM papers WHERE abstract IS NOT NULL "
            "AND abstract != ''").fetchall()
        for oid, title, abs, date, arxiv, cites in papers:
            url = (f"https://arxiv.org/abs/{arxiv}" if arxiv
                   else f"https://openalex.org/{oid}")
            c.execute("INSERT INTO fts_docs VALUES (?,?,?,?,?,?)",
                      (f"paper:{oid}", "paper", title or oid,
                       abs, url, date))

        total = c.execute("SELECT COUNT(*) FROM fts_docs").fetchone()[0]
    print(f"[fts] indexed {total} docs ({n_src} primary snapshots + "
          f"{n_epoch} Epoch abstracts + {total - n_src - n_epoch} papers)")


if __name__ == "__main__":
    init_db()
    build_fts()
