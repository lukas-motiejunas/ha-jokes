# STATUS: Ha? MVP (2026-12-11)

Labels: **PROVEN** means run for real on this PC (Windows 10, RTX 2080 Ti). **FAKES ONLY**
means tested against a fake, never run for real. **NOT BUILT** means not built.

## Proven (real runs)

| What | Evidence |
|---|---|
| Test suite | `uv run pytest`: **156 passed** (about 12 s). 35 of them are the friends' submit flow's (`tests/test_submit.py`, see "Friends submit their own jokes"); 37 are the known-joke check's (`tests/test_known.py`); 7 hand mutations of its guards (keyword rule ALL -> ANY, the human-control exemption, the review-approve bypass, the Claude confidence threshold, a release sticking, the intake hold, the scan's pool index) each made a test fail |
| `--json-schema` and `--max-budget-usd` exist in `claude --help` (2.1.345); schema output arrives as `structured_output` | a 1-joke probe call, kept as `tests/fixtures/claude_probe_raw.json` |
| Claude **generator** batch through the app | `ha gen claude:sonnet --count 20` gave B-002: 20 made, 20 kept, **$0.013998** API-equivalent, 10.0 s, 1,491 cache-write + 803 output tokens |
| Claude **critic** pass, 4 critic versions x 25 jokes, one call each | Baseline v1 (haiku) **$0.0012969**; Grumpy Uncle v1 (haiku) **$0.0018887**; Open Mic Host v1 (sonnet) **$0.0253160**; Tough Room v1 (opus) **$0.0480080**. 100/100 jokes scored, 0 flagged, 46 s in total |
| Cost ledger | 8 rows, each with the raw JSON. Ledger total **$0.0966310** (the first 5 rows $0.0905076, plus the 3 known-check calls $0.0061234). With the hand-run probe (**$0.0003496**, run before the ledger existed), the measured total of all Claude calls in this project's checks is **$0.0969806** |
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

**B-003's stock puns: now held by the known-joke check (measured, see the next section).**
The earlier reading ("about 9 of 20") was right: the check holds **9 of B-003's 20 jokes**
(impasta, outstanding in his field, sofishticated, no guts, gummy bear, you planet, too
many problems, investigator, labracadabrador). They are held, not deleted: kept out of
rating, listed in `/lab/review#known` with the reasons, and releasable. 5 more B-003 jokes
share one template ("I did X, but still Y"); that is a monotony problem, not a known-joke
problem, and the check does not touch it. No rater has seen any of them.

Per 100 jokes (from the real critic pass): haiku about $0.005-0.008, sonnet about $0.10, opus about $0.19.
The concept *estimated* $0.002-0.006 per 25-joke haiku call; the measurement is $0.0013-0.0019.
This is one call per critic, so treat it as a single sample, not a distribution.

**Not a finding yet.** In the real critic pass, the haiku critics scored the Claude jokes
higher than the 1865-era human jokes (Baseline 3.67 vs 2.92). Sonnet and opus did the
opposite (about 2.9 vs 3.4). That is about 12 jokes per cell, with no human ground truth (0
jokes have 8 ratings), so it means nothing until raters arrive.

## Known-joke check (built 2026-12-11; the owner chose it after B-003)

Two layers at intake, for every source (`src/ha/known.py`, migration `002_known.sql`):
- **Local, free, always on:** a fuzzy match of content words (Jaccard; why that and not
  MinHash is in the module docstring) against the whole pool and against a curated list of
  86 classic puns (`seed/known_jokes.json`), plus punchline-keyword rules for those classics.
  A rule needs ALL of its parts ("investigator" AND "alligator"), which is the false-positive guard.
- **Claude:** one stripped `claude -p` haiku call per batch with `--json-schema`; per joke
  `{known, confidence, what}`. It holds a joke at confidence >= 0.7.
A flagged joke is **held** (`hold_reason = 'known'`), never deleted. "It's original: release"
in `/lab/review#known` (or `ha known-release ID --note ...`) puts it back and records the
decision in `known_decisions`, and later scans leave it alone.

| What | Evidence |
|---|---|
| The curated list is verbatim from a permissive source | 86 entries from `official_joke_api` (MIT, pinned to commit `98bf95d`; the licence text is in `seed/known_jokes_LICENCE.txt`). `scripts/verify_known_jokes.py` downloaded the pinned file and compared each setup and punchline: **0 mismatches of 86** |
| False-positive margin of the fuzzy layer, on the real pool (94 jokes, 4,371 pairs) | Highest similarity between two different pool jokes: **0.333** (two B-003 cat jokes). Highest between a generated joke that is not a stock pun and a stock entry: **0.143** (any pool joke: **0.222**, a human PD one). The threshold is **0.6**. The B-003 stock puns score **1.0** against the list (5 are word for word the MIT entries) or are caught by the keyword rules (investigator 0.5, labracadabrador 0.4, guts 0.25). Measured with the final tokenizer (stopwords, -s/-ed/-ing strip) |
| **Local layer over the real pool** (`uv run ha known-check`) | B-001 (54 human PD): **0** flagged. B-002 (20 Claude sonnet): **0**. B-003 (20 Qwen): **8** (keyword 8; stock fuzzy 5 of those 8; pool 0). **8 held**. Jokes before = after = 94 |
| **Claude layer, one real run over the pool** (`uv run ha known-check --claude`, 3 haiku calls, one per batch, 40 s in total) | **$0.0061234** API-equivalent (B-001: 54 jokes, $0.0037385, 4,914 cache-write + 5,511 output tokens; B-002: $0.0011790; B-003: $0.0012059). B-003: Claude flagged **9**, local 8, **both 8**, local only **0**, Claude only **1** (sofishticated, 0.98: it is not in the MIT list). B-002: Claude **0** of 20 at the threshold (2 "known" verdicts below it, 0.45 and 0.3: the birthday-candles joke and the cat-on-the-scale joke). One more held: B-003 now **11 kept, 9 known**. Nothing deleted (94 = 94) |
| Agreement, the 40 generated jokes (B-002 + B-003) | The two layers agree on **39 of 40** (8 both known, 31 both new); the 1 disagreement is sofishticated (Claude only) |
| B-003's Claude confidences | the 9 held: 0.95-0.98. Next highest: 0.3 (the "O-R-A-N-G-E" anti-joke, recorded and not held). Every "new" verdict was at most 0.2. On this one batch the 0.7 threshold sits in a wide gap |
| Batch counts still add up | `made = kept + duplicates + over_length + held + known + dropped_hard` for B-001, B-002 and B-003 after the scan (and in the tests) |
| The lab, real database | `docs/shots/real/lab-{1280,390}.png` (the Known column: B-003 20 / 11 / 9) and `docs/shots/real/review-known-{1280,390}.png` (the 9 held jokes, each with every layer's reason). No sideways page scroll at either width (`scrollWidth` = width) |

**Read these numbers with their caveats:**
- **The local layer's 8 of 9 on B-003 is not an independent measure.** I picked the 86 entries
  from the 380 in the MIT list after reading B-003, and made sure B-003's puns were among them.
  Every entry is a real, cited classic, but the list's recall on future batches is unknown.
  The Claude layer is the independent check here, and it agreed on all 8.
- **The human controls: Claude called 51 of 54 "known"** (47 at >= 0.7). They are old,
  published jokes, so that may be right, but several of its `what` names just paraphrase the
  joke, so it may also be reacting to the old-book style. Not checked. They are exempt anyway
  (see ASSUMED 23): recorded in `known_matches`, never held.
- One run, one model, 94 jokes: a sample, not a distribution.

## Friends submit their own jokes (built 2026-12-11; the owner's fix for the old-book tell)

The public-domain controls give the author away (Claude called 47 of 54 "known"). Now one
invite link lets a friend rate AND send jokes (`/submit/<code>`, `src/ha/submit.py`,
migration `003_submissions.sql`):
- The lab's **Friends' jokes** panel makes an invite (a label: who it's for; a 16-character
  random code), lists every invite with what came in through it, and revokes one.
- One joke per entry, with a note that it must be their own, and a required **"Was this yours
  or a classic?"** choice. **Originals** go through the normal intake as source `human-friend`
  (kind `human`): the minors hard block, dedup, the denylist, the known-joke check's local
  layer. **Classics** go to their own `classics` table, which nothing that picks or scores
  jokes reads, so a classic can never become a human control. A held joke says why on the
  friend's own list (a stock classic's text may be shown, it is public; another pool joke's
  text never is).
- 10 entries per invite per rolling hour, in memory only, keyed by the invite code.
- Privacy: the database keeps the invite (label) and the joke, plus each entry's claim,
  outcome and time. No email, no IP, no user agent. uvicorn's access log is now off (it printed
  every client IP and every URL, and a `/submit/` URL carries the code).
- A friend never gets their own jokes to rate (excluded by invite).

| What | Evidence |
|---|---|
| Tests | `tests/test_submit.py`, **35 tests**: token checks (unknown, malformed, too long), revocation (submit and join refused afterwards; the revoke route is loopback-only and refuses cross-site), the rate limit (window maths with a fake clock; the 4th entry at a limit of 3 gets 429 and keeps the text in the box; another invite is unaffected; form errors don't use it up), every intake outcome (active, held known with the reason, held denylist without the word, duplicate, hard block with **the text stored nowhere**, checked with `iterdump`, classic, classic duplicate, an original matching a friend's classic), blindness (a friend's joke gives a rate page byte-identical to a Claude joke's once text and token are swapped out; the JSON carries only text and token; no label, code or source on the page), escaping (a `<script>` joke on the submit and rate pages, an `<img onerror>` label in the lab), the schema's column whitelist, the limiter holding only the code, `serve` running with `access_log=False`, two requests racing on one text ending as a duplicate (not a 500), and the "N sent" count past the 30-row list |
| The tests bite | **12 hand mutations**, each caught by `tests/test_submit.py`: rate limit off, revocation ignored, own jokes rated, classics into the pool, a pool joke's text in the reason, access log on, form errors counted, the classic hard block off, classics left out of the matcher, Claude verdicts not applied, the `safe` filter on the friend's list, the race retry removed |
| **The flow in a real browser** (`scripts/e2e_submit.py`, headless Edge, a server on port 8774 over a **demo copy** in a temp folder, never the real database) | The lab's New invite button made the invite; the gate's "Got jokes of your own?" link led to `/submit/<code>`; a sample original went in (`r=active`); the MIT stock classic "a waist of time" sent as *mine* was **held** with the reason "It's a near-copy of a classic: ..."; the same as *classic* went on the shelf; the repeat was not saved. On a second invite, **entries 1-10 were accepted and the 11th got 429**, with its text still in the box; after the lab's **Revoke** button that invite's submit page answered **404**. No sideways scroll at 1280 or 390 |
| No IP logging, measured | The server's whole log over that run (about 30 requests, including the `/submit/<code>` POSTs) is its **4 start-up lines**: 0 access-log lines |
| Screenshots | `docs/shots/demo/submit-{1280,390}.png` (after the held entry), `submit-empty-1280.png`, `submit-rate-limited-1280.png`, `lab-friends-{1280,390}.png`. Demo copy, so the header says "Demo"; the entries are labelled samples, not jokes. The site has **no dark mode**, so there are no dark shots |
| The real database | untouched by this work: still migrations 001-002, 94 jokes, 1 invite (read-only check). The server applies 003 on its next start |

Fakes only / not done:
- **No real friend has used it.** The real database has no invite made for a friend yet.
- **The "Check with Claude" button** (the known-joke check's Claude layer over unchecked
  originals, one call) ran only against the fake runner. It is `known.claude_check`, the same
  function the real scan used.
- **The app still binds 127.0.0.1.** Friends on other machines cannot reach it until the
  owner decides how to expose it (the concept says the MVP is not safe to open publicly).
- **The public-domain controls are still active** alongside the friends' originals: both are
  kind `human` and share the "human" slot of the source balance. Retiring `human-pd` (or
  keeping it as a comparison) is the owner's call; nothing changed it.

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
- **The known-joke check inside a real batch.** The Claude layer ran for real only through
  `ha known-check --claude` (the scan). In `run_batch` (the lab's Run batch and `ha gen`) it is
  the same `known.claude_check` function, but only fakes have driven that path. The next
  real batch is the first real run.
- **The "It's original: release" button**: TestClient tests only (release, the recorded note,
  the cross-site refusal). Nothing has been released on the real database.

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
   **Built:** friends send them through their invite link (source `human-friend`, see
   "Friends submit their own jokes"). The PD set stays active until the owner retires it.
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
8. **In a local batch, the GPU lock is held during the known-check's Claude call** (a 20-joke
   check call took 7.8 and 8.9 s in the real scan; inside a batch this is not measured). llama-server has already stopped by then, so the VRAM is
   free, but the lab says "GPU busy" a few seconds longer and the next local batch waits.
   Not fixed: releasing the lock before the check means reordering `run_batch`, which the
   real Stop path depends on.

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
22. ~~**The B-003 stock-pun jokes were left in the pool**, unedited and active.~~ Superseded: the known-joke check now holds 9 of them (held, not deleted; the text is unchanged).
23. **The human public-domain controls (`human-pd`) are checked but never held** by the known-joke check. They are old, cited jokes by design, and holding them would empty the human control group. `human-owner` jokes are held like any generator's.
24. **The known-check numbers** (`config.py`, not from the concept): fuzzy Jaccard **0.6**, at least **3** content words, Claude confidence **0.7**, haiku, at most **100 jokes per call** (so one call per batch up to 100; the lab allows batches of 1,000). Picked from the measured margins above, on one pool.
25. **The Claude layer sees every joke of the batch**, including the ones the local layer already held, so the agreement between the layers can be measured. It costs a few more tokens.
26. **A failed Claude check does not fail the batch.** The local layer has run, the failed call is in the ledger, and the batch's `error` says "known check (Claude) failed"; `ha known-check --claude` re-runs it. A batch run without a client (tests only) says "Claude layer not run".
27. **A release does not change the batch counts.** `known` and `kept` are the check's record of what it held; the released joke is active again, and the release is in `known_decisions`.
28. **The review queue's Approve cannot release a known hold.** Only the release route can, and it records the decision.
29. **Test placeholder lines got unique tag words** (`FakeEngine`, the fake llama server, the web tests). Lines that differed only by a number ("placeholder 0", "placeholder 1") are near-duplicates to the pool layer, which held them. The check was right; the fixtures changed.
30. **Keyword rules match the stored (normalised) text, lower-cased.** The pool layer compares against every joke that is not `removed` (a removed joke's text may be a purge placeholder).
31. **The one link is still `/join/<code>`.** Its gate leads to `/submit/<code>` and the submit page leads back. Every invite can submit, including ones made before this feature.
32. **Classics live in their own `classics` table**, not in `jokes` with a special status, so no query that picks or scores jokes can count one as human. They do feed the known-joke check's local pool layer: an original matching a friend's classic is held.
33. **The known-joke check's Claude layer does not run at submit time.** A friend's click must not spend the owner's money (the same axiom as the cross-site guard). An original is active after the local layer; the lab's "Check with Claude" button checks every unchecked original in one call and can hold it afterwards.
34. **The rate limit: 10 per invite per rolling hour, in memory** (`config.SUBMIT_MAX_PER_WINDOW`, `SUBMIT_WINDOW_S`). Every entry that reaches intake counts, including hard-blocked ones and duplicates; form errors (empty, over 400 characters, no claim) do not. A restart forgets the window.
35. **Over 400 characters is refused at the form**, not stored as `lab_only` the way a generator's long joke is, so the friend can shorten it.
36. **A friend never rates their own jokes**, by invite: with a shared group invite, nobody in the group rates the group's submissions. One invite per friend is the intended use.
37. **The invite label is never shown to the friend or to raters.** The submit page doesn't greet by label (it is the owner's note); the reveal shows the source label "human, a friend of Ha?".
38. **New source `human-friend`** (kind `human`). `human-owner` is left as it was, for the owners' own jokes.
39. **A held entry's reason never quotes another pool joke** (it could be a held-out joke, or tell the friend what else is in the pool). A stock classic's text is shown (the MIT list is public); Claude's name for a known joke is shown.
40. **Each submission keeps its claim, outcome and time** besides the invite and the joke. Not treated as personal data. A hard-blocked or duplicate entry keeps no text.
41. **New invite codes are 12 random bytes** (16 characters), since a code now also lets its holder add jokes. Old 6-byte codes keep working.
42. **The access log is off for the whole app**, not just `/submit`.
43. **The denylist does not run on classics** (no rater ever sees one); the hard block does.
44. **"Already in the pool" is an oracle:** a friend can test whether a text is in the pool. Bounded by the rate limit; accepted for invited friends.
