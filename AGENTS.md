# `pydaw-ai` Architectural Constitution (`AGENTS.md`)

All repository code, comments, commit messages, and documentation use English (`internal_ir_language: "en"`). Operator-facing chat responses may use Spanish (`es`).

## Immutable Engineering Laws

### Law I: Hard Real-Time Safety (Zero-GIL DSP)
- Never run per-sample Python DSP loops inside real-time audio callbacks.
- All synthesis, mixing, and analysis must execute via vectorized `numpy` arrays (`float32` stereo `(N, 2)`), C++/JUCE (`pedalboard`), PortAudio pre-rendered ring buffers (`sounddevice`), or browser `AudioWorklet` / Web Audio buffers.

### Law II: Toolchain Pin (Python 3.12 via `uv`)
- Pin Python `3.12` (`.python-version`) via `uv` so prebuilt binary audio wheels (`numpy`, `scipy`, `pedalboard`, `sounddevice`, `mido`) install cleanly on Windows without requiring local C/C++ or Rust compilers.

### Law III: Command-Pattern Mutability
- Every manual or AI-driven mutation to `Project` must execute through reversible `Command` objects managed by `CommandStack`.
- Compound operations must use `BatchCommand`, which rolls back already-executed sub-commands in reverse order on failure and exposes single-step Undo/Redo.

### Law IV: Tier-0 First & GTX 1060 6GB VRAM Discipline
- Music theory, Euclidean rhythms, quantization, humanization, and spectral/LUFS mix diagnostics execute deterministically in Tier-0 (0 LLM tokens).
- Symbolic AI planning delegates to `localAi` (`http://127.0.0.1:8765/v1/chat/completions`, `qwen3:4b-instruct`, JSON mode) using compact KV project summaries.
- Never co-load heavy generative audio models alongside Ollama on a 6 GB VRAM host.

### Law V: Loopback Security & Pluggable Backends
- The Studio HTTP server binds `127.0.0.1` by default, rejects payloads > 1 MiB (`413`), and enforces static path traversal guards.
- `LocalAiClient` enforces loopback-only URLs (`127.0.0.1`, `localhost`, `::1`) and bypasses system proxies for loopback requests.
- The Studio Web UI uses pure Vanilla HTML/CSS/JS (zero npm/bundler dependencies).
- `AudioEngine` remains decoupled from `Project` so external backends (e.g., `reapy-boost` / REAPER or VST3 hosts) can plug into the same canonical schema.
