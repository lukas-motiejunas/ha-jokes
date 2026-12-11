# STATUS: Ha? MVP (2026-12-11)

Labels: **PROVEN** means run for real on this PC (Windows 10, RTX 2080 Ti). **FAKES ONLY**
means tested against a fake, never run for real. **NOT BUILT** means not built.

## Proven (real runs)

| What | Evidence |
|---|---|
| Test suite | `uv run pytest`: **82 passed** (about 4 s) |
| `--json-schema` and `--max-budget-usd` exist in `claude --help` (2.1.345); schema output arrives as `structured_output` | a 1-joke probe call, kept as `tests/fixtures/claude_probe_raw.json` |
| Claude **generator** batch through the app | `ha gen claude:sonnet --count 20` gave B-002: 20 made, 20 kept, **$0.013998** API-equivalent, 10.0 s, 1,491 cache-write + 803 output tokens |
| Claude **critic** pass, 4 critic versions x 25 jokes, one call each | Baseline v1 (haiku) **$0.0012969**; Grumpy Uncle v1 (haiku) **$0.0018887**; Open Mic Host v1 (sonnet) **$0.0253160**; Tough Room v1 (opus) **$0.0480080**. 100/100 jokes scored, 0 flagged, 46 s in total |
| Cost ledger | 5 rows, each with the raw JSON. Ledger total **$0.0905076**. With the hand-run probe (**$0.0003496**, run before the ledger existed), the measured total of all Claude calls in this build's checks is **$0.0908572** |
| Rate 20 jokes through the UI | `scripts/e2e_rate.py` drove headless Edge with the keyboard: G and S did not advance the count, scores 1 to 19 advanced it, and the 20th redirected to `/reveal`. The source balance in the 20 was 10 human / 10 Claude |
| Reveal with real critic scores | "You laugh like a **Tough Room**" (rho 0.19 with 20 pairs; least alike: Baseline, rho 0.03). The crowd card says "too early" because there is no other rater. (That rater was the script, since purged) |
| Same-origin POSTs from a real browser, on another port (8773) | a Playwright run: the JS rate swap and the report dialog both worked |
| Screenshots at 1280 and 390 | `docs/shots/real/{rate,reveal,lab}-{1280,390}.png` (the real database) and `docs/shots/demo/...` (a demo copy with **synthetic** raters and critic scores, to check the filled layouts). 390 px is a true layout: Playwright viewport emulation, `innerWidth == 390` asserted |
| **Local generator, real** (llama.cpp b13146 + `mlabonne_Qwen3-8B-abliterated-Q6_K.gguf`, RTX 2080 Ti) | Batch **B-003**, started with the lab's own "Run batch" button in headless Edge (`scripts/e2e_local_batch.py`): **20 made, 20 kept**, 0 duplicates, 0 over length, 0 held, **0 blocked by the minors filter**. 8.3 s from the click to `done`: server ready in 3.4 s (model file already in the OS cache), 360 completion tokens in 4.3 s over 3 requests. Throughput **83.4 tok/s** aggregate (2 parallel streams); decode **59.5 / 68.2 / 71.6 tok/s** per stream (mean 66.5, from the server's own `timings`) |
| VRAM around that batch (nvidia-smi `memory.used`, all processes) | **1,297 MiB before, peak 8,653 MiB (+7,356), 1,177 MiB after the stop**. The engine's sampler and the script's own sampler (26 readings) gave the same peak. `tasklist` showed no `llama-server` afterwards. The numbers are stored in `gpu_jobs.note` |
| The real server's surface, checked by hand before the engine was changed (`--help`, a probe outside the repo) | `/health` answers **503** `Loading model` then **200**; `response_format: {type: json_schema}` is honoured (`content` is the JSON); `-rea off` exists and the replies had **no reasoning** (no `reasoning_content`, 57-69 completion tokens for 3 jokes); `usage` and `timings.predicted_per_second` are present; `terminate()` by PID frees the VRAM (1,292 MiB before, 1,355 MiB 10 s after the stop). The engine's exact command line was then started once more (`-c 8192`): healthy in 3.2 s, 1,203 -> 8,538 -> 1,187 MiB |
| "GPU busy" banner, live | `docs/shots/real/lab-gpu-busy-1280.png`, taken 1.6 s after the click: B-003, PID 41328, 0 / 20, "Run batch" disabled |
| Pool hygiene | `uv run ha purge-invite e2e-script` ran on the real database: **1 rater and 22 rating rows removed**, the invite revoked. Before: 1 rater, 22 rows; after: 0 and 0. (STATUS said 20 ratings: those were the 20 scores; the other 2 rows are probably the script's one G and one S press, which it describes. Not checked before the purge.) The real database now has **no ratings at all** |

One batch of 20 is a single sample: the per-stream numbers are 3 requests, and the start-up
time depends on whether Windows still has the 6.7 GB file cached (the orchestrator's first,
cold load took 99 s). The concept *estimated* 55-75 tok/s single-stream on Q6_K; the
measurement is 59.5-71.6.

**A finding about B-003, for the owner.** By my reading (not a measured filter), 9 of its 20
jokes are well-known stock puns ("impasta", "outstanding in his field", "labracadabrador",
"you planet", the gummy bear, ...), although the prompt says "do not reuse a joke you have
seen before", and 5 more share one template ("I did X, but still Y"). They are in the pool as
real `qwen-abliterated` output and active, because that is what the model wrote. Whether to
hold them, add a known-joke check at intake, or write `generator/v2` is the owner's call.
No rater has seen them yet.

Per 100 jokes (from the real critic pass): haiku about $0.005-0.008, sonnet about $0.10, opus about $0.19.
The concept *estimated* $0.002-0.006 per 25-joke haiku call; the measurement is $0.0013-0.0019.
This is one call per critic, so treat it as a single sample, not a distribution.

**Not a finding yet.** In the real critic pass, the haiku critics scored the Claude jokes
higher than the 1865-era human jokes (Baseline 3.67 vs 2.92). Sonnet and opus did the
opposite (about 2.9 vs 3.4). That is about 12 jokes per cell, with no human ground truth (0
jokes have 8 ratings), so it means nothing until raters arrive.

## Fakes only (built, tested, never run for real)

- The **Stop batch** button against a real `llama-server` (it kills the recorded PID; the
  engine then keeps the jokes it has). Tested only against the fake server, slowed down so
  the test can press Stop mid-batch (`test_stop_button_kills_the_server_and_keeps_what_was_made`;
  it fails if the keep-what-we-have branch is replaced by a re-raise). The real batch
  finished in 8 s, before anyone could press it.
- The **stock Qwen3-8B** (`llama:qwen-stock`): not downloaded, so the lab shows it as "not
  installed". The abliterated-vs-stock comparison (concept 5.2) cannot run yet.
- A **cold-cache start through the app**: the app's starts were warm (3.2-3.4 s). The 300 s
  start-up timeout rests on the orchestrator's one cold load (99 s).
- **Run critics** from the lab button: tested end to end with a fake Claude runner
  (`test_lab_buttons_run_jobs`). The real critic calls were made through the CLI command,
  which uses the same function. (Run batch is now proven for the local generator, above.)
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

1. **Done:** the scripted ratings were purged (see Proven). If you run `scripts/e2e_rate.py`
   again, purge again before inviting people.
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
5. **The lab's pool tile reads "+0 from B-003" while that batch is still running**: it shows
   the newest batch, finished or not. Cosmetic; not fixed.
6. **Local batches can come back short per request.** Qwen returned 5 jokes for one
   request of 10 in B-003 (the schema says `minItems: 1`), so the engine ran a third
   request. It works; a `minItems`/`maxItems` of k would make it exact, untested.
7. The ledger rows from the first real run show the details as `critic tough-room v1 . 25 jokes`.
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
13. ~~`docs/model-download.md` names candidates without checking Hugging Face or GitHub.~~ Superseded: it now lists the real downloaded files with sizes and SHA256. The stock model's file name (`Qwen3-8B-Q6_K.gguf`) is still ASSUMED.
14. **Python 3.13 is pinned** (`.python-version`), which meets the 3.12+ requirement.
15. **The "Run batch" form adds a generator select and a count field**: the button has to know what to run.
16. **The reveal's "joke by joke" shows your 5 favourites and your 3 least favourites.**
17. **A critic run scores the most-rated unscored jokes first**, because those are the ones that grade.
18. **The runtime folder defaults to the sibling `..\ha-runtime`** (`HA_RUNTIME_DIR`), and the app uses only the pinned llama.cpp build there (`config.LLAMA_CPP_TAG`), never a `llama-server` on PATH, because the flags were checked against that build only. The old `tools\llama.cpp` fallback is gone.
19. **`-c 8192` shared by 4 slots** (the KV cache is unified), not the orchestrator's `-c 4096`: 4 parallel requests of up to 10 jokes (max_tokens 1,200 each, prompts ~265 tokens) could overflow 4,096. Measured cost: about 500 MiB more VRAM.
20. **The start-up timeout is 300 s** (was 180), from the one measured cold load of 99 s.
21. **Peak VRAM is total `memory.used`** of the GPU (the desktop included), with the reading from just before the start beside it. nvidia-smi on Windows (WDDM) does not report per-process memory, so "the server's share" is the difference.
22. **The B-003 stock-pun jokes were left in the pool**, unedited and active: removing real output would hide the finding. See "A finding about B-003".
