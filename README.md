# pydaw-ai

Sovereign AI-assisted Python Digital Audio Workstation built on deterministic Tier-0 DSP, a reversible Command Pattern project graph, and symbolic Tier-1 AI planning via `localAi`.

## Architecture Layers

1. **Layer 1 — Canonical Domain, Command Stack & Tier-0 Theory (`src/pydaw/core/`)**:
   - `project.py`: Validated `Project`, `Track`, `MidiClip`, `NoteEvent`, `EffectSpec` dataclasses with finite-number guards, shared instrument/FX capability defaults, JSON persistence, and compact KV export.
   - `commands.py`: Reversible `Command` classes (`UpdateProjectCommand`, `AddTrackCommand`, `UpdateTrackCommand`, `RemoveTrackCommand`, `AddMidiClipCommand`, `UpdateMidiClipCommand`, `RemoveMidiClipCommand`, `ReplaceClipNotesCommand`, `SetTrackMixCommand`, `AddEffectCommand`, `UpdateEffectCommand`, `RemoveEffectCommand`, `MoveEffectCommand`, `SetTempoCommand`), atomic `BatchCommand` rollback, and `CommandStack` Undo/Redo.
   - `theory.py`: Scales, Roman-numeral chord progressions with voice-leading, basslines, Euclidean rhythms, drum patterns, quantization, and deterministic humanization.
2. **Layer 2 — Vectorized DSP, FX Adapter, Audio Engine & Analyzer (`src/pydaw/audio/`)**:
   - `synth.py`: Vectorized NumPy stereo synthesis (`poly_saw`, `warm_pad`, `sub_bass`, `pluck_square`, `sine_keys`, `drums`).
   - `fx.py`: `pedalboard` (JUCE/VST3) + `scipy` FX chain with pure-NumPy fallbacks (`gain`, `soft_clip`, `limiter`, `highpass`, `lowpass`).
   - `engine.py`: Project renderer (stems + master, solo/mute, soft-limiter ceiling), 16-bit PCM WAV export, and Type-1 SMF MIDI export (`mido` + pure-Python fallback).
   - `playback.py`: Optional lock-free `sounddevice` playback wrapper for pre-rendered buffers.
   - `analyzer.py`: Tier-0 spectral/RMS/peak/crest/correlation mix analyzer (`MixReport`) and deterministic issue diagnostics.
3. **Layer 3 — Sovereign AI Copilot (`src/pydaw/ai/`)**:
   - `schemas.py`: Strict `ActionPlan` validation and `BatchCommand` compilation.
   - `client.py`: Loopback-hardened `LocalAiClient` calling `http://127.0.0.1:8765/v1/chat/completions`.
   - `copilot.py`: Tier-0 seed arranger, Tier-0 auto-mix fixer, and Tier-1 symbolic prompt planner.
4. **Layer 4 — Studio HTTP Server, Vanilla Workbench UI & CLI (`src/pydaw/server/`, `src/pydaw/cli.py`)**:
   - `app.py`: Thread-safe `ThreadingHTTPServer` with reversible REST edit APIs (`/api/capabilities`, `/api/commands/tempo`, `/api/commands/project`, `/api/commands/tracks/*`, `/api/commands/fx/*`, `/api/commands/clips/*`), in-memory WAV/MIDI rendering, and static Vanilla UI.
   - `static/`: Pure Vanilla HTML/CSS/JS workbench (`piano_roll.js`, `app.js`) with an interactive HTML5 Canvas Piano Roll (note add/move/resize/delete, velocity lane, scale guide, Web Audio audition, Tier-0 Quantize/Humanize/Transpose), track CRUD, mixer pan/gain, insert FX rack, and live playhead sync.
   - `cli.py`: `pydaw demo`, `pydaw analyze`, and `pydaw serve`.

## Quickstart

```powershell
git clone https://github.com/albertogzegz-lab/localaidaw.git
cd localaidaw
uv venv --python 3.12
uv pip install -e ".[dsp,dev]"
```

## CLI Commands

```powershell
.\.venv\Scripts\python.exe -m pydaw.cli demo --out renders/smoke.wav --midi renders/smoke.mid
.\.venv\Scripts\python.exe -m pydaw.cli analyze --project project.json
.\.venv\Scripts\python.exe -m pydaw.cli serve --host 127.0.0.1 --port 8780
```

## Verification

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```
