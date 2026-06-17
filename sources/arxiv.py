"""Comprehensive in-domain arXiv harvester via OAI-PMH ($0, no key).

Why this finally works: arXiv IDs ARE canonical identity. Harvesting by
category eliminates the entity-resolution problem that broke every OpenAlex
approach 5×. OAI-PMH is built for bulk + incremental (resumption tokens,
`from` date) — so the same code does the full backfill AND daily freshness
(catches DeepSeek-V4-class papers automatically).

Honest scope: arXiv gives papers + abstracts + identity + freshness, NOT a
citation graph (arXiv has none). Citations stay a separate tiered enrichment.
"""
from __future__ import annotations
import sys
import time
from datetime import date, datetime
from pathlib import Path
from xml.etree import ElementTree as ET

import requests
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from structure.db import connect, get_meta, init_db, load_config, set_meta  # noqa: E402

OAI = "https://export.arxiv.org/oai2"
NS = {"oai": "http://www.openarchives.org/OAI/2.0/",
      "ax": "http://arxiv.org/OAI/arXiv/"}


class _Busy(Exception):
    pass


# Retry on arXiv's 503 flow-control AND on transient network errors
# (ReadTimeout / ConnectionError / ChunkedEncodingError). One blip on a
# multi-hour run must not kill the harvest.
@retry(retry=retry_if_exception_type((_Busy, requests.RequestException)),
       stop=stop_after_attempt(12),
       wait=wait_exponential(multiplier=2, min=5, max=120))
def _req(params: dict) -> bytes:
    r = requests.get(OAI, params=params,
                      headers={"User-Agent": "ai-trajectory-kb/0.1"},
                      timeout=120)
    if r.status_code == 503:                       # arXiv flow control
        time.sleep(int(r.headers.get("Retry-After", 20)))
        raise _Busy()
    r.raise_for_status()
    return r.content


def _text(el, path):
    n = el.find(path, NS)
    return n.text.strip() if n is not None and n.text else None


def harvest(full: bool = False) -> int:
    cfg = load_config()
    allow = set(cfg["arxiv_categories"])
    sets = cfg["arxiv_oai_sets"]
    start = (cfg["scope"]["date_from"] if full
             else get_meta("arxiv.last_harvest") or cfg["scope"]["date_from"])
    today = date.today().isoformat()
    print(f"[arxiv] OAI-PMH harvest sets={sets} from={start} "
          f"(allow {len(allow)} cats); {'FULL backfill' if full else 'incremental'}")
    total, kept = 0, 0
    for oset in sets:
        params = {"verb": "ListRecords", "metadataPrefix": "arXiv",
                  "set": oset, "from": start}
        page = 0
        while True:
            try:
                xml = _req(params)
            except requests.HTTPError as e:
                print(f"[arxiv] set={oset} stop: {e}")
                break
            root = ET.fromstring(xml)
            err = root.find("oai:error", NS)
            if err is not None:
                # noRecordsMatch etc. — normal terminal condition
                print(f"[arxiv] set={oset}: {err.get('code')} ({err.text})")
                break
            recs = root.findall(".//oai:record", NS)
            rows = []
            for rec in recs:
                total += 1
                meta = rec.find(".//ax:arXiv", NS)
                if meta is None:                   # deleted record
                    continue
                cats = (_text(meta, "ax:categories") or "").split()
                if not (set(cats) & allow):
                    continue
                aid = _text(meta, "ax:id")
                if not aid:
                    continue
                created = _text(meta, "ax:created")
                rows.append((
                    f"arxiv:{aid}",
                    (f"10.48550/arXiv.{aid}"),
                    aid,
                    _text(meta, "ax:title"),
                    _text(meta, "ax:abstract"),
                    created,
                    _text(meta, "ax:authors"),
                    "arXiv",
                    None,
                    " ".join(cats),
                    "abstract",
                    None,
                ))
            if rows:
                with connect() as c:
                    c.executemany(
                        "INSERT OR REPLACE INTO papers (openalex_id,doi,"
                        "arxiv_id,title,abstract,publication_date,authors,"
                        "venue,cited_by_count,concepts,fulltext_status,"
                        "fulltext_path) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", rows)
                kept += len(rows)
            page += 1
            if page % 5 == 0:
                print(f"[arxiv] set={oset} page {page}: seen {total}, kept {kept}")
            tok = root.find(".//oai:resumptionToken", NS)
            if tok is None or not (tok.text and tok.text.strip()):
                break
            params = {"verb": "ListRecords", "resumptionToken": tok.text.strip()}
            time.sleep(3)                          # arXiv asks ~1 req / 3s
    set_meta("arxiv.last_harvest", today)
    set_meta("arxiv.papers_kept", str(kept))
    print(f"[arxiv] DONE: scanned {total} records, kept {kept} in-domain "
          f"-> papers (identity = arxiv:<id>)")
    return kept


if __name__ == "__main__":
    # Line-buffer stdout so progress is visible live even when redirected to
    # a file/log (default is block-buffering -> log looks empty for ages).
    try:
        sys.stdout.reconfigure(line_buffering=True)
    except Exception:
        pass
    init_db()
    harvest(full=("--full" in sys.argv))
