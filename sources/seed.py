"""Curated trajectory seed — resolved via SEMANTIC SCHOLAR (S2).

Why S2 not OpenAlex: S2 supports EXACT arXiv-ID lookup (paper/arXiv:<id>),
so the landmark papers resolve by identity (no fuzzy-match junk) AND carry
correctly-merged citation counts (OpenAlex fragmented "Attention Is All You
Need" to ~6.5k; S2 gives the true ~100k+). This makes the spine trustworthy.

Proven the hard way (5×): volume can't yield the trajectory; identity-keyed
curation can. This is that curation, on a source that resolves identity well.
"""
from __future__ import annotations
import os
import re
import sys
import time
from pathlib import Path

import requests
from tenacity import (RetryError, retry, retry_if_exception_type,
                      stop_after_attempt, wait_exponential)

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from structure.db import connect, init_db, load_config, set_meta  # noqa: E402

S2 = "https://api.semanticscholar.org/graph/v1"
FIELDS = ("paperId,externalIds,title,abstract,year,publicationDate,"
          "citationCount,referenceCount")
DELAY = 3.2  # unauthenticated shared pool is ~1 req/s and bursty-429s

# (title, arxiv_id) — the trajectory spine. Identity-keyed; extend freely.
SEED = [
    ("Attention Is All You Need", "1706.03762"),
    ("BERT: Pre-training of Deep Bidirectional Transformers for Language Understanding", "1810.04805"),
    ("Improving Language Understanding by Generative Pre-Training", None),
    ("Language Models are Unsupervised Multitask Learners", None),
    ("Language Models are Few-Shot Learners", "2005.14165"),
    ("Scaling Laws for Neural Language Models", "2001.08361"),
    ("Training Compute-Optimal Large Language Models", "2203.15556"),
    ("Emergent Abilities of Large Language Models", "2206.07682"),
    ("Chain-of-Thought Prompting Elicits Reasoning in Large Language Models", "2201.11903"),
    ("Training language models to follow instructions with human feedback", "2203.02155"),
    ("LLaMA: Open and Efficient Foundation Language Models", "2302.13971"),
    ("Llama 2: Open Foundation and Fine-Tuned Chat Models", "2307.09288"),
    ("GPT-4 Technical Report", "2303.08774"),
    ("Mixtral of Experts", "2401.04088"),
    ("DeepSeek-V3 Technical Report", "2412.19437"),
    ("DeepSeek-R1: Incentivizing Reasoning Capability in LLMs via Reinforcement Learning", "2501.12948"),
    ("An Image is Worth 16x16 Words: Transformers for Image Recognition at Scale", "2010.11929"),
    ("Learning Transferable Visual Models From Natural Language Supervision", "2103.00020"),
    ("High-Resolution Image Synthesis with Latent Diffusion Models", "2112.10752"),
    ("Denoising Diffusion Probabilistic Models", "2006.11239"),
    ("Proximal Policy Optimization Algorithms", "1707.06347"),
    ("Mastering the game of Go without human knowledge", None),
    ("Highly accurate protein structure prediction with AlphaFold", None),
    ("Deep reinforcement learning from human preferences", "1706.03741"),
    ("Constitutional AI: Harmlessness from AI Feedback", "2212.08073"),
    ("Direct Preference Optimization: Your Language Model is Secretly a Reward Model", "2305.18290"),
    ("RoBERTa: A Robustly Optimized BERT Pretraining Approach", "1907.11692"),
    ("Exploring the Limits of Transfer Learning with a Unified Text-to-Text Transformer", "1910.10683"),
    ("Switch Transformers: Scaling to Trillion Parameter Models", "2101.03961"),
    ("FlashAttention: Fast and Memory-Efficient Exact Attention with IO-Awareness", "2205.14135"),
    ("LoRA: Low-Rank Adaptation of Large Language Models", "2106.09685"),
    ("Retrieval-Augmented Generation for Knowledge-Intensive NLP Tasks", "2005.11401"),
    ("Self-Instruct: Aligning Language Models with Self-Generated Instructions", "2212.10560"),
    ("Tree of Thoughts: Deliberate Problem Solving with Large Language Models", "2305.10601"),
    ("Sparks of Artificial General Intelligence: Early experiments with GPT-4", "2303.12712"),
    ("Gemini: A Family of Highly Capable Multimodal Models", "2312.11805"),
    ("The Llama 3 Herd of Models", "2407.21783"),
    ("Qwen2 Technical Report", "2407.10671"),
    ("Mamba: Linear-Time Sequence Modeling with Selective State Spaces", "2312.00752"),
    ("Scaling Instruction-Finetuned Language Models", "2210.11416"),
]


def _norm(s: str) -> set:
    return set(re.findall(r"[a-z0-9]+", (s or "").lower()))


def _headers() -> dict:
    key = os.environ.get(load_config()["sources"]["s2orc"]["api_key_env"])
    return {"x-api-key": key} if key else {}


class _RateLimited(Exception):
    pass


@retry(retry=retry_if_exception_type(_RateLimited),
       stop=stop_after_attempt(3),
       wait=wait_exponential(multiplier=2, min=3, max=20))
def _get(path: str, params: dict) -> dict | None:
    r = requests.get(f"{S2}{path}", params=params, headers=_headers(),
                      timeout=40)
    if r.status_code == 429:
        time.sleep(float(r.headers.get("Retry-After", 4)))
        raise _RateLimited()
    if not r.ok:
        return None
    return r.json()


def _safe_get(path: str, params: dict):
    """Never let one paper's rate-limit crash the batch. Returns
    (data|None, rate_limited:bool)."""
    try:
        return _get(path, params), False
    except RetryError:
        return None, True
    except requests.RequestException:
        return None, False


def _resolve(title: str, arxiv: str | None):
    """Returns (work|None, rate_limited:bool)."""
    if arxiv:  # exact identity — no guardrail needed
        d, rl = _safe_get(f"/paper/arXiv:{arxiv}", {"fields": FIELDS})
        if d and d.get("paperId"):
            return d, False
        if rl:
            return None, True
    d, rl = _safe_get("/paper/search/match",
                      {"query": title, "fields": FIELDS})
    if rl:
        return None, True
    cand = (d or {}).get("data") or []
    if not cand:
        return None, False
    w = cand[0]
    want, got = _norm(title), _norm(w.get("title"))
    jacc = len(want & got) / len(want | got or {1})
    return (w if (jacc >= 0.6 or want.issubset(got)) else None), False


def load() -> int:
    with connect() as c:
        cols = [r[1] for r in c.execute("PRAGMA table_info(papers)")]
        if "is_seed" not in cols:
            c.execute("ALTER TABLE papers ADD COLUMN is_seed INTEGER DEFAULT 0")
        if "s2_paper_id" not in cols:
            c.execute("ALTER TABLE papers ADD COLUMN s2_paper_id TEXT")
        c.execute("DELETE FROM papers WHERE is_seed=1")
    n, rate_limited = 0, 0
    has_key = bool(os.environ.get(
        load_config()["sources"]["s2orc"]["api_key_env"]))
    for title, arxiv in SEED:
        w, rl = _resolve(title, arxiv)
        time.sleep(DELAY if has_key else DELAY * 2)
        if rl:
            rate_limited += 1
            print(f"[seed] RATE-LIMITED (skipped): {title[:55]}")
            continue
        if not w:
            print(f"[seed] NOT FOUND: {title[:60]}")
            continue
        ext = w.get("externalIds") or {}
        pid = w["paperId"]
        with connect() as c:
            c.execute(
                "INSERT OR REPLACE INTO papers (openalex_id,doi,arxiv_id,title,"
                "abstract,publication_date,authors,venue,cited_by_count,"
                "concepts,fulltext_status,fulltext_path,is_seed,s2_paper_id) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,1,?)",
                (f"s2:{pid}", ext.get("DOI"), arxiv or ext.get("ArXiv"),
                 w.get("title"), w.get("abstract"),
                 w.get("publicationDate") or (str(w["year"]) + "-01-01"
                                              if w.get("year") else None),
                 None, None, w.get("citationCount"), None, "abstract",
                 None, pid))
        n += 1
        print(f"[seed] +{w.get('citationCount'):>7}c  {(w.get('title') or '')[:60]}")
    set_meta("seed.papers", str(n))
    set_meta("seed.source", "semantic-scholar")
    print(f"[seed] {n}/{len(SEED)} anchored via S2 (true cites)"
          f"{f'; {rate_limited} rate-limited' if rate_limited else ''}")
    if rate_limited and not has_key:
        print("[seed] NOTE: unauthenticated S2 pool is saturated. For a "
              "reliable full run, get a FREE key (semanticscholar.org/"
              "product/api), then: export S2_API_KEY=... && kb build")
    return n


if __name__ == "__main__":
    init_db()
    load()
