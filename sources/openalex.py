"""OpenAlex AI-slice metadata puller (CC0, $0, no key — polite pool).

Honest scoping: the AI concept alone is ~6M works since 2017. Pulling "all"
is the noise the whole project thesis warns against, won't fit 140GB, and is
a multi-day batch. We pull the HIGH-SIGNAL slice: AI/ML concepts, 2017+,
type:article, sorted by citations desc, capped by --max (raisable). The
trajectory-defining literature is the highly-cited head, not the long tail.

Stores metadata + reconstructed abstract into `papers`, reference edges into
`citations`. Idempotent. No full text (selective S2ORC backfill is separate).
"""
from __future__ import annotations
import re
import sys
import time
from pathlib import Path

import requests
from tenacity import retry, stop_after_attempt, wait_exponential

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from structure.db import connect, init_db, load_config, set_meta  # noqa: E402

API = "https://api.openalex.org/works"
ARXIV_DOI = re.compile(r"10\.48550/arxiv\.([0-9]{4}\.[0-9]{4,5})", re.I)
ARXIV_URL = re.compile(r"arxiv\.org/abs/([0-9]{4}\.[0-9]{4,5})", re.I)


def _abstract(inv: dict | None) -> str | None:
    if not inv:
        return None
    pos = [(i, w) for w, idxs in inv.items() for i in idxs]
    pos.sort()
    return " ".join(w for _, w in pos) or None


def _arxiv_id(work: dict) -> str | None:
    m = ARXIV_DOI.search(work.get("doi") or "")
    if m:
        return m.group(1)
    # arXiv is usually a non-primary location; scan ALL locations + ids.
    locs = list(work.get("locations") or [])
    pl = work.get("primary_location")
    if pl:
        locs.append(pl)
    for loc in locs:
        src = ((loc or {}).get("source") or {}) or {}
        blob = " ".join(filter(None, [
            loc.get("landing_page_url"), loc.get("pdf_url"),
            src.get("display_name"), src.get("id")]))
        m = ARXIV_URL.search(blob) or ARXIV_DOI.search(blob)
        if m:
            return m.group(1)
    return None


def _resolve_concepts(names: list[str], mailto: str) -> list[str]:
    ids = []
    for n in names:
        r = requests.get("https://api.openalex.org/concepts",
                         params={"search": n, "mailto": mailto},
                         timeout=30).json()
        if r.get("results"):
            ids.append(r["results"][0]["id"].split("/")[-1])
    return ids


@retry(stop=stop_after_attempt(5), wait=wait_exponential(multiplier=1, max=30))
def _page(params: dict) -> dict:
    r = requests.get(API, params=params, timeout=60)
    if r.status_code == 429:
        time.sleep(10)
        r.raise_for_status()
    r.raise_for_status()
    if int(r.headers.get("x-ratelimit-remaining", "1000")) < 20:
        time.sleep(2)
    return r.json()


def pull(max_works: int = 30000) -> int:
    cfg = load_config()
    if not cfg["sources"]["openalex"]["enabled"]:
        print("[openalex] disabled"); return 0
    mailto = cfg["sources"]["openalex"]["mailto"]
    date_from = cfg["scope"]["date_from"]
    cids = _resolve_concepts(cfg["openalex_concepts"], mailto)
    arxiv_src = cfg["openalex_arxiv_source"]
    print(f"[openalex] arXiv({arxiv_src}) ∩ concepts{cids}; top {max_works} "
          f"by citations since {date_from}")
    base = {
        "filter": f"locations.source.id:{arxiv_src},"
                  f"concepts.id:{'|'.join(cids)},"
                  f"from_publication_date:{date_from},type:article",
        "sort": "cited_by_count:desc",
        "per-page": 200, "mailto": mailto,
        "select": "id,doi,title,publication_date,cited_by_count,ids,"
                  "primary_location,locations,referenced_works,"
                  "abstract_inverted_index",
    }
    cursor, got, edges = "*", 0, 0
    while cursor and got < max_works:
        data = _page({**base, "cursor": cursor})
        results = data.get("results", [])
        if not results:
            break
        prows, crows = [], []
        for w in results:
            oid = w["id"].split("/")[-1]
            loc = w.get("primary_location") or {}
            venue = ((loc.get("source") or {}) or {}).get("display_name")
            prows.append((
                oid, w.get("doi"), _arxiv_id(w), w.get("title"),
                _abstract(w.get("abstract_inverted_index")),
                w.get("publication_date"), None, venue,
                w.get("cited_by_count"), None, "abstract", None))
            for ref in (w.get("referenced_works") or []):
                crows.append((oid, ref.split("/")[-1]))
        with connect() as c:
            c.executemany(
                "INSERT OR REPLACE INTO papers (openalex_id,doi,arxiv_id,title,"
                "abstract,publication_date,authors,venue,cited_by_count,"
                "concepts,fulltext_status,fulltext_path) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", prows)
            c.executemany("INSERT OR IGNORE INTO citations VALUES (?,?)", crows)
        got += len(prows)
        edges += len(crows)
        cursor = data["meta"].get("next_cursor")
        if got % 2000 < 200:
            print(f"[openalex] {got} papers, {edges} citation edges …")
    set_meta("openalex.papers", str(got))
    set_meta("openalex.scope", base["filter"])
    print(f"[openalex] DONE: {got} papers, {edges} citation edges -> papers/citations")
    return got


if __name__ == "__main__":
    init_db()
    pull(int(sys.argv[1]) if len(sys.argv) > 1 else 30000)
