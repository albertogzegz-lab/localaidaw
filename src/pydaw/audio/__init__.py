"""Vectorized DSP synthesis, FX processing, rendering, playback, and Tier-0 mix analysis."""

from pydaw.audio.analyzer import MixReport, SignalMetrics, analyze_project_mix, analyze_stereo
from pydaw.audio.engine import AudioEngine
from pydaw.audio.fx import HAS_PEDALBOARD, HAS_SCIPY, apply_fx_chain
from pydaw.audio.playback import RealtimePlayer
from pydaw.audio.synth import db_to_linear, midi_to_hz, render_midi_track

__all__ = [
    "AudioEngine",
    "HAS_PEDALBOARD",
    "HAS_SCIPY",
    "MixReport",
    "RealtimePlayer",
    "SignalMetrics",
    "analyze_project_mix",
    "analyze_stereo",
    "apply_fx_chain",
    "db_to_linear",
    "midi_to_hz",
    "render_midi_track",
]
