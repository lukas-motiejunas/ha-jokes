"""Generator engines. Every engine implements `Engine` (base.py):

  * FakeEngine        tests and the demo; no network, no GPU.
  * ClaudeEngine      `claude -p` through ClaudeClient (cost recorded per call).
  * LlamaServerEngine a local GGUF through llama.cpp's llama-server, started and stopped
                      by the app per batch so the GPU is free between batches.
"""

from .base import Engine, GenOutput, GeneratorPrompt, load_prompt
from .fake import FakeEngine

__all__ = ["Engine", "GenOutput", "GeneratorPrompt", "load_prompt", "FakeEngine"]
