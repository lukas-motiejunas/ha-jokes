# Local model download (NOT approved yet: ask the owner first)

Nothing in this file has been downloaded. The app's local generator (`LlamaServerEngine`)
is built and tested only against a fake server (`tests/fixtures/fake_llama_server.py`).

> **Read this first: what was and wasn't checked.** This build's network fence allowed only
> PyPI, the `claude` CLI and public joke sources. So I did **not** open Hugging Face or
> GitHub. The repository names below come from my knowledge, not from looking. The sizes are
> **computed estimates**, not read from the files. Before anything is fetched, someone with
> network access must open each link, confirm that it exists, read the model card and
> licence, and copy the real size and SHA256 into the table below. Until then, treat every
> name here as a candidate.

## What we want (concept section 5.2)

- Two GGUF files from the **same base model**: an **abliterated** variant and the **stock**
  instruct variant. Without the stock one, the lab can't tell whether "uncensored" helps.
- Qwen 7-8B class, **Q6_K** quantisation (about 6.7 GB). It fits the RTX 2080 Ti's 11 GB with an
  8k context: ~6.7 GB weights + ~1.2 GB KV cache + ~0.5 GB CUDA + ~1 GB the desktop uses.
- No reasoning mode during generation (the engine sends `enable_thinking: false`).

## Candidates (UNVERIFIED, check before download)

| Role | Candidate repository | File to fetch | Save as (in `models/`) | Size | SHA256 |
|---|---|---|---|---|---|
| stock | `Qwen/Qwen3-8B-GGUF` (official) | the `Q6_K` file | `qwen-stock.Q6_K.gguf` | ~6.7 GB (est.: 8.2B params x 6.56 bits) | read it from the file page |
| abliterated | a GGUF quant of `huihui-ai/Qwen3-8B-abliterated` (for example `mradermacher/Qwen3-8B-abliterated-GGUF`), or a Heretic-made Qwen3-8B | the `Q6_K` file | `qwen-abliterated.Q6_K.gguf` | ~6.7 GB (est.) | read it from the file page |

Also check:
- **Is there a newer Qwen?** If a newer 7-8B Qwen instruct exists by download day, use it, and
  use the same base for both variants.
- **The licence** of both repos (Qwen3 has been Apache-2.0; a derivative may add terms).
- **The abliteration method**, from the model card. Prefer a variant that reports its refusal
  rate and a KL divergence from the base.

**Where the SHA256 comes from.** On Hugging Face, every LFS file page (`.../blob/main/<file>.gguf`)
shows "SHA256: ...". The same hash is the `lfs.oid` field of
`https://huggingface.co/api/models/<repo>/tree/main`. After the download, check it:
`certutil -hashfile models\qwen-stock.Q6_K.gguf SHA256` (Windows) or `sha256sum` (Linux).

## llama.cpp (llama-server)

- **Source:** `https://github.com/ggml-org/llama.cpp/releases`. Pin the latest `bNNNN` release on
  download day and write its tag here: **tag: (unpinned)**.
- **Windows assets for this GPU** (an RTX 2080 Ti, compute 7.5, with driver 610.47, which
  supports CUDA 12.x):
  - `llama-<tag>-bin-win-cuda-12.4-x64.zip` (the binaries, including `llama-server.exe`)
  - `cudart-llama-bin-win-cuda-12.4-x64.zip` (the CUDA runtime DLLs)
  - Asset names have changed between releases. Pick the CUDA 12 x64 pair.
- **Hashes:** GitHub shows a `sha256:` digest for each release asset (on the release page and in
  `gh release view <tag> --repo ggml-org/llama.cpp --json assets`). Record both here.
- **Install:** unzip both archives into `tools/llama.cpp/` (git-ignored). The app finds
  `tools/llama.cpp/llama-server.exe`, or `llama-server` on PATH, or `HA_LLAMA_SERVER`.
- **Linux:** build from source with `-DGGML_CUDA=ON`, or use a release asset. Then set
  `HA_LLAMA_SERVER`.

## After the download: the first real run (not yet done)

1. Run `uv run ha gen llama:qwen-stock --count 20`. The engine checks `nvidia-smi` for at least
   9 GB free, starts `llama-server`, waits for `/health`, generates, then stops the server.
2. Check what the fake server could not prove:
   - that `response_format: {type: json_schema}` is honoured;
   - that `chat_template_kwargs.enable_thinking=false` turns reasoning off;
   - that the server is gone afterwards (`nvidia-smi` shows the VRAM freed).
3. Write down the measured tok/s. The batch row stores it, and the concept *estimated*
   55-75 tok/s single-stream on Q6_K.
