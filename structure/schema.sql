-- ai-trajectory-kb SQLite schema. Idempotent.

-- Refresh bookkeeping for the manual-refresh workflow.
CREATE TABLE IF NOT EXISTS meta (
    key         TEXT PRIMARY KEY,
    value       TEXT,
    updated_at  TEXT
);

-- Epoch AI "Data on AI Models" (CC-BY) — the canonical "every iteration" spine.
-- Columns mirror the public CSV (sanitized to snake_case); see source_csv in meta.
CREATE TABLE IF NOT EXISTS epoch_models (
    model                       TEXT,
    organization                TEXT,
    publication_date            TEXT,
    domain                      TEXT,
    task                        TEXT,
    parameters                  REAL,
    training_compute_flop       REAL,
    training_dataset            TEXT,
    training_dataset_size_total TEXT,
    confidence                  TEXT,
    link                        TEXT,
    reference                   TEXT,
    citations                   REAL,
    authors                     TEXT,
    abstract                    TEXT,
    organization_categorization TEXT,
    country_of_organization     TEXT,
    notability_criteria         TEXT,
    training_time_hours         REAL,
    training_hardware           TEXT,
    hardware_quantity           REAL,
    training_compute_cost_2023_usd REAL,
    training_power_draw_w       REAL,
    base_model                  TEXT,
    model_accessibility         TEXT,
    frontier_model              TEXT,
    open_model_weights          TEXT,
    raw_json                    TEXT,            -- full original row, for columns not promoted
    PRIMARY KEY (model, organization, publication_date)
);
CREATE INDEX IF NOT EXISTS ix_epoch_pubdate ON epoch_models(publication_date);
CREATE INDEX IF NOT EXISTS ix_epoch_org     ON epoch_models(organization);
CREATE INDEX IF NOT EXISTS ix_epoch_frontier ON epoch_models(frontier_model);

-- Stanford HAI AI Index public data (CC-BY) — long format for flexibility.
CREATE TABLE IF NOT EXISTS ai_index_metrics (
    edition   TEXT,
    chapter   TEXT,
    metric    TEXT,
    year      INTEGER,
    value     REAL,
    unit      TEXT,
    source    TEXT,
    raw_json  TEXT
);
CREATE INDEX IF NOT EXISTS ix_aii_metric ON ai_index_metrics(metric, year);

-- HELM benchmark results (Stanford CRFM) — capability trajectory.
CREATE TABLE IF NOT EXISTS helm_results (
    suite     TEXT,
    scenario  TEXT,
    model     TEXT,
    metric    TEXT,
    value     REAL,
    run_date  TEXT,
    raw_json  TEXT
);
CREATE INDEX IF NOT EXISTS ix_helm_model ON helm_results(model, scenario);

-- OpenAlex AI/ML slice (CC0) — paper corpus + metadata.
CREATE TABLE IF NOT EXISTS papers (
    openalex_id     TEXT PRIMARY KEY,
    doi             TEXT,
    arxiv_id        TEXT,
    title           TEXT,
    abstract        TEXT,
    publication_date TEXT,
    authors         TEXT,
    venue           TEXT,
    cited_by_count  INTEGER,
    concepts        TEXT,
    fulltext_status TEXT DEFAULT 'none',   -- none | abstract | s2orc
    fulltext_path   TEXT
);
CREATE INDEX IF NOT EXISTS ix_papers_date ON papers(publication_date);
CREATE INDEX IF NOT EXISTS ix_papers_arxiv ON papers(arxiv_id);
CREATE INDEX IF NOT EXISTS ix_papers_cites ON papers(cited_by_count);

-- Citation edges (directed: citing -> cited).
CREATE TABLE IF NOT EXISTS citations (
    citing_openalex_id TEXT,
    cited_openalex_id  TEXT,
    PRIMARY KEY (citing_openalex_id, cited_openalex_id)
);

-- THE CUSTOM 20%: the unified living timeline nobody maintains open-source
-- since Papers With Code died (Jul 2025). One row = one dated trajectory event.
CREATE TABLE IF NOT EXISTS timeline (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    event_date  TEXT,
    event_type  TEXT,   -- model_release | paper | benchmark_delta | capability_claim
    title       TEXT,
    org         TEXT,
    ref_epoch_model TEXT,
    ref_paper_id    TEXT,
    metric      TEXT,
    value       REAL,
    unit        TEXT,
    source      TEXT,
    notes       TEXT
);
CREATE INDEX IF NOT EXISTS ix_timeline_date ON timeline(event_date);
CREATE INDEX IF NOT EXISTS ix_timeline_type ON timeline(event_type);

-- ===================================================================
-- CANONICAL ENTITY + PROVENANCE LAYER (Codex revision)
-- Center of gravity: provenance & source coverage, NOT a RAG framework.
-- Trajectory is NOT downstream of papers — primary sources are first-class.
-- ===================================================================

-- Canonical organizations (alias-resolved).
CREATE TABLE IF NOT EXISTS orgs (
    org_id     TEXT PRIMARY KEY,         -- slug, e.g. 'openai'
    name       TEXT,
    aliases    TEXT,                     -- json list
    country    TEXT,
    category   TEXT                      -- industry | academia | gov | collab
);

-- Canonical model families, e.g. 'gpt', 'claude', 'llama', 'gemini'.
CREATE TABLE IF NOT EXISTS model_families (
    family_id  TEXT PRIMARY KEY,
    name       TEXT,
    org_id     TEXT REFERENCES orgs(org_id)
);

-- One row per model RELEASE/iteration — the entity-resolution spine.
-- Links the same release across Epoch, papers, and primary sources.
CREATE TABLE IF NOT EXISTS model_releases (
    release_id      TEXT PRIMARY KEY,    -- slug e.g. 'openai/gpt-5.5'
    family_id       TEXT REFERENCES model_families(family_id),
    org_id          TEXT REFERENCES orgs(org_id),
    name            TEXT,
    version         TEXT,
    release_date    TEXT,
    accessibility   TEXT,
    params          REAL,
    training_compute_flop REAL,
    epoch_model_key TEXT,                -- -> epoch_models (model||org||date)
    arxiv_id        TEXT,                -- -> papers.arxiv_id (if any)
    confidence      TEXT,
    notes           TEXT
);
CREATE INDEX IF NOT EXISTS ix_rel_date ON model_releases(release_date);
CREATE INDEX IF NOT EXISTS ix_rel_org  ON model_releases(org_id);

-- Primary-source registry + append-only snapshots.
-- kind: model_card | system_card | release_notes | api_changelog |
--       blog | paper | dataset | benchmark | report
CREATE TABLE IF NOT EXISTS sources (
    source_id     TEXT PRIMARY KEY,      -- sha1(url+fetched_at) or stable slug
    kind          TEXT,
    org_id        TEXT,
    title         TEXT,
    url           TEXT,
    published_date TEXT,
    fetched_at    TEXT,
    content_path  TEXT,                  -- snapshot under data/raw/sources/
    sha256        TEXT,
    meta_json     TEXT
);
CREATE INDEX IF NOT EXISTS ix_src_kind ON sources(kind);
CREATE INDEX IF NOT EXISTS ix_src_url  ON sources(url);

-- Generic provenance: which source backs which canonical fact.
CREATE TABLE IF NOT EXISTS provenance (
    entity_type TEXT,                    -- model_release | org | metric | paper
    entity_id   TEXT,
    source_id   TEXT REFERENCES sources(source_id),
    field       TEXT,
    confidence  TEXT
);
CREATE INDEX IF NOT EXISTS ix_prov_entity ON provenance(entity_type, entity_id);
