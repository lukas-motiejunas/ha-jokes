-- 002: the known-joke check (src/ha/known.py). Append-only, like 001.
--
-- A joke the check flags is never deleted. It is HELD with hold_reason 'known': kept out of
-- rating, listed in the lab with the reason, and a person can release it.

-- Why a 'held' joke is held. NULL on rows from before this migration: those were all held
-- by the denylist, so they are backfilled as 'denylist'.
ALTER TABLE jokes ADD COLUMN hold_reason TEXT CHECK (hold_reason IN ('denylist', 'known'));
UPDATE jokes SET hold_reason = 'denylist' WHERE status = 'held';

-- How many of a batch's jokes the check held. Contract (tested):
--   made = kept + duplicates + over_length + held + known + dropped_hard
-- so a hold by the check moves a joke from kept to known, at intake or in a later scan.
ALTER TABLE batches ADD COLUMN known INTEGER NOT NULL DEFAULT 0;

-- What each layer matched. Local layers write a row only when they match; the Claude layer
-- writes a row for every joke it calls known, whatever its confidence (the hold uses
-- config.KNOWN_CLAUDE_MIN_CONFIDENCE, so a threshold change can be judged from the rows).
CREATE TABLE known_matches (
    id          INTEGER PRIMARY KEY,
    joke_id     INTEGER NOT NULL REFERENCES jokes(id),
    layer       TEXT NOT NULL CHECK (layer IN ('pool', 'stock', 'keyword', 'claude')),
    matched     TEXT NOT NULL,   -- 'joke 42', 'ojapi-202', or Claude's short name for the joke
    score       REAL,            -- similarity (pool, stock) or Claude's confidence; NULL for keyword
    detail      TEXT,            -- the text it matched, or the rule
    llm_call_id INTEGER REFERENCES llm_calls(id),
    created_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    UNIQUE (joke_id, layer, matched)
);
CREATE INDEX known_matches_joke ON known_matches(joke_id);

-- A person's decision on a held known joke. Only 'released' exists ("it's actually
-- original"); a released joke is never held by the check again.
CREATE TABLE known_decisions (
    id         INTEGER PRIMARY KEY,
    joke_id    INTEGER NOT NULL REFERENCES jokes(id),
    decision   TEXT NOT NULL CHECK (decision IN ('released')),
    note       TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
