# ai-trajectory-kb

A **$0, local-first** knowledge base over **AI progress & trajectory** — all relevant
papers, every model iteration, and primary industry sources — queried via **Claude Code**
(your existing subscription is the synthesis brain; no paid LLM API).

## Design (assemble, don't build)

| Layer | What | Cost |
|---|---|---|
| Trajectory / "every iteration" | **Epoch AI** Data on AI Models (`epochai`, CC-BY) + Stanford HAI AI Index 2026 + HELM | $0 |
| Paper corpus + citation graph | **OpenAlex** AI/ML slice (CC0 API) + **Semantic Scholar S2ORC** full text (free key) | $0 |
| RAG engine (retrieval/index only) | **PaperQA2** with **local `bge` embeddings** — *not* its paid LLM loop | $0 |
| Synthesis brain | **Claude Code** querying the PaperQA2 index + the SQLite trajectory tables | $0* |

\* No *additional* spend — uses your existing Claude Code access, not a billed API key.

## Why not build from scratch

A live landscape sweep (2026-05-18) found the heavy 80% already exists open-source and
maintained. The genuine custom ~20% is: AI-scoping/curation of the all-of-science corpus,
the **unified living timeline** (papers → model releases → benchmark deltas → dates —
the biggest open gap since Papers With Code died July 2025 with no successor), glue/refresh,
and trajectory-specific prompting.

## Layout

```
config.yaml            sources & scope (arXiv cats, OpenAlex concepts, date window)
sources/               epoch.py  ai_index.py  helm.py  openalex.py  s2orc.py
ingest/                normalize.py  chunk.py  embed.py  index.py
structure/             schema.sql  timeline.py        # the custom unified timeline
query/                 retrieve.py  cli.py            # what Claude Code calls
data/                  kb.sqlite  corpus.lance/  raw/
refresh.sh             manual incremental re-run
```

## Quickstart

```bash
uv venv --python 3.12 .venv
.venv/bin/python -m pip install -e .
.venv/bin/python -m structure.timeline --init        # build kb.sqlite
.venv/bin/python -m sources.epoch                     # load Epoch trajectory data
.venv/bin/python -m query.cli "where is training compute heading"
```

## Constraints (honest)

16 GB RAM / arm64 Mac → local `bge-base` embeddings, modest batch, one-time overnight
corpus embed. Full OpenAlex snapshot (~1.6 TB) does **not** fit — only the AI-scoped API
slice is pulled. `$0` means no paid LLM API; PaperQA2's own agent loop is *not* used.
