"""Vectorized NumPy stereo synthesis (zero per-sample Python loops)."""

from __future__ import annotations

import math
import numpy as np

from pydaw.core.project import Track

# Deterministic pseudo-random generator for crisp drum synthesis
_NOISE_SEED = 1337


def midi_to_hz(pitch: int) -> float:
    """Convert MIDI note number to frequency in Hz (A4 = 440 Hz)."""
    return 440.0 * (2.0 ** ((float(pitch) - 69.0) / 12.0))


def db_to_linear(db: float) -> float:
    """Convert decibels to linear amplitude multiplier."""
    return float(10.0 ** (float(db) / 20.0))


def _adsr_envelope(
    num_samples: int,
    sample_rate: int,
    attack_s: float,
    decay_s: float,
    sustain_level: float,
    release_s: float,
) -> np.ndarray:
    """Generate vectorized float32 ADSR envelope of length num_samples."""
    if num_samples <= 0:
        return np.zeros(0, dtype=np.float32)
    a_len = max(1, int(attack_s * sample_rate))
    d_len = max(1, int(decay_s * sample_rate))
    r_len = max(1, int(release_s * sample_rate))

    env = np.full(num_samples, float(sustain_level), dtype=np.float32)

    a_end = min(a_len, num_samples)
    env[:a_end] = np.linspace(0.0, 1.0, a_end, endpoint=False, dtype=np.float32)

    if a_end < num_samples:
        d_end = min(a_end + d_len, num_samples)
        d_count = d_end - a_end
        env[a_end:d_end] = np.linspace(1.0, float(sustain_level), d_count, endpoint=False, dtype=np.float32)

    if num_samples > r_len:
        r_start = num_samples - r_len
        start_val = float(env[r_start - 1]) if r_start > 0 else float(sustain_level)
        env[r_start:] = np.linspace(start_val, 0.0, r_len, endpoint=True, dtype=np.float32)
    else:
        fade = np.linspace(1.0, 0.0, num_samples, endpoint=True, dtype=np.float32)
        env *= fade
    return env


def _synth_melodic_note(
    instrument: str,
    freq: float,
    num_samples: int,
    sample_rate: int,
) -> np.ndarray:
    """Synthesize a mono float32 melodic waveform using vectorized NumPy operations."""
    t = np.arange(num_samples, dtype=np.float32) / float(sample_rate)
    phase = 2.0 * math.pi * freq * t

    if instrument == "sub_bass":
        wave = 0.85 * np.sin(phase) + 0.15 * np.sin(2.0 * phase)
        env = _adsr_envelope(num_samples, sample_rate, 0.008, 0.09, 0.78, 0.06)
    elif instrument == "warm_pad":
        # Band-limited 3-harmonic detuned pad
        p1 = 2.0 * math.pi * (freq * 0.996) * t
        p2 = 2.0 * math.pi * (freq * 1.004) * t
        wave = 0.45 * (np.sin(p1) + np.sin(p2)) + 0.12 * np.sin(2.0 * phase)
        env = _adsr_envelope(num_samples, sample_rate, 0.12, 0.25, 0.72, 0.18)
    elif instrument == "pluck_square":
        # Soft odd-harmonic square approximation
        wave = (
            0.65 * np.sin(phase)
            + 0.22 * np.sin(3.0 * phase)
            + 0.12 * np.sin(5.0 * phase)
        )
        env = _adsr_envelope(num_samples, sample_rate, 0.003, 0.14, 0.20, 0.08)
    elif instrument == "sine_keys":
        wave = 0.80 * np.sin(phase) + 0.20 * np.sin(2.0 * phase) * np.exp(-6.0 * t)
        env = _adsr_envelope(num_samples, sample_rate, 0.005, 0.18, 0.45, 0.10)
    else:
        # "poly_saw": additive 5-harmonic sawtooth (aliasing-safe for typical ranges)
        wave = (
            0.52 * np.sin(phase)
            - 0.26 * np.sin(2.0 * phase)
            + 0.17 * np.sin(3.0 * phase)
            - 0.12 * np.sin(4.0 * phase)
            + 0.09 * np.sin(5.0 * phase)
        )
        env = _adsr_envelope(num_samples, sample_rate, 0.012, 0.12, 0.65, 0.08)

    return (wave * env).astype(np.float32, copy=False)


def _synth_drum_hit(
    pitch: int,
    sample_rate: int,
    rng: np.random.Generator,
) -> np.ndarray:
    """Synthesize a mono float32 GM drum hit."""
    if pitch in (35, 36):  # Kick
        length = int(0.28 * sample_rate)
        t = np.arange(length, dtype=np.float32) / float(sample_rate)
        freq_sweep = 46.0 + 115.0 * np.exp(-34.0 * t)
        phase = 2.0 * math.pi * np.cumsum(freq_sweep) / float(sample_rate)
        amp = np.exp(-13.0 * t)
        click = 0.25 * np.exp(-160.0 * t)
        return ((0.92 * np.sin(phase) + click) * amp).astype(np.float32)

    if pitch in (38, 40):  # Snare
        length = int(0.22 * sample_rate)
        t = np.arange(length, dtype=np.float32) / float(sample_rate)
        noise = rng.standard_normal(length).astype(np.float32)
        # Simple highpass-like emphasis via first difference
        bright = np.empty_like(noise)
        bright[0] = noise[0]
        bright[1:] = noise[1:] - 0.65 * noise[:-1]
        body = np.sin(2.0 * math.pi * 185.0 * t) * np.exp(-26.0 * t)
        snap = bright * np.exp(-19.0 * t)
        return (0.48 * body + 0.55 * snap).astype(np.float32)

    if pitch == 39:  # Clap
        length = int(0.20 * sample_rate)
        t = np.arange(length, dtype=np.float32) / float(sample_rate)
        noise = rng.standard_normal(length).astype(np.float32)
        bursts = (
            np.exp(-95.0 * np.maximum(0.0, t))
            + 0.7 * np.exp(-95.0 * np.maximum(0.0, t - 0.012)) * (t >= 0.012)
            + 0.8 * np.exp(-22.0 * np.maximum(0.0, t - 0.025)) * (t >= 0.025)
        )
        return (0.55 * noise * bursts).astype(np.float32)

    # Default closed/open hi-hat / percussion (42, 44, 46, etc.)
    decay_rate = 18.0 if pitch == 46 else 62.0
    dur_s = 0.28 if pitch == 46 else 0.09
    length = int(dur_s * sample_rate)
    t = np.arange(length, dtype=np.float32) / float(sample_rate)
    noise = rng.standard_normal(length).astype(np.float32)
    metallic = np.empty_like(noise)
    metallic[0] = noise[0]
    metallic[1:] = noise[1:] - 0.92 * noise[:-1]
    return (0.42 * metallic * np.exp(-decay_rate * t)).astype(np.float32)


def render_midi_track(
    track: Track,
    bpm: float,
    sample_rate: int,
    total_samples: int,
) -> np.ndarray:
    """Render all MIDI clips on a track into a (total_samples, 2) float32 buffer."""
    stereo = np.zeros((total_samples, 2), dtype=np.float32)
    if track.kind != "midi" or total_samples <= 0:
        return stereo

    sec_per_beat = 60.0 / float(bpm)
    rng = np.random.default_rng(_NOISE_SEED)
    is_drums = track.instrument == "drums"

    # Equal-power stereo panning
    pan_angle = (float(track.pan) + 1.0) * (math.pi / 4.0)
    track_gain = db_to_linear(track.volume_db)
    left_gain = float(math.cos(pan_angle) * track_gain)
    right_gain = float(math.sin(pan_angle) * track_gain)

    for clip in track.clips:
        for note in clip.notes:
            abs_beat = clip.start_beat + note.start_beat
            start_sample = int(round(abs_beat * sec_per_beat * sample_rate))
            if start_sample >= total_samples:
                continue

            vel_gain = (float(note.velocity) / 127.0) ** 1.25
            if is_drums:
                mono = _synth_drum_hit(note.pitch, sample_rate, rng)
            else:
                dur_s = max(0.03, note.duration_beats * sec_per_beat)
                note_samples = max(64, int(round(dur_s * sample_rate)))
                freq = midi_to_hz(note.pitch)
                mono = _synth_melodic_note(track.instrument, freq, note_samples, sample_rate)

            end_sample = min(total_samples, start_sample + len(mono))
            writable = end_sample - start_sample
            if writable <= 0:
                continue

            scaled = mono[:writable] * vel_gain
            stereo[start_sample:end_sample, 0] += scaled * left_gain
            stereo[start_sample:end_sample, 1] += scaled * right_gain

    return stereo
