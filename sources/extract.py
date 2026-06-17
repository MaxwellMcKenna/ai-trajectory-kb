"""Per-paper structured extraction via DeepSeek V4-Flash.

Reads paper title+abstract, emits queryable structured JSON:
  key_claims, methods, capabilities, predictions, limitations,
  metrics, dependencies, topic_tags, forward_implications

Idempotent (skips already-extracted papers), resumable, parallel,
cost-tracked. Designed to scale to 622k papers in one detached run.
"""
from __future__ import annotations
import argparse
import asyncio
import json
import os
import sys
import time
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from structure.db import ROOT, connect, init_db, set_meta  # noqa: E402

API = "https://api.deepseek.com/v1/chat/completions"
DEFAULT_MODEL = "deepseek-v4-flash"

SYSTEM = """You are a terse, high-signal extractor for an AI-trajectory knowledge base.
Given a paper title and abstract, return STRICT JSON with this schema:
{
  "key_claims": ["..."],            // 1-5 main claims (what the paper asserts)
  "methods": ["..."],               // techniques/approaches used (brief)
  "capabilities": ["..."],          // capabilities demonstrated (what AI/system can now do)
  "predictions": [                  // forward-looking claims (if any)
     {"claim":"...","horizon":"near/mid/long","confidence":"low/med/high"}
  ],
  "limitations": ["..."],           // limits/caveats the paper acknowledges
  "metrics": {"benchmark":"score", ...},  // key numerical results (skip if none)
  "dependencies": [                 // what it builds on
     {"kind":"paper|dataset|method|model","name":"..."}
  ],
  "topic_tags": ["..."],            // trajectory-relevant tags: scaling, agents,
                                    // embodied, reasoning, alignment, robotics,
                                    // multimodal, efficiency, safety, etc.
  "forward_implications": "1-2 sentence judgment of what this means for AI trajectory."
}
Be concise. Omit fields that don't apply (empty list/dict). Return ONLY the JSON object."""


def _ensure_schema():
    with connect() as c:
        c.execute("""
        CREATE TABLE IF NOT EXISTS paper_extractions (
          openalex_id          TEXT PRIMARY KEY,
          extraction_model     TEXT,
          extraction_date      TEXT,
          key_claims           TEXT,
          methods              TEXT,
          capabilities         TEXT,
          predictions          TEXT,
          limitations          TEXT,
          metrics              TEXT,
          dependencies         TEXT,
          topic_tags           TEXT,
          forward_implications TEXT,
          tokens_in            INTEGER,
          tokens_out           INTEGER,
          cost_usd             REAL,
          raw_response         TEXT
        )""")
        c.execute("CREATE INDEX IF NOT EXISTS ix_ext_model "
                  "ON paper_extractions(extraction_model)")


def _load_key() -> str:
    # Try both .env files (Win/.env and Explore/.env)
    for envp in ("/Volumes/CrucialX9/Win/.env",
                  "/Volumes/CrucialX9/Explore/.env"):
        try:
            with open(envp) as f:
                for line in f:
                    line = line.strip()
                    if line.startswith("DEEPSEEK_API="):
                        return line.split("=", 1)[1].strip().strip('"').strip("'")
        except FileNotFoundError:
            pass
    key = os.environ.get("DEEPSEEK_API")
    if not key:
        sys.exit("DEEPSEEK_API not found in env or .env files")
    return key


# DeepSeek V4-Flash pricing (verify against your account; currently posted rates
# are around input $0.27/Mtok cache-miss + output $1.10/Mtok for V3 — V4 may
# differ. Cost field is informational; actual billing is on your account.)
PRICE_IN_PER_MTOK = 0.27
PRICE_OUT_PER_MTOK = 1.10


async def _extract_one(client: httpx.AsyncClient, key: str, model: str,
                        oid: str, title: str, abstract: str, sem: asyncio.Semaphore):
    async with sem:
        prompt = f"TITLE: {title or '(no title)'}\n\nABSTRACT: {abstract}"
        for attempt in range(4):
            try:
                r = await client.post(
                    API,
                    headers={"Authorization": f"Bearer {key}",
                             "Content-Type": "application/json"},
                    json={
                        "model": model,
                        "messages": [{"role": "system", "content": SYSTEM},
                                     {"role": "user", "content": prompt}],
                        "response_format": {"type": "json_object"},
                        "temperature": 0.0,
                        "max_tokens": 900,
                    },
                    timeout=120,
                )
                if r.status_code == 429:
                    await asyncio.sleep(2 ** attempt + 2)
                    continue
                r.raise_for_status()
                data = r.json()
                content = data["choices"][0]["message"]["content"]
                usage = data.get("usage", {})
                tin, tout = usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0)
                cost = tin * PRICE_IN_PER_MTOK / 1e6 + tout * PRICE_OUT_PER_MTOK / 1e6
                obj = json.loads(content)
                return (oid, model, time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                        json.dumps(obj.get("key_claims", []), ensure_ascii=False),
                        json.dumps(obj.get("methods", []), ensure_ascii=False),
                        json.dumps(obj.get("capabilities", []), ensure_ascii=False),
                        json.dumps(obj.get("predictions", []), ensure_ascii=False),
                        json.dumps(obj.get("limitations", []), ensure_ascii=False),
                        json.dumps(obj.get("metrics", {}), ensure_ascii=False),
                        json.dumps(obj.get("dependencies", []), ensure_ascii=False),
                        json.dumps(obj.get("topic_tags", []), ensure_ascii=False),
                        obj.get("forward_implications", ""),
                        tin, tout, cost, content), None
            except (httpx.HTTPError, json.JSONDecodeError, KeyError) as e:
                if attempt == 3:
                    return None, f"{type(e).__name__}: {e}"
                await asyncio.sleep(2 ** attempt + 1)


async def run(limit: int | None, model: str, concurrency: int, sample: str):
    key = _load_key()
    _ensure_schema()
    with connect() as c:
        done = {r[0] for r in c.execute(
            "SELECT openalex_id FROM paper_extractions").fetchall()}
        if sample == "seed":
            rows = c.execute(
                "SELECT openalex_id, title, abstract FROM papers "
                "WHERE is_seed=1 AND abstract IS NOT NULL AND abstract != ''"
            ).fetchall()
        elif sample == "recent":
            rows = c.execute(
                "SELECT openalex_id, title, abstract FROM papers "
                "WHERE publication_date >= date('now','-60 days') "
                "AND abstract IS NOT NULL AND abstract != '' "
                "ORDER BY publication_date DESC"
            ).fetchall()
        elif sample == "top":
            rows = c.execute(
                "SELECT openalex_id, title, abstract FROM papers "
                "WHERE abstract IS NOT NULL AND abstract != '' "
                "ORDER BY COALESCE(cited_by_count,0) DESC"
            ).fetchall()
        else:  # all
            rows = c.execute(
                "SELECT openalex_id, title, abstract FROM papers "
                "WHERE abstract IS NOT NULL AND abstract != ''"
            ).fetchall()
    rows = [r for r in rows if r[0] not in done]
    if limit:
        rows = rows[:limit]
    if not rows:
        print("[extract] nothing to do (all already extracted in selected scope)")
        return
    print(f"[extract] {len(rows)} papers to extract via {model} (concurrency={concurrency})")
    sem = asyncio.Semaphore(concurrency)
    n_ok = n_err = total_cost = 0
    t0 = time.time()
    async with httpx.AsyncClient() as client:
        tasks = [_extract_one(client, key, model, oid, title, abstract, sem)
                 for (oid, title, abstract) in rows]
        for i, fut in enumerate(asyncio.as_completed(tasks), 1):
            row, err = await fut
            if err:
                n_err += 1
                continue
            with connect() as c:
                c.execute(
                    "INSERT OR REPLACE INTO paper_extractions VALUES "
                    "(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", row)
            n_ok += 1
            total_cost += row[14]
            if i % 25 == 0 or i == len(rows):
                rate = i / (time.time() - t0)
                eta = (len(rows) - i) / rate if rate > 0 else 0
                print(f"[extract] {i}/{len(rows)} ok={n_ok} err={n_err} "
                      f"cost=${total_cost:.4f} rate={rate:.2f}/s eta={eta/60:.1f}min")
    set_meta("extract.last_run_papers", str(n_ok))
    set_meta("extract.last_run_cost_usd", f"{total_cost:.4f}")
    set_meta("extract.last_run_model", model)
    print(f"[extract] DONE  ok={n_ok}  err={n_err}  cost=${total_cost:.4f}  "
          f"avg=${total_cost/max(n_ok,1):.6f}/paper")
    print(f"[extract] full-corpus extrapolation: "
          f"${total_cost/max(n_ok,1) * 622000:.0f} for 622k papers")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=100)
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--concurrency", type=int, default=10)
    ap.add_argument("--sample", choices=["seed", "recent", "top", "all"],
                     default="recent",
                     help="seed: trustworthy spine; recent: last 60 days; "
                          "top: highest-cited; all: full corpus")
    args = ap.parse_args()
    try:
        sys.stdout.reconfigure(line_buffering=True)
    except Exception:
        pass
    init_db()
    asyncio.run(run(args.limit, args.model, args.concurrency, args.sample))
