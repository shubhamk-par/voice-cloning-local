-- Qwen3-TTS MCP schema for voice-cloning-local

CREATE EXTENSION IF NOT EXISTS "pgcrypto";

CREATE TABLE IF NOT EXISTS voices (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name TEXT NOT NULL UNIQUE,
    ref_audio BYTEA NOT NULL,
    ref_text TEXT NOT NULL,
    authorized BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS generations (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    voice_id UUID NOT NULL REFERENCES voices(id) ON DELETE RESTRICT,
    kind TEXT NOT NULL CHECK (kind IN ('humanized', 'plain')),
    status TEXT NOT NULL DEFAULT 'queued'
        CHECK (status IN ('queued', 'running', 'completed', 'failed')),
    segments JSONB NOT NULL,
    language TEXT NOT NULL DEFAULT 'Auto',
    output_audio BYTEA,
    output_filename TEXT,
    error TEXT,
    progress REAL NOT NULL DEFAULT 0,
    drive_file_id TEXT,
    drive_web_link TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_generations_status_created
    ON generations (status, created_at);

CREATE INDEX IF NOT EXISTS idx_voices_authorized
    ON voices (authorized);
