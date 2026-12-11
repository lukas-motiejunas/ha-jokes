# STATUS: Ha? MVP (2026-12-11)

Labels: **PROVEN** means run for real on this PC (Windows 10, RTX 2080 Ti). **FAKES ONLY**
means tested against a fake, never run for real. **NOT BUILT** means not built.

## Proven (real runs)

| What | Evidence |
|---|---|
| Test suite | `uv run pytest`: **78 passed** (about 4 s) |
| `--json-schema` and `--max-budget-usd` exist in `claude --help` (2.1.345); schema output arrives as `structured_output` | a 1-joke probe call, kept as `tests/fixtures/claude_probe_raw.json` |
| Claude **generator** batch through the app | `ha gen claude:sonnet --count 20` gave B-002: 20 made, 20 kept, **$0.013998** API-equivalent, 10.0 s, 1,491 cache-write + 803 output tokens |
| Claude **critic** pass, 4 critic versions x 25 jokes, one call each | Baseline v1 (haiku) **$0.0012969**; Grumpy Uncle v1 (haiku) **$0.0018887**; Open Mic Host v1 (sonnet) **$0.0253160**; Tough Room v1 (opus) **$0.0480080**. 100/100 jokes scored, 0 flagged, 46 s in total |
| Cost ledger | 5 rows, each with the raw JSON. Ledger total **$0.0905076**. With the hand-run probe (**$0.0003496**, run before the ledger existed), the measured total of all Claude calls in this build's checks is **$0.0908572** |
| Rate 20 jokes through the UI | `scripts/e2e_rate.py` drove headless Edge with the keyboard: G and S did not advance the count, scores 1 to 19 advanced it, and the 20th redirected to `/reveal`. The source balance in the 20 was 10 human / 10 Claude |
| Reveal with real critic scores | "You laugh like a **Tough Room**" (rho 0.19 with 20 pairs; least alike: Baseline, rho 0.03). The crowd card says "too early" because there is no other rater |
| Same-origin POSTs from a real browser, on another port (8773) | a Playwright run: the JS rate swap and the report dialog both worked |
| Screenshots at 1280 and 390 | `docs/shots/real/{rate,reveal,lab}-{1280,390}.png` (the real database) and `docs/shots/demo/...` (a demo copy with **synthetic** raters and critic scores, to check the filled layouts). 390 px is a true layout: Playwright viewport emulation, `innerWidth == 390` asserted |

Per 100 jokes (from the real critic pass): haiku about $0.005-0.008, sonnet about $0.10, opus about $0.19.
The concept *estimated* $0.002-0.006 per 25-joke haiku call; the measurement is $0.0013-0.0019.
This is one call per critic, so treat it as a single sample, not a distribution.

**Not a finding yet.** In the real critic pass, the haiku critics scored the Claude jokes
higher than the 1865-era human jokes (Baseline 3.67 vs 2.92). Sonnet and opus did the
opposite (about 2.9 vs 3.4). That is about 12 jokes per cell, with no human ground truth (0
jokes have 8 ratings), so it means nothing until raters arrive.

## Fakes only (built, tested, never run for real)

- **Local generator (`LlamaServerEngine`).** The start / health-check / generate / stop-by-PID
  lifecycle, the GPU lock, the low-VRAM refusal and tok/s recording are tested against
  `tests/fixtures/fake_llama_server.py`. The test checks that the server process is dead
  after the batch. Not verified against the real `llama-server`: its flags, the
  `response_format: json_schema` support, and `chat_template_kwargs.enable_thinking`. No
  model or binary has been downloaded (see `docs/model-download.md`, which has UNVERIFIED
  repository names and still needs owner approval).
- The **GPU-busy banner** and the **Stop batch** button: rendered only in theory. No real GPU
  job has run, so the busy state has not been screenshotted.
- **The lab buttons** (Run critics, Run batch): tested end to end with a fake Claude runner
  (`test_lab_buttons_run_jobs`). The real calls were made through the CLI commands, which use
  the same functions.
- **The critic `flag_minor` purge**, the auto-hide after 2 reports, the review queue
  approve/remove: unit and web tests only.

## Not built (in the concept, deliberately left for later or not done)

- **Duel mode** (shown as "Duel soon", disabled, as the brief asked).
- The **per-rater z-score toggle** (concept 3.2). Only raw scores are used.
- **Divisiveness per joke** (SD, share of 1s and 5s) and the **"didn't get it" rate** in the lab.
  Both are counted (`JokeStat.didnt`, `scores`) but not displayed.
- A **bootstrap CI for joke means** (the normal approximation is used, as the concept allows
  for the PoC).
- "Remove **and ban the source prompt**" in the review queue. Invite-group reporting in the lab.
- The scale-time **pre-filter audit** of rejects. It is "later" in the concept anyway.

## Known limitations (read before inviting raters)

1. **The real database holds 20 ratings from a SCRIPT, not a human** (invite `e2e-script`,
   with scores from a hash of the joke text). Run `uv run ha purge-invite e2e-script`
   before inviting people.
2. **The human controls sound old.** They are 54 public-domain jokes from 1739-1910 books
   (Twain, Bierce, Jerome, Lemon's Jest Book, Joe Miller). The normaliser removes the
   typographic tells (`--`, ALL-CAPS openings, `BORE, n.`), but not words like "prestidigitator".
   That is an authorship tell, and a confound for "humans vs Claude". The concept's own
   suggestion (Q5) stands: jokes written by the owners and friends are the better control.
   Add them as source `human-owner`.
3. The hard minors filter is a keyword co-occurrence rule (it folds invisible and look-alike
   characters). It is tuned to catch too much rather than too little; an ML classifier is
   "later". The denylist is a short starter list.
4. **The leaderboard withholds rho below 10 graded held-out jokes** (`LEADERBOARD_MIN_PAIRS`,
   ASSUMED). The human ceiling is split-half without the Spearman-Brown correction, so it is
   conservative, and a critic can show more than 100% of it (the demo shows 110%).
5. The ledger rows from the first real run show the details as `critic tough-room v1 . 25 jokes`.
   The code now writes `critic Tough Room v1 · 25 jokes`. The old rows were left as they are (data).

## Decisions marked ASSUMED (nobody could be asked during the build)

1. **Progress counts 1-5 scores only.** "Didn't get it", Skip and Report are recorded and never show that joke again, but they don't advance "Joke N of 20" (the mockup advanced on every action). The reveal needs scores to correlate.
2. **One "minors" report hides a joke for everyone at once.** Other reasons wait for 2 reporters.
3. **Self-preference is a difference:** the mean signed error on Claude jokes minus the mean signed error on all other jokes. A critic that is merely generous everywhere scores 0. The lab note says so.
4. **The leaderboard needs 10 graded held-out jokes before it shows rho** (`LEADERBOARD_MIN_PAIRS`).
5. **The real critic pass ran all 4 critic versions on the same 25 jokes** (4 calls: 2 haiku, 1 sonnet, 1 opus), not one critic. The reveal needs at least 2 critics to name a closest and a least-alike critic.
6. **Topic tags come from the critic calls themselves** (a `topic` field in the critic schema; per joke, the most common tag across critics). There is no separate tagging pass.
7. **The disagreement table shows train-split jokes only**, so the person tuning never reads held-out jokes.
8. **The 390 px screenshots use Playwright's viewport emulation on the installed Edge**, not the iframe frame page. The iframe trick exists because Edge's window has a minimum width; emulation has no minimum (`innerWidth == 390` is asserted).
9. **Joining needs an invite link** (`/join/<code>`), with the content note on that screen. Without a cookie, `/` shows an "invite-only" stage.
10. **Long jokes (over 160 characters) get smaller type** on the rate page. The text's length is visible anyway, so this adds no authorship tell.
11. **The normaliser also removes old-book typography** (`--`, ALL-CAPS openings, `WORD, n.`). `seed/human_jokes.json` stays verbatim; only the stored, displayed text is normalised.
12. **The header tag reads "Invite-only preview"** where the mockup has "Mockup · sample jokes". In a demo copy it reads "Demo · synthetic data".
13. **`docs/model-download.md` names candidates without checking Hugging Face or GitHub**, because the network fence did not list them.
14. **Python 3.13 is pinned** (`.python-version`), which meets the 3.12+ requirement.
15. **The "Run batch" form adds a generator select and a count field**: the button has to know what to run.
16. **The reveal's "joke by joke" shows your 5 favourites and your 3 least favourites.**
17. **A critic run scores the most-rated unscored jokes first**, because those are the ones that grade.
