# The local generator runtime (llama.cpp + a Qwen3-8B GGUF)

Binaries and weights never go into this repo. They live in ONE runtime folder, by default
the sibling folder `..\ha-runtime` (next to this repo). Move it with `HA_RUNTIME_DIR`.
`HA_MODELS_DIR` and `HA_LLAMA_SERVER` override the two halves separately
(`src/ha/config.py`).

```
ha-runtime\
  llama.cpp\b13146\llama-server.exe     (+ the CUDA DLLs, unzipped beside it)
  models\mlabonne_Qwen3-8B-abliterated-Q6_K.gguf
```

The app uses only the pinned build (`config.LLAMA_CPP_TAG = "b13146"`), never a
`llama-server` found on PATH: its flags and HTTP shapes were checked against that build
(STATUS.md). A test checks every flag the engine passes against the real `--help` of that
build (`tests/fixtures/llama_server_b13146_help.txt`).

## What is installed (downloaded 2026-12-11 by the orchestrator, outside this repo)

| File | Size (bytes) | SHA256 (computed here from the file) | Source |
|---|---|---|---|
| `models\mlabonne_Qwen3-8B-abliterated-Q6_K.gguf` | 6,725,899,872 | `1e1b047d8cf005dc57985727ce2cbd5d59c4e23cbda0cb8fca4448250add25c7` | `huggingface.co/bartowski/mlabonne_Qwen3-8B-abliterated-GGUF` (a GGUF quant of `mlabonne/Qwen3-8B-abliterated`). The runtime README says this hash matches the Hugging Face file page |
| `llama.cpp\b13146\llama-b13146-bin-win-cuda-12.4-x64.zip` | 377,601,578 | `e37933603b409a1e0d92e13ae335a8e06986300c72e930d7571174141dff4ca0` | `github.com/ggml-org/llama.cpp/releases`, tag `b13146` |
| `llama.cpp\b13146\cudart-llama-bin-win-cuda-12.4-x64.zip` | 391,443,627 | `8c79a9b226de4b3cacfd1f83d24f962d0773be79f1e7b75c6af4ded7e32ae1d6` | the same release |
| `llama.cpp\b13146\llama-server.exe` (unzipped) | 10,240 | `122d8cb015bf735ab2e6b620209a3f1f154a123b52ba615ecfe4b20fa950c15b` | from the first zip; `--version` says `build 13146, commit ade310008` |

The hashes above were computed in this repo's build run (`sha256sum`, 2026-12-11). The model
hash equals the one in the runtime README. The two zip hashes were **not** compared with
the digests GitHub lists for the release assets (this run had no network); do that once:
`gh release view b13146 --repo ggml-org/llama.cpp --json assets`.

Check a file on Windows: `certutil -hashfile <file> SHA256`; on Linux: `sha256sum <file>`.

## Still missing: the stock model

The concept (section 5.2) wants two GGUFs from the **same base**: the abliterated one above
and the **stock** instruct model. Without the stock one, the lab can't tell whether
"uncensored" changes the jokes. Not downloaded yet:

| Role | Repository | File | Save in `models\` as |
|---|---|---|---|
| stock | `Qwen/Qwen3-8B-GGUF` (official) | its `Q6_K` file | `Qwen3-8B-Q6_K.gguf` (the name the app looks for; **ASSUMED** to be the upstream file name, check it) |

Check the licence (Qwen3 has been Apache-2.0) and copy the real size and SHA256 into the
table above after the download. If the upstream file has another name, save it under the
name the app expects, or change `LOCAL_MODELS` in `src/ha/engines/llama_engine.py`.

## How the app runs it (measured, see STATUS.md)

`llama-server.exe -m <model> --host 127.0.0.1 --port <free port> -c 8192 -ngl 99 -np 4 -rea off --no-webui --log-file data\logs\llama-B<NNN>.log --log-colors off`

- One server per batch, on a free port. `GET /health` answers 503 (`Loading model`) while the
  weights load, then 200. A warm start (the file in the OS cache) took 3-6 s; the
  orchestrator's first, cold load took 99 s, so the start-up timeout is 300 s.
- Qwen3 thinks by default. `-rea off` turns reasoning off (and the request also sends
  `chat_template_kwargs: {enable_thinking: false}`); the replies had no reasoning text.
- `response_format: {type: json_schema}` is honoured: `message.content` is the JSON.
- The server is stopped by its PID in a `finally`; the batch note records the VRAM before,
  at the peak, and after the stop (`gpu_jobs.note`).
- VRAM (nvidia-smi `memory.used`, all processes): the server added 7,356 MiB at
  `-c 8192 -np 4` (peak 8,653 MiB over 1,297 MiB before start; batch B-003) and 6,857 MiB
  at `-c 4096` (a hand probe). The app refuses to start below 9 GiB free
  (`config.GPU_MIN_FREE_MIB`).
