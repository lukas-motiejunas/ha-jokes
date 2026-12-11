# Critic instruction files

One folder per critic persona, one file per version: `critics/<slug>/v<N>.md`.

- **Versions are frozen.** Once the app has registered `v1.md` (it does so on start-up and
  before every critic run), editing that file makes `ha` refuse to run, by design. Save the
  edit as `v2.md`. Old versions stay on the leaderboard, so every change can be compared.
- Front matter: `name` (shown on the leaderboard and the reveal), `model` (a `claude --model`
  alias: haiku, sonnet, opus), `tagline` (finishes the reveal sentence "the one we told to
  be ...").
- The body is the persona only. The scoring contract (1-5 scale, topics, JSON format, the
  minors flag) is appended by `src/ha/critics.py`, so a persona can't break the format.
- Tune against the **train split only** (the lab's disagreement table shows train jokes).
  The leaderboard scores the held-out 30%; don't read those jokes one by one.
