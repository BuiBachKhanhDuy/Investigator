-- The Investigator: database structure (no data). Mirrors the live database; test/test_schema.py checks that.
--
-- Rebuild from scratch:
--   createdb investigator
--   psql -v ON_ERROR_STOP=1 -1 -d investigator -f schema.sql
--   python seed_v2.py          projects, actors, handles and the gold events (put the DB_* values in .env first)
--   python ingest.py --reset   replace the gold events with blind-ingested ones (EXTRACTOR_MODEL=qwen3:4b for local)
--   python embed.py --all

CREATE EXTENSION IF NOT EXISTS "uuid-ossp";
CREATE EXTENSION IF NOT EXISTS vector;

CREATE FUNCTION trigger_set_updated_at() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    NEW.updated_at = NOW();
    RETURN NEW;
END;
$$;

CREATE TABLE projects (
    id           UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    project_code VARCHAR(50) UNIQUE NOT NULL,
    project_name VARCHAR(255) NOT NULL,
    client_name  VARCHAR(255) NOT NULL,
    status       VARCHAR(50) NOT NULL DEFAULT 'ACTIVE'
        CHECK (status IN ('ACTIVE', 'AT_RISK', 'ESCALATED', 'COMPLETED', 'ON_HOLD')),
    created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at   TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE actors (
    id           UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    full_name    VARCHAR(255) NOT NULL,
    role         VARCHAR(50) NOT NULL
        CHECK (role IN ('CLIENT', 'PM', 'TECH_LEAD', 'DEV', 'QA', 'STAKEHOLDER')),
    organization VARCHAR(100)
);

CREATE TABLE actor_identities (
    id              UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    actor_id        UUID NOT NULL REFERENCES actors(id) ON DELETE CASCADE,
    channel         VARCHAR(30) NOT NULL
        CHECK (channel IN ('EMAIL', 'CHAT', 'TICKET', 'MEETING_NOTE')),
    external_handle VARCHAR(255) NOT NULL,
    UNIQUE (channel, external_handle)
);

CREATE TABLE events (
    id                UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    project_id        UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    actor_id          UUID REFERENCES actors(id) ON DELETE SET NULL,
    source_channel    VARCHAR(30) NOT NULL
        CHECK (source_channel IN ('EMAIL', 'CHAT', 'TICKET', 'MEETING_NOTE')),
    external_event_id VARCHAR(255) NOT NULL,
    event_type        VARCHAR(50) NOT NULL
        CHECK (event_type IN ('PROMISE', 'BLOCKER', 'SCOPE_CHANGE', 'DECISION', 'STATUS_UPDATE', 'COMPLAINT', 'CHATTER')),
    is_noise          BOOLEAN NOT NULL DEFAULT FALSE,
    occurred_at       TIMESTAMPTZ NOT NULL,
    thread_ref        VARCHAR(255),
    parent_event_id   UUID REFERENCES events(id) ON DELETE SET NULL,
    tags              TEXT[] NOT NULL DEFAULT '{}',
    summary           TEXT NOT NULL,
    raw_content       TEXT NOT NULL,
    raw_payload       JSONB NOT NULL DEFAULT '{}',
    embedding         VECTOR(2560),
    created_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_events_source_external_id UNIQUE (project_id, source_channel, external_event_id)
);

CREATE TABLE commitments (
    id                  UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    project_id          UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    source_event_id     UUID NOT NULL REFERENCES events(id) ON DELETE CASCADE,
    promised_by         UUID REFERENCES actors(id),
    promised_to         UUID REFERENCES actors(id),
    description         TEXT NOT NULL,
    due_date            TIMESTAMPTZ,
    status              VARCHAR(30) NOT NULL DEFAULT 'PENDING'
        CHECK (status IN ('PENDING', 'KEPT', 'BROKEN', 'DELAYED', 'CANCELLED')),
    resolution_event_id UUID REFERENCES events(id),
    review              JSONB, -- a person's check: {by, at, changed_at, history}; ingestion leaves checked rows alone
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE escalations (
    id                      UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    project_id              UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    status                  VARCHAR(30) NOT NULL DEFAULT 'OPEN'
        CHECK (status IN ('OPEN', 'INVESTIGATING', 'RESOLVED', 'CLOSED')),
    complaint_text          TEXT NOT NULL,
    applied_filters         JSONB,
    total_events_in_project INT,
    filtered_events_count   INT,
    investigation_report    JSONB,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TRIGGER trg_projects_updated_at BEFORE UPDATE ON projects
    FOR EACH ROW EXECUTE FUNCTION trigger_set_updated_at();
CREATE TRIGGER trg_events_updated_at BEFORE UPDATE ON events
    FOR EACH ROW EXECUTE FUNCTION trigger_set_updated_at();
CREATE TRIGGER trg_commitments_updated_at BEFORE UPDATE ON commitments
    FOR EACH ROW EXECUTE FUNCTION trigger_set_updated_at();
CREATE TRIGGER trg_escalations_updated_at BEFORE UPDATE ON escalations
    FOR EACH ROW EXECUTE FUNCTION trigger_set_updated_at();

CREATE INDEX idx_events_prefilter ON events (project_id, is_noise, occurred_at);
CREATE INDEX idx_events_type ON events (project_id, event_type) WHERE is_noise = FALSE;
CREATE INDEX idx_events_thread ON events (thread_ref);
CREATE INDEX idx_events_tags ON events USING GIN (tags);
CREATE INDEX idx_commitments_status_due ON commitments (project_id, status, due_date);

-- No vector index, on purpose: search is an exact cosine scan of one project's events. pgvector indexes `vector` only
-- up to 2,000 dimensions; the design's option past ~50k events is this (the query must then order by the same cast):
-- CREATE INDEX idx_events_embedding_clean_halfvec ON events
--     USING hnsw ((embedding::halfvec(2560)) halfvec_cosine_ops) WHERE is_noise = FALSE;
