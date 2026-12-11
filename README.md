# Ha? - the blind joke test

People rate jokes blind, from 1 to 5. AI "critics" score the same jokes, and each critic is
graded by how well it predicts the people. Humans are the yardstick and the critics are
instruments. The concept and the approved design live outside this repo, in
`proposals/joke-site/` (not published; the code and docs here refer to it by that name).

![The rating page at 1280 px](docs/shots/real/rate-1280.png)

**Status:** an invite-only MVP, run for real on one Windows 10 PC (RTX 2080 Ti for the local
model). On 2026-12-11 no human ratings were in yet, so no critic has been graded. Details, with every
measurement: [STATUS.md](STATUS.md). Licence: MIT.

- `/`: rate (invite-only). Keys: `1`-`5`, `G` (didn't get it), `S` (skip).
- `/reveal`: after 20 ratings, "you laugh like a <critic>", and the authors are revealed.
- `/submit/<code>`: a friend sends their own jokes with the same invite link (originals go into
  the blind test as human jokes; classics they love go on a separate shelf).
- `/lab`: local only. Generator batches, critic runs, the leaderboard, the cost tracker, the
  disagreement table, the monoculture watch, and the review queue (`/lab/review`, with the
  known jokes held).

What works and what doesn't: see **STATUS.md**. Rules for anyone changing the code: see
**CLAUDE.md**.

## Setup (Windows first)

You need [uv](https://docs.astral.sh/uv/) and, for the lab's Claude calls, the `claude` CLI,
logged in.

```powershell
git clone https://github.com/lukas-motiejunas/ha-jokes.git
cd ha-jokes
uv sync                      # Python 3.13 venv + dependencies
uv run ha init               # database in data\ha.sqlite3, critics registered, 54 seed jokes loaded
uv run ha invite "Egle"      # prints an invite link (one per friend: they rate AND submit jokes)
uv run ha serve              # http://127.0.0.1:8772 (loopback only)
```

Open the invite link, press "I'm in", and rate.

Linux: the same commands. The app uses only `pathlib` paths and stdlib `sqlite3`.

## Lab commands (each one is also a button in /lab)

```powershell
uv run ha gen claude:sonnet --count 20     # a Claude generator batch (real calls, recorded cost)
uv run ha gen llama:qwen-abliterated --count 20   # a local batch on the GPU (llama-server, started and stopped)
uv run ha critic --limit 25                # every critic version scores up to 25 unscored jokes
uv run ha critic --slug grumpy-uncle       # one critic only
uv run ha stats                            # a text summary
uv run ha purge-invite CODE                # delete the raters who joined via CODE (e.g. test bots)
uv run ha known-check                      # the known-joke check over the whole pool, local layer only (free)
uv run ha known-check --claude             # ... plus one real haiku call per batch (recorded cost)
uv run ha known-release 80 --note "original"   # release a joke held as known; the decision is recorded
uv run python scripts/verify_known_jokes.py    # re-check the curated stock list word for word (network)
```

## Friends' jokes

Make one invite per friend (the lab's **Friends' jokes** panel, or `ha invite LABEL`). The
link opens the rating gate, which leads to their submit page, `/submit/<code>`: one joke per
entry, a note that it must be their own, and "Was this yours or a classic?". Originals go
through the normal intake (minors filter, dedup, denylist, the known-joke check) as source
`human-friend`; a held one shows the friend why. Classics go on their own shelf and never
count as human jokes. Up to 10 entries per link per hour. We store the label and the jokes:
no email, no IP address (the server's access log is off). Revoke a link in the lab or with
`ha revoke CODE`. The Claude layer of the known-joke check runs on friends' originals only
from the lab's "Check with Claude" button.

## The known-joke check

Generators sometimes hand back jokes the world already has (the local Qwen's B-003 had 9
stock puns in 20: "impasta", "outstanding in his field"...). Every joke from every source is
checked at intake, in two layers (`src/ha/known.py`):

- **Local, free:** a fuzzy word match against the whole pool and against 86 classic puns
  (`seed/known_jokes.json`, from an MIT-licensed list, pinned and verified word for word),
  plus punchline keyword rules for those classics. A rule needs all its parts, so an
  original joke that only mentions "pasta" is not flagged.
- **Claude:** one stripped haiku call per batch: "is this a well-known existing joke?"

A flagged joke is **held, never deleted**: raters don't get it, and `/lab/review` lists it
under "Known jokes held" with every reason. "It's original: release" puts it back and
records the decision. The human public-domain controls are checked but never held (they
are old jokes on purpose). The thresholds are in `src/ha/config.py`; the numbers behind
them are in STATUS.md.

Every Claude call goes through `src/ha/claude_client.py`: a stripped `claude -p` run from an
empty temp folder. Each call writes one ledger row with the CLI's `total_cost_usd` and
usage, plus the raw JSON. The $ is **API-equivalent at list price**: on a subscription it
spends plan limits, not money.

Local generation runs llama.cpp's `llama-server` (build b13146) with an abliterated
Qwen3-8B Q6_K on the GPU, one server per batch, stopped by its PID afterwards. The binary
and the model live OUTSIDE this repo, in `..\ha-runtime` by default (`HA_RUNTIME_DIR`
moves it). What to download, with sizes and SHA256: `docs/model-download.md`. The stock
Qwen3-8B (the comparison model) is not downloaded yet.

## Critics

These are instruction files in `critics/<slug>/v<N>.md` (see `critics/README.md`). A version is
frozen once it is registered: to change a critic, save a new `v<N+1>.md`.

## Tests

```powershell
uv run pytest
```

The tests never call the real Claude CLI. `tests/conftest.py` sets `HA_FORBID_REAL_CLAUDE`,
and the client refuses to spawn the CLI while it is set.

End-to-end scripts (they drive the installed Microsoft Edge through Playwright; no browser
download needed):

```powershell
uv run ha invite "e2e script, NOT human" --code e2e-script
uv run --group e2e python scripts/e2e_rate.py                      # rates 20 through the UI
uv run --group e2e python scripts/shots.py http://127.0.0.1:8772 docs/shots/real
uv run ha purge-invite e2e-script                                  # before real raters arrive
uv run --group e2e python scripts/e2e_local_batch.py               # a REAL local batch via the lab's button,
                                                                   # with a shot of the "GPU busy" banner
uv run --group e2e python scripts/e2e_submit.py BASE_URL OUT_DIR   # the friends' submit flow and its shots;
                                                                   # ONLY against a demo copy (it writes samples)
```

A demo copy with **synthetic** raters, for layout checks only (the pages label it):
`uv run ha demo data/demo.sqlite3 --synthetic-critics`, then serve it with
`$env:HA_DB='data/demo.sqlite3'; uv run ha serve --port 8773`.

## Licence

The code is MIT: see [LICENSE](LICENSE). The data that ships with it keeps its own terms:

- `seed/known_jokes.json` holds verbatim entries from
  [official_joke_api](https://github.com/15Dkatz/official_joke_api) by David Katz, MIT; its
  licence is in `seed/known_jokes_LICENCE.txt`.
- `seed/human_jokes.json` holds public-domain jokes from Project Gutenberg texts whose
  authors died before 1955 (sources listed in the file).

No model weights or binaries are in this repository. `docs/model-download.md` says what to
download (llama.cpp, MIT; a Qwen3-8B GGUF). Check each model's own licence on its model
card before you download it.
