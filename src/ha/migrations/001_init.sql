-- 001: the whole MVP schema. Migrations are append-only: never edit a shipped file,
-- add 002_*.sql instead (db.migrate refuses a changed checksum).

CREATE TABLE meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

-- Who wrote a joke. kind drives the self-preference metric; label is what the reveal and
-- the lab show. Raters NEVER see this before they have rated the joke.
CREATE TABLE sources (
    id    INTEGER PRIMARY KEY,
    kind  TEXT NOT NULL CHECK (kind IN ('human', 'claude', 'local')),
    name  TEXT NOT NULL UNIQUE,      -- e.g. 'human-pd', 'claude-haiku', 'qwen-abliterated'
    label TEXT NOT NULL              -- e.g. 'human, public domain', 'qwen, uncensored'
);

CREATE TABLE batches (
    id             INTEGER PRIMARY KEY,
    source_id      INTEGER NOT NULL REFERENCES sources(id),
    engine         TEXT NOT NULL,     -- engine name, e.g. 'claude:haiku', 'llama:qwen-abl-q6k'
    prompt_version TEXT,              -- e.g. 'generator/v1'
    requested      INTEGER NOT NULL DEFAULT 0,
    made           INTEGER NOT NULL DEFAULT 0,
    kept           INTEGER NOT NULL DEFAULT 0,
    duplicates     INTEGER NOT NULL DEFAULT 0,
    over_length    INTEGER NOT NULL DEFAULT 0,
    held           INTEGER NOT NULL DEFAULT 0,
    dropped_hard   INTEGER NOT NULL DEFAULT 0,  -- minors-sexual hard block: a count, never text
    tok_per_s      REAL,
    status         TEXT NOT NULL DEFAULT 'queued'
                   CHECK (status IN ('queued', 'running', 'done', 'failed')),
    error          TEXT,
    created_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    finished_at    TEXT
);

CREATE TABLE jokes (
    id         INTEGER PRIMARY KEY,
    batch_id   INTEGER REFERENCES batches(id),
    source_id  INTEGER NOT NULL REFERENCES sources(id),
    text       TEXT NOT NULL,          -- already normalised (normalise.py)
    norm_key   TEXT NOT NULL UNIQUE,   -- dedup key
    status     TEXT NOT NULL DEFAULT 'active'
               CHECK (status IN ('active', 'held', 'hidden', 'removed', 'lab_only')),
    split      TEXT NOT NULL CHECK (split IN ('train', 'holdout')),
    source_ref TEXT,                   -- citation for human jokes
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX jokes_status ON jokes(status);

CREATE TABLE invites (
    code       TEXT PRIMARY KEY,
    label      TEXT NOT NULL,
    revoked    INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE TABLE raters (
    id          TEXT PRIMARY KEY,      -- random, lives in the cookie
    invite_code TEXT REFERENCES invites(code),
    created_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

-- One joke shown to one rater. The page carries only the random token, never the joke id:
-- ids are sequential per batch, so an id would leak the author.
CREATE TABLE impressions (
    token       TEXT PRIMARY KEY,
    rater_id    TEXT NOT NULL REFERENCES raters(id),
    joke_id     INTEGER NOT NULL REFERENCES jokes(id),
    created_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    answered_at TEXT
);
CREATE INDEX impressions_open ON impressions(rater_id, answered_at);

CREATE TABLE ratings (
    id         INTEGER PRIMARY KEY,
    rater_id   TEXT NOT NULL REFERENCES raters(id),
    joke_id    INTEGER NOT NULL REFERENCES jokes(id),
    outcome    TEXT NOT NULL CHECK (outcome IN ('score', 'didnt_get', 'skip')),
    score      INTEGER CHECK (score BETWEEN 1 AND 5),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    UNIQUE (rater_id, joke_id),
    CHECK ((outcome = 'score') = (score IS NOT NULL))
);
CREATE INDEX ratings_joke ON ratings(joke_id);

CREATE TABLE reports (
    id         INTEGER PRIMARY KEY,
    rater_id   TEXT NOT NULL REFERENCES raters(id),
    joke_id    INTEGER NOT NULL REFERENCES jokes(id),
    reason     TEXT NOT NULL CHECK (reason IN ('hate', 'harassment', 'minors', 'other')),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    resolved   TEXT CHECK (resolved IN ('approved', 'removed')),
    UNIQUE (rater_id, joke_id)
);

-- Critic instructions are versioned files (critics/<slug>/v<N>.md). A version is
-- immutable: sha256 pins the text, and a changed file under an old version is refused.
CREATE TABLE critic_versions (
    id           INTEGER PRIMARY KEY,
    slug         TEXT NOT NULL,
    version      INTEGER NOT NULL,
    name         TEXT NOT NULL,
    model        TEXT NOT NULL,
    tagline      TEXT NOT NULL,
    sha256       TEXT NOT NULL,
    instructions TEXT NOT NULL,
    created_at   TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    UNIQUE (slug, version)
);

CREATE TABLE critic_runs (
    id                INTEGER PRIMARY KEY,
    critic_version_id INTEGER NOT NULL REFERENCES critic_versions(id),
    status            TEXT NOT NULL DEFAULT 'running'
                      CHECK (status IN ('running', 'done', 'failed')),
    jokes_requested   INTEGER NOT NULL DEFAULT 0,
    jokes_scored      INTEGER NOT NULL DEFAULT 0,
    error             TEXT,
    created_at        TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    finished_at       TEXT
);

CREATE TABLE critic_scores (
    id                INTEGER PRIMARY KEY,
    critic_version_id INTEGER NOT NULL REFERENCES critic_versions(id),
    joke_id           INTEGER NOT NULL REFERENCES jokes(id),
    run_id            INTEGER REFERENCES critic_runs(id),
    llm_call_id       INTEGER REFERENCES llm_calls(id),
    score             INTEGER NOT NULL CHECK (score BETWEEN 1 AND 5),
    reason            TEXT,
    topic             TEXT,
    created_at        TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    UNIQUE (critic_version_id, joke_id)
);

-- The cost ledger: one row per Claude CLI call, raw JSON kept so unmapped fields survive.
CREATE TABLE llm_calls (
    id                  INTEGER PRIMARY KEY,
    created_at          TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    purpose             TEXT NOT NULL,        -- 'critic' | 'generate' | 'smoke'
    detail              TEXT,                 -- e.g. 'critic grumpy-uncle v1 . 25 jokes'
    critic_version_id   INTEGER REFERENCES critic_versions(id),
    batch_id            INTEGER REFERENCES batches(id),
    n_items             INTEGER,
    model               TEXT,                 -- the modelUsage key, e.g. 'claude-haiku-5-5'
    input_tokens        INTEGER,
    output_tokens       INTEGER,
    thinking_tokens     INTEGER,
    cache_create_tokens INTEGER,
    cache_read_tokens   INTEGER,
    total_cost_usd      REAL,
    cost_basis          TEXT,                 -- 'list' = API-equivalent, not money charged
    duration_ms         INTEGER,
    session_id          TEXT,
    is_error            INTEGER NOT NULL DEFAULT 0,
    subtype             TEXT,
    exit_code           INTEGER,
    stderr              TEXT,
    raw_json            TEXT
);

-- The single GPU slot. A row with status 'running' IS the lock.
CREATE TABLE gpu_jobs (
    id         INTEGER PRIMARY KEY,
    batch_id   INTEGER REFERENCES batches(id),
    engine     TEXT NOT NULL,
    pid        INTEGER,
    status     TEXT NOT NULL CHECK (status IN ('running', 'done', 'failed')),
    progress   INTEGER NOT NULL DEFAULT 0,
    target     INTEGER NOT NULL DEFAULT 0,
    note       TEXT,
    started_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    ended_at   TEXT
);
CREATE UNIQUE INDEX gpu_one_running ON gpu_jobs(status) WHERE status = 'running';
