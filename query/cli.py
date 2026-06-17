"""`kb` — the local tool Claude Code calls. No paid API; $0.

  kb stats                 row counts + refresh bookkeeping
  kb schema [table]        tables/columns + valid enum values (so queries are correct)
  kb sql "<SELECT ...>"    read-only structured query over the trajectory DB
  kb search "<text>"       hybrid passage retrieval (FTS+vectors; stub until indexed)

Claude Code uses `kb sql` for structured trajectory questions and `kb search`
for cited passages, then synthesizes. The DB is the center of gravity.
"""
from __future__ import annotations
import argparse
import json
import re
import sqlite3
import sys
import textwrap
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from structure.db import connect  # noqa: E402

# Categorical columns worth surfacing so Claude builds correct filters.
ENUM_COLS = {
    "epoch_models": ["frontier_model", "model_accessibility", "open_model_weights",
                     "confidence", "domain", "organization_categorization"],
}
READ_ONLY_PREFIXES = ("select", "with", "pragma", "explain")


def cmd_stats(_):
    with connect() as c:
        tables = [r[0] for r in c.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
        print("table                rows")
        print("-" * 32)
        for t in tables:
            n = c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
            print(f"{t:<20} {n:>8}")
        meta = c.execute("SELECT key,value,updated_at FROM meta ORDER BY key").fetchall()
    if meta:
        print("\nrefresh bookkeeping:")
        for k, v, ts in meta:
            print(f"  {k} = {v}   ({ts})")


def cmd_schema(args):
    with connect() as c:
        tables = [r[0] for r in c.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
        targets = [args.table] if args.table else tables
        for t in targets:
            if t not in tables:
                print(f"(no such table: {t})"); continue
            cols = c.execute(f"PRAGMA table_info({t})").fetchall()
            print(f"\n## {t}")
            for cid, name, ctype, *_ in cols:
                print(f"   {name:<30} {ctype}")
            for ecol in ENUM_COLS.get(t, []):
                vals = [r[0] for r in c.execute(
                    f"SELECT DISTINCT {ecol} FROM {t} "
                    f"WHERE {ecol} IS NOT NULL ORDER BY 1").fetchall()]
                if vals and len(vals) <= 25:
                    print(f"   · {ecol} ∈ {vals}")


def cmd_sql(args):
    q = args.query.strip().rstrip(";")
    if q.split(None, 1)[0].lower() not in READ_ONLY_PREFIXES:
        sys.exit("refused: kb sql is read-only (SELECT/WITH/PRAGMA/EXPLAIN only)")
    with connect() as c:
        cur = c.execute(q)
        cols = [d[0] for d in cur.description] if cur.description else []
        rows = cur.fetchall()
    if args.json:
        print(json.dumps([dict(zip(cols, r)) for r in rows], default=str, indent=2))
        return
    print(" | ".join(cols))
    print("-" * min(120, sum(len(c) + 3 for c in cols)))
    for r in rows[: args.limit]:
        print(" | ".join("" if v is None else str(v) for v in r))
    print(f"\n[{len(rows)} rows]" + (
        f" (showing {args.limit})" if len(rows) > args.limit else ""))


def _fts_query(text: str) -> str | None:
    """OR the terms for recall; bm25() then ranks docs matching more/rarer
    terms highest. (Implicit-AND of all tokens kills recall on real queries.)"""
    toks = re.findall(r"[A-Za-z0-9]+", text.lower())
    return " OR ".join(toks) if toks else None


def cmd_search(args):
    """Real FTS5 retrieval over primary-source snapshots + Epoch abstracts,
    bm25-ranked, with cited snippets. (No LIKE stub; no dense vectors yet.)"""
    with connect() as c:
        if not c.execute("SELECT name FROM sqlite_master "
                         "WHERE name='fts_docs'").fetchone():
            sys.exit("no FTS index yet — run `kb build` first")
        m = _fts_query(args.query)
        if not m:
            sys.exit("empty query after sanitization")
        try:
            # Lexical bm25 (lower=better) minus a trustworthiness boost:
            # curated-seed papers and high-citation work rank ahead of
            # incidental keyword matches. This is what makes the fixed
            # spine the backbone search actually leans on.
            # TWO-STAGE retrieval (must, at 600k+ docs):
            # Stage 1: FTS5's optimized top-k bm25 inside a tight subquery
            # (LIMIT 200 — FTS5 is fast at top-k; OR-joined common terms
            # match hundreds of thousands of docs, so the cap is required).
            # Stage 2: JOIN to papers ON 200 rows + rerank with seed/citation
            # boost. snippet() must live inside the subquery so the MATCH
            # context is in scope.
            rows = c.execute(
                "SELECT cand.doc_id, cand.kind, cand.title, cand.url, "
                "cand.date, cand.snip "
                "FROM ("
                "  SELECT doc_id, kind, title, url, date, "
                "         snippet(fts_docs, 3, '«', '»', ' … ', 18) AS snip, "
                "         bm25(fts_docs) AS bm "
                "  FROM fts_docs WHERE fts_docs MATCH ? "
                "  ORDER BY bm25(fts_docs) LIMIT 200"
                ") cand "
                "LEFT JOIN papers p ON ('paper:'||p.openalex_id)=cand.doc_id "
                "ORDER BY cand.bm "
                "  - (CASE WHEN p.is_seed=1 THEN 6.0 ELSE 0 END) "
                "  - MIN(COALESCE(p.cited_by_count,0), 60000)/12000.0 "
                "LIMIT ?", (m, args.k)).fetchall()
        except sqlite3.OperationalError as e:
            sys.exit(f"FTS query error: {e}")
    out = [dict(id=r[0], kind=r[1], title=r[2], url=r[3], date=r[4],
                snippet=r[5]) for r in rows]
    print(json.dumps(out, default=str, indent=2, ensure_ascii=False))
    if not out:
        print("(no FTS hits)", file=sys.stderr)


def cmd_build(_):
    """Post-ingest canonical pipeline: entities -> FTS -> timeline."""
    from structure import releases, timeline  # noqa: PLC0415
    from ingest import index  # noqa: PLC0415
    from structure.db import init_db  # noqa: PLC0415
    init_db()
    releases.build()
    index.build_fts()
    timeline.build()


def main(argv=None):
    p = argparse.ArgumentParser(prog="kb", description=textwrap.dedent(__doc__))
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("stats").set_defaults(fn=cmd_stats)
    sub.add_parser("build", help="rebuild canonical entities + FTS + timeline"
                   ).set_defaults(fn=cmd_build)

    sp = sub.add_parser("schema"); sp.add_argument("table", nargs="?")
    sp.set_defaults(fn=cmd_schema)

    sp = sub.add_parser("sql"); sp.add_argument("query")
    sp.add_argument("--json", action="store_true")
    sp.add_argument("--limit", type=int, default=50)
    sp.set_defaults(fn=cmd_sql)

    sp = sub.add_parser("search"); sp.add_argument("query")
    sp.add_argument("--k", type=int, default=8)
    sp.set_defaults(fn=cmd_search)

    args = p.parse_args(argv)
    args.fn(args)


if __name__ == "__main__":
    main()
