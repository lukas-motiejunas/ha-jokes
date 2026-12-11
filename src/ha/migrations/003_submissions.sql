-- 003: friends submit their own jokes (/submit/<invite code>, src/ha/submit.py).
-- Append-only, like 001 and 002.
--
-- PRIVACY CONTRACT (tested in tests/test_submit.py): we keep the invite (its label says
-- who it is for) and the joke. No email, no IP address, no user agent, no account. The rate
-- limit's window lives in memory only and is keyed by the invite code.

-- A friend's classic ("someone else wrote it, I just love it"). Its own table, on purpose:
-- nothing that picks jokes for raters or computes a number reads it, so a classic can
-- never become a human control by accident. It still feeds the known-joke check's local
-- layer, so a joke filed here as a classic is held if it later arrives as an original.
CREATE TABLE classics (
    id         INTEGER PRIMARY KEY,
    text       TEXT NOT NULL,          -- normalised (normalise.py)
    norm_key   TEXT NOT NULL UNIQUE,   -- dedup key
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

-- One row per submission that reached intake, whatever happened to it. A dropped one
-- (the minors hard block) or a duplicate keeps no text: joke_id and classic_id are NULL.
-- outcome is what intake did at the time; the joke's CURRENT state is in jokes.status.
CREATE TABLE submissions (
    id                INTEGER PRIMARY KEY,
    invite_code       TEXT NOT NULL REFERENCES invites(code),
    claim             TEXT NOT NULL CHECK (claim IN ('mine', 'classic')),
    outcome           TEXT NOT NULL CHECK (outcome IN (
                          'active', 'held_known', 'held_denylist', 'duplicate', 'blocked',
                          'classic', 'classic_duplicate')),
    joke_id           INTEGER REFERENCES jokes(id),
    classic_id        INTEGER REFERENCES classics(id),
    -- when the known-joke check's Claude layer looked at this joke (lab button); NULL = not yet
    claude_checked_at TEXT,
    created_at        TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    CHECK ((claim = 'mine') OR (joke_id IS NULL))
);
CREATE INDEX submissions_invite ON submissions(invite_code);
CREATE INDEX submissions_joke ON submissions(joke_id);
