-- Additive migration. Retain uploads and playlists for reconciliation.
ALTER TABLE volleyball_uploader.playlists DROP CONSTRAINT IF EXISTS playlists_title_key;
CREATE UNIQUE INDEX playlists_remote_id ON volleyball_uploader.playlists(playlist_id);

CREATE TABLE volleyball_uploader.events (
    id BIGSERIAL PRIMARY KEY,
    channel TEXT NOT NULL,
    folder TEXT NOT NULL,
    title TEXT NOT NULL,
    privacy TEXT NOT NULL CHECK (privacy IN ('private','public','unlisted')),
    playlist_fk INTEGER UNIQUE REFERENCES volleyball_uploader.playlists(id),
    state TEXT NOT NULL DEFAULT 'pending' CHECK (state IN ('pending','processing','complete','needs_review')),
    generation BIGINT NOT NULL DEFAULT 0,
    manifest TEXT,
    UNIQUE(channel, folder)
);

CREATE TABLE volleyball_uploader.recordings (
    id BIGSERIAL PRIMARY KEY,
    event_id BIGINT NOT NULL REFERENCES volleyball_uploader.events(id),
    filename TEXT NOT NULL,
    size BIGINT NOT NULL CHECK(size>0),
    mtime_ns BIGINT NOT NULL,
    digest TEXT NOT NULL,
    title TEXT NOT NULL,
    ordinal INTEGER NOT NULL,
    video_id TEXT UNIQUE,
    processing TEXT NOT NULL DEFAULT 'pending',
    UNIQUE(event_id,filename)
);
CREATE INDEX recordings_digest ON volleyball_uploader.recordings(digest);

CREATE TABLE volleyball_uploader.upload_attempts (
    id BIGSERIAL PRIMARY KEY,
    recording_id BIGINT NOT NULL REFERENCES volleyball_uploader.recordings(id),
    legacy_id INTEGER UNIQUE REFERENCES volleyball_uploader.uploads(id),
    state TEXT NOT NULL CHECK(state IN ('active','confirmed','retryable','needs_review','failed')),
    generation BIGINT NOT NULL,
    started TIMESTAMPTZ,
    heartbeat TIMESTAMPTZ,
    lease_until TIMESTAMPTZ,
    finished TIMESTAMPTZ,
    error TEXT,
    session_ref TEXT,
    acknowledged BIGINT NOT NULL DEFAULT 0
);
CREATE UNIQUE INDEX one_active_upload ON volleyball_uploader.upload_attempts(recording_id)
    WHERE state='active';

CREATE TABLE volleyball_uploader.playlist_items (
    playlist_fk INTEGER NOT NULL REFERENCES volleyball_uploader.playlists(id),
    recording_id BIGINT NOT NULL REFERENCES volleyball_uploader.recordings(id),
    ordinal INTEGER NOT NULL,
    remote_id TEXT UNIQUE NOT NULL,
    verified TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY(playlist_fk,recording_id)
);

CREATE TABLE volleyball_uploader.operations (
    event_id BIGINT NOT NULL REFERENCES volleyball_uploader.events(id),
    action TEXT NOT NULL CHECK(action IN ('create','upload','insert','move')),
    target TEXT NOT NULL,
    generation BIGINT NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('in_progress','confirmed','retryable','needs_review')),
    remote_id TEXT,
    error TEXT,
    updated TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY(event_id,action,target)
);
