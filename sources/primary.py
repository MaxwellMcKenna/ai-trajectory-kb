"""Primary-source fetcher — first-class, runs BEFORE the paper corpus.

Reads sources/registry.yaml, politely fetches public pages, extracts clean
text (trafilatura), snapshots append-only to data/raw/sources/ with sha256,
and upserts into the `sources` table. Content change -> new snapshot row
(provenance history); identical content -> idempotent no-op.

Public pages only; robots.txt respected; rate-limited.
"""
from __future__ import annotations
import hashlib
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import requests
import trafilatura
import yaml
from protego import Protego
from tenacity import retry, stop_after_attempt, wait_exponential

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from structure.db import ROOT, connect, init_db, set_meta  # noqa: E402

UA = "ai-trajectory-kb/0.1 (personal research KB; +https://epoch.ai)"
DELAY_S = 2.5
_robots: dict[str, Protego | None] = {}


def _allowed(url: str) -> bool:
    """Correct robots eval via Protego (Scrapy's parser). Python's stdlib
    urllib.robotparser misparses `Allow: /` and falsely returns disallowed."""
    base = "{0.scheme}://{0.netloc}".format(urlparse(url))
    if base not in _robots:
        try:
            r = requests.get(base + "/robots.txt",
                             headers={"User-Agent": UA}, timeout=20)
            _robots[base] = Protego.parse(r.text) if r.ok else None
        except Exception:
            _robots[base] = None
    rp = _robots[base]
    if rp is None:
        return True  # no readable robots -> assume allowed
    try:
        return rp.can_fetch(url, UA)
    except Exception:
        return True


@retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, max=15))
def _get(url: str) -> str:
    r = requests.get(url, headers={"User-Agent": UA}, timeout=45)
    r.raise_for_status()
    return r.text


def _iter_registry(reg: dict):
    for o in reg.get("orgs", []):
        for s in o.get("sources", []):
            yield o["org_id"], s["kind"], s["url"]
    for t in reg.get("trackers", []):
        yield t["org_id"], t["kind"], t["url"]


def fetch_all(limit: int | None = None) -> int:
    reg = yaml.safe_load((ROOT / "sources" / "registry.yaml").read_text())
    snap_dir = ROOT / "data" / "raw" / "sources"
    snap_dir.mkdir(parents=True, exist_ok=True)
    n_new = 0
    items = list(_iter_registry(reg))
    if limit:
        items = items[:limit]
    for org_id, kind, url in items:
        if not _allowed(url):
            print(f"[primary] robots-disallowed, skip: {url}")
            continue
        try:
            html = _get(url)
        except Exception as e:
            print(f"[primary] FAIL {url}: {e}")
            time.sleep(DELAY_S)
            continue
        text = trafilatura.extract(html, include_links=True,
                                   favor_recall=True) or ""
        meta = trafilatura.extract_metadata(html)
        title = (getattr(meta, "title", None) or url)
        pub = getattr(meta, "date", None)
        sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
        src_id = hashlib.sha1(f"{url}|{sha[:16]}".encode()).hexdigest()[:20]
        with connect() as c:
            exists = c.execute(
                "SELECT 1 FROM sources WHERE source_id=?", (src_id,)).fetchone()
        if exists:
            print(f"[primary] unchanged: {kind:<14} {url}")
            time.sleep(DELAY_S)
            continue
        cpath = snap_dir / f"{src_id}.txt"
        cpath.write_text(text, encoding="utf-8")
        with connect() as c:
            c.execute(
                "INSERT INTO sources(source_id,kind,org_id,title,url,"
                "published_date,fetched_at,content_path,sha256,meta_json) "
                "VALUES (?,?,?,?,?,?,?,?,?,?)",
                (src_id, kind, org_id, title[:300], url, pub,
                 datetime.now(timezone.utc).isoformat(timespec="seconds"),
                 str(cpath.relative_to(ROOT)), sha,
                 f'{{"chars":{len(text)}}}'))
        n_new += 1
        print(f"[primary] +{kind:<14} {org_id:<16} {len(text):>6}c  {url}")
        time.sleep(DELAY_S)
    set_meta("primary.sources_total",
             str(connect().execute("SELECT COUNT(*) FROM sources").fetchone()[0]))
    print(f"[primary] {n_new} new/changed snapshots")
    return n_new


if __name__ == "__main__":
    init_db()
    lim = int(sys.argv[1]) if len(sys.argv) > 1 else None
    fetch_all(lim)
