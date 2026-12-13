"""DSP effect chain adapter supporting pedalboard (JUCE/VST3), scipy, and NumPy fallback."""

from __future__ import annotations

import numpy as np

from pydaw.audio.synth import db_to_linear
from pydaw.core.project import EffectSpec

try:
    import pedalboard as pb  # type: ignore

    HAS_PEDALBOARD = True
except ImportError:  # pragma: no cover - optional dependency
    pb = None  # type: ignore
    HAS_PEDALBOARD = False

try:
    from scipy import signal as scipy_signal  # type: ignore

    HAS_SCIPY = True
except ImportError:  # pragma: no cover - optional dependency
    scipy_signal = None  # type: ignore
    HAS_SCIPY = False


def _numpy_one_pole_highpass(stereo: np.ndarray, cutoff_hz: float, sample_rate: int) -> np.ndarray:
    """Vectorized-friendly fallback first-order highpass filter."""
    if HAS_SCIPY and scipy_signal is not None:
        nyq = 0.5 * sample_rate
        norm = min(0.95, max(1e-4, cutoff_hz / nyq))
        sos = scipy_signal.butter(2, norm, btype="highpass", output="sos")
        return scipy_signal.sosfilt(sos, stereo, axis=0).astype(np.float32)

    dt = 1.0 / float(sample_rate)
    rc = 1.0 / (2.0 * np.pi * max(10.0, float(cutoff_hz)))
    alpha = rc / (rc + dt)
    out = np.zeros_like(stereo, dtype=np.float32)
    if len(stereo) == 0:
        return out
    out[0] = stereo[0]
    for i in range(1, len(stereo)):
        out[i] = alpha * (out[i - 1] + stereo[i] - stereo[i - 1])
    return out


def _numpy_one_pole_lowpass(stereo: np.ndarray, cutoff_hz: float, sample_rate: int) -> np.ndarray:
    """Fallback lowpass filter using scipy Butterworth or one-pole smoothing."""
    if HAS_SCIPY and scipy_signal is not None:
        nyq = 0.5 * sample_rate
        norm = min(0.95, max(1e-4, cutoff_hz / nyq))
        sos = scipy_signal.butter(2, norm, btype="lowpass", output="sos")
        return scipy_signal.sosfilt(sos, stereo, axis=0).astype(np.float32)

    dt = 1.0 / float(sample_rate)
    rc = 1.0 / (2.0 * np.pi * max(20.0, float(cutoff_hz)))
    alpha = dt / (rc + dt)
    out = np.zeros_like(stereo, dtype=np.float32)
    if len(stereo) == 0:
        return out
    out[0] = alpha * stereo[0]
    for i in range(1, len(stereo)):
        out[i] = out[i - 1] + alpha * (stereo[i] - out[i - 1])
    return out


def _apply_single_numpy(stereo: np.ndarray, fx: EffectSpec, sample_rate: int) -> np.ndarray:
    etype = fx.effect_type
    p = fx.params
    if etype == "gain":
        return (stereo * db_to_linear(p.get("gain_db", 0.0))).astype(np.float32)
    if etype == "soft_clip":
        drive = max(0.1, float(p.get("drive", 1.5)))
        return np.tanh(stereo * drive).astype(np.float32)
    if etype == "limiter":
        ceiling = db_to_linear(p.get("threshold_db", -0.8))
        return np.clip(stereo, -ceiling, ceiling).astype(np.float32)
    if etype == "highpass":
        return _numpy_one_pole_highpass(stereo, p.get("cutoff_hz", 80.0), sample_rate)
    if etype == "lowpass":
        return _numpy_one_pole_lowpass(stereo, p.get("cutoff_hz", 12000.0), sample_rate)
    # Unknown or optional effect degrades cleanly to passthrough
    return stereo


def _build_pedalboard_plugin(fx: EffectSpec):
    if not HAS_PEDALBOARD or pb is None:
        return None
    etype = fx.effect_type
    p = fx.params
    if etype == "highpass":
        return pb.HighpassFilter(cutoff_frequency_hz=p.get("cutoff_hz", 80.0))
    if etype == "lowpass":
        return pb.LowpassFilter(cutoff_frequency_hz=p.get("cutoff_hz", 12000.0))
    if etype == "compressor":
        return pb.Compressor(
            threshold_db=p.get("threshold_db", -16.0),
            ratio=p.get("ratio", 3.0),
            attack_ms=p.get("attack_ms", 10.0),
            release_ms=p.get("release_ms", 100.0),
        )
    if etype == "reverb":
        return pb.Reverb(
            room_size=p.get("room_size", 0.35),
            damping=p.get("damping", 0.5),
            wet_level=p.get("wet_level", 0.22),
            dry_level=p.get("dry_level", 0.88),
        )
    if etype == "delay":
        return pb.Delay(
            delay_seconds=p.get("delay_seconds", 0.25),
            feedback=p.get("feedback", 0.3),
            mix=p.get("mix", 0.25),
        )
    if etype == "gain":
        return pb.Gain(gain_db=p.get("gain_db", 0.0))
    if etype == "limiter":
        return pb.Limiter(
            threshold_db=p.get("threshold_db", -0.8),
            release_ms=p.get("release_ms", 60.0),
        )
    if etype == "vst3" and fx.plugin_path:
        return pb.load_plugin(fx.plugin_path)
    return None


def apply_fx_chain(
    stereo: np.ndarray,
    fx_chain: list[EffectSpec],
    sample_rate: int,
) -> np.ndarray:
    """Process a (N, 2) float32 stereo buffer through active effects in fx_chain."""
    if not fx_chain or len(stereo) == 0:
        return stereo.astype(np.float32, copy=False)

    out = np.ascontiguousarray(stereo, dtype=np.float32)

    for fx in fx_chain:
        if fx.bypass:
            continue
        plugin = _build_pedalboard_plugin(fx)
        if plugin is not None and pb is not None:
            board = pb.Pedalboard([plugin])
            # pedalboard expects channels-first (2, N) contiguous float32
            channels_first = np.ascontiguousarray(out.T, dtype=np.float32)
            processed = board(channels_first, float(sample_rate))
            out = np.ascontiguousarray(processed.T, dtype=np.float32)
        else:
            out = _apply_single_numpy(out, fx, sample_rate)

    return out
