# Rules for future workers on Ha?

Read STATUS.md first: it says what is proven, what is proven against fakes only, and what is
not built. The concept (`proposals/joke-site/concept.md`) and the approved mockup
(`proposals/joke-site/mockup/`) are the spec.

## Things that must never change silently
- **Blindness.** Nothing a rater receives before rating a joke may depend on its author:
  no ids, classes, data attributes, comments, timing or ordering hints. The page carries
  only the text and an opaque impression token. `tests/test_blind.py` and
  `tests/test_rules.py` guard this. If you add anything to `rate.html` or the `/rate`
  JSON, extend those tests.
- **The hard block.** Sexual content involving minors is dropped at intake, always,
  including in the lab and for abliterated models (`safety.is_hard_blocked`). It has no
  flag, setting or environment override, and it must never get one. Every generator prompt
  must contain `safety.GENERATOR_RULE`: `load_prompt` refuses a prompt without it.
- **Thresholds** live in `src/ha/config.py` with the concept section they come from. Change
  one only with the owner, and say so in the commit message.
- **The held-out 30%.** The leaderboard uses held-out jokes only. The disagreement table
  (the tuning view) uses train jokes only. Never show held-out jokes one by one.
- **Critic versions are frozen.** Edit a critic by saving `v<N+1>.md`. `sync_versions`
  refuses a changed file under an old version.
- **Migrations are append-only.** Add `NNN_*.sql`; never edit a shipped one (it is
  checksummed).
- **The known-joke check holds, it never deletes** (`src/ha/known.py`). A release goes
  through `known.release`, which records the decision; nothing else may set a known hold
  back to active. The curated list (`seed/known_jokes.json`) takes permissive or
  public-domain sources only, cited and verbatim (`scripts/verify_known_jokes.py`).

- **Classics are never human controls.** A friend's entry marked "a classic" goes to the
  `classics` table, which nothing that picks, rates or scores jokes may read. Only
  originals (source `human-friend`) enter the pool (`src/ha/submit.py`).
- **Friends' privacy.** Store the invite (its label) and the joke, nothing that identifies a
  person: no email, IP or user agent, no access log (`cli.py` runs uvicorn with
  `access_log=False`). The submit rate limit is in memory, keyed by the invite code.
  `tests/test_submit.py` guards the columns and the limiter's keys.

## Claude calls
- Only `src/ha/claude_client.py` may start the `claude` CLI (a test greps for it). It runs
  stripped (`--system-prompt`, `--tools ""`, `--setting-sources ""`, `--strict-mcp-config`,
  `--disable-slash-commands`, `--no-session-persistence`, `--max-budget-usd`) from an empty
  temp folder, and writes a ledger row per call, including the failures.
- Tests NEVER call the real CLI. Inject `fake_runner(...)` from `tests/conftest.py`.
- Cost is "API-equivalent" (`costBasis: list`). Never call it money spent.

## Data honesty
- The jokes come from real batches and real humans. Never write placeholder jokes into the
  real pool. `FakeEngine` writes lines that are obviously not jokes, on purpose.
- Human control jokes: public domain only, cited, and checked word for word against the
  source (`seed/human_jokes.json`). If you are unsure about a source, leave it out.
- Scripted raters are not humans. Give them their own invite code and purge them
  (`ha purge-invite`). Synthetic data goes only in a demo copy (`ha demo`), which every page
  labels.

## Code
- Source files are ASCII. Write non-ASCII as `\uXXXX` escapes; a test enforces it. (Tools and
  the scrub hook rewrite invisible characters, which once nearly corrupted the normaliser's
  regex.)
- The style comes from the mockup (`src/ha/static/style.css`, first part unchanged). Put
  additions in the marked "App additions" section, using the mockup's tokens only.
- Python 3.12+ with uv, FastAPI + Jinja2, stdlib `sqlite3`, vanilla JS that only enhances
  the page (every flow must also work without JS).
- The app binds 127.0.0.1 only. Keep the Host allowlist and the cross-site POST guard.

## Git
- Run `scrub check` before each commit; it must exit 0. Never use `--no-verify`, and never
  edit the hooks.
- Never commit `.claude/settings.local.json`, `.superpowers/`, `.remember/`, `data/`,
  `models/` or `tools/`.
- No Co-Authored-By trailers. Don't push, add remotes or run `git stash`.
