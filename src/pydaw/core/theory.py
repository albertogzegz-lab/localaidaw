"""Deterministic Tier-0 music theory, harmony, rhythm, and MIDI transforms."""

from __future__ import annotations

import random
import re

from pydaw.core.project import NoteEvent

NOTE_NAME_TO_SEMITONE: dict[str, int] = {
    "C": 0,
    "B#": 0,
    "C#": 1,
    "DB": 1,
    "D": 2,
    "D#": 3,
    "EB": 3,
    "E": 4,
    "FB": 4,
    "E#": 5,
    "F": 5,
    "F#": 6,
    "GB": 6,
    "G": 7,
    "G#": 8,
    "AB": 8,
    "A": 9,
    "A#": 10,
    "BB": 10,
    "B": 11,
    "CB": 11,
}

SEMITONE_TO_NAME: tuple[str, ...] = (
    "C",
    "C#",
    "D",
    "D#",
    "E",
    "F",
    "F#",
    "G",
    "G#",
    "A",
    "A#",
    "B",
)

SCALES: dict[str, tuple[int, ...]] = {
    "major": (0, 2, 4, 5, 7, 9, 11),
    "natural_minor": (0, 2, 3, 5, 7, 8, 10),
    "harmonic_minor": (0, 2, 3, 5, 7, 8, 11),
    "dorian": (0, 2, 3, 5, 7, 9, 10),
    "phrygian": (0, 1, 3, 5, 7, 8, 10),
    "lydian": (0, 2, 4, 6, 7, 9, 11),
    "mixolydian": (0, 2, 4, 5, 7, 9, 10),
    "pentatonic_minor": (0, 3, 5, 7, 10),
    "blues": (0, 3, 5, 6, 7, 10),
}

CHORD_INTERVALS: dict[str, tuple[int, ...]] = {
    "triad_major": (0, 4, 7),
    "triad_minor": (0, 3, 7),
    "dim": (0, 3, 6),
    "aug": (0, 4, 8),
    "sus2": (0, 2, 7),
    "sus4": (0, 5, 7),
    "maj7": (0, 4, 7, 11),
    "min7": (0, 3, 7, 10),
    "dom7": (0, 4, 7, 10),
    "half_dim7": (0, 3, 6, 10),
}

_ROMAN_DEGREE_MAP: dict[str, int] = {
    "I": 0,
    "II": 1,
    "III": 2,
    "IV": 3,
    "V": 4,
    "VI": 5,
    "VII": 6,
}

_NOTE_RE = re.compile(r"^([A-Ga-g][#b]?)(-?\d)$")


def note_name_to_midi(name: str) -> int:
    """Convert note name like 'C4' or 'F#3' to MIDI pitch [0..127]."""
    match = _NOTE_RE.match(name.strip())
    if not match:
        raise ValueError(f"Invalid note name: {name!r}")
    pitch_class, octave_str = match.groups()
    semitone = NOTE_NAME_TO_SEMITONE[pitch_class.upper()]
    midi = (int(octave_str) + 1) * 12 + semitone
    if not 0 <= midi <= 127:
        raise ValueError(f"MIDI pitch out of range for {name!r}: {midi}")
    return midi


def midi_to_note_name(midi: int) -> str:
    """Convert MIDI pitch [0..127] to canonical sharp note name."""
    if not 0 <= int(midi) <= 127:
        raise ValueError(f"MIDI pitch out of range: {midi}")
    octave = (int(midi) // 12) - 1
    return f"{SEMITONE_TO_NAME[int(midi) % 12]}{octave}"


def _root_semitone(root: str) -> int:
    clean = root.strip().upper()
    if clean not in NOTE_NAME_TO_SEMITONE:
        raise ValueError(f"Unknown root pitch class: {root!r}")
    return NOTE_NAME_TO_SEMITONE[clean]


def scale_pitches(root: str, scale: str, octave: int = 4) -> list[int]:
    """Return one octave of MIDI pitches for the requested root and scale."""
    key = scale.strip().lower()
    if key not in SCALES:
        raise ValueError(f"Unknown scale {scale!r}. Available: {sorted(SCALES)}")
    base = (int(octave) + 1) * 12 + _root_semitone(root)
    return [base + interval for interval in SCALES[key] if 0 <= base + interval <= 127]


def build_chord(root_midi: int, quality: str = "triad_minor") -> list[int]:
    """Build chord MIDI pitches from a root pitch and named quality."""
    key = quality.strip().lower()
    if key not in CHORD_INTERVALS:
        raise ValueError(f"Unknown chord quality {quality!r}. Available: {sorted(CHORD_INTERVALS)}")
    return [int(root_midi) + offset for offset in CHORD_INTERVALS[key] if 0 <= int(root_midi) + offset <= 127]


def _resolve_numeral_chord(root: str, scale: str, numeral: str, octave: int) -> list[int]:
    clean = numeral.strip()
    is_seventh = clean.endswith("7")
    roman_part = clean[:-1] if is_seventh else clean
    is_dim = roman_part.endswith("o") or roman_part.endswith("°")
    if is_dim:
        roman_part = roman_part[:-1]

    upper_roman = roman_part.upper()
    if upper_roman not in _ROMAN_DEGREE_MAP:
        raise ValueError(f"Unsupported Roman numeral: {numeral!r}")

    degree = _ROMAN_DEGREE_MAP[upper_roman]
    base_scale = scale_pitches(root, scale, octave)
    # Build extended scale across 2 octaves for diatonic stacking (1, 3, 5, [7])
    extended = base_scale + [p + 12 for p in base_scale] + [p + 24 for p in base_scale]
    chord_root = extended[degree]

    if is_dim:
        quality = "half_dim7" if is_seventh else "dim"
        return build_chord(chord_root, quality)

    if len(base_scale) == 7:
        third = extended[degree + 2]
        fifth = extended[degree + 4]
        notes = [chord_root, third, fifth]
        if is_seventh:
            notes.append(extended[degree + 6])
        return [n for n in notes if 0 <= n <= 127]

    # Pentatonic / blues fallback using explicit major/minor casing
    is_minor = roman_part == roman_part.lower()
    if is_seventh:
        quality = "min7" if is_minor else "dom7"
    else:
        quality = "triad_minor" if is_minor else "triad_major"
    return build_chord(chord_root, quality)


def _voice_lead_chord(chord: list[int], prev_center: float | None) -> list[int]:
    """Shift chord inversions by octaves to minimize voice movement."""
    if prev_center is None or not chord:
        return list(chord)
    best = list(chord)
    best_dist = abs((sum(best) / len(best)) - prev_center)

    for idx in range(len(chord)):
        # Try shifting each tone +/- 12 semitones to compact voicing around prev_center
        candidate = sorted(
            chord[j] + (-12 if j >= idx else 0) for j in range(len(chord))
        )
        if all(0 <= n <= 127 for n in candidate):
            dist = abs((sum(candidate) / len(candidate)) - prev_center)
            if dist < best_dist:
                best = candidate
                best_dist = dist

        candidate_up = sorted(
            chord[j] + (12 if j <= idx else 0) for j in range(len(chord))
        )
        if all(0 <= n <= 127 for n in candidate_up):
            dist = abs((sum(candidate_up) / len(candidate_up)) - prev_center)
            if dist < best_dist:
                best = candidate_up
                best_dist = dist
    return best


def generate_progression(
    root: str,
    scale: str,
    numerals: list[str],
    octave: int = 4,
    beats_per_chord: float = 4.0,
    velocity: int = 86,
) -> list[NoteEvent]:
    """Generate voice-led chord progression NoteEvents from Roman numerals."""
    events: list[NoteEvent] = []
    prev_center: float | None = None
    for idx, numeral in enumerate(numerals):
        raw_chord = _resolve_numeral_chord(root, scale, numeral, octave)
        voiced = _voice_lead_chord(raw_chord, prev_center)
        if voiced:
            prev_center = sum(voiced) / len(voiced)
        start = idx * float(beats_per_chord)
        dur = max(0.25, float(beats_per_chord) * 0.96)
        for pitch in voiced:
            events.append(
                NoteEvent(
                    pitch=pitch,
                    start_beat=start,
                    duration_beats=dur,
                    velocity=velocity,
                )
            )
    return events


def generate_bassline_from_progression(
    root: str,
    scale: str,
    numerals: list[str],
    octave: int = 2,
    beats_per_chord: float = 4.0,
    velocity: int = 98,
) -> list[NoteEvent]:
    """Generate rhythmic root-and-octave bassline aligned to a chord progression."""
    events: list[NoteEvent] = []
    for idx, numeral in enumerate(numerals):
        chord = _resolve_numeral_chord(root, scale, numeral, octave)
        bass_root = chord[0]
        bar_start = idx * float(beats_per_chord)
        # Syncopated 8th-note groove inside each chord span
        step_offsets = [0.0, 1.5, 2.0, 3.0, 3.5]
        for step_idx, offset in enumerate(step_offsets):
            if offset >= beats_per_chord:
                continue
            if step_idx == 4:
                if bass_root + 12 <= 59:
                    pitch = bass_root + 12
                elif bass_root + 7 <= 59:
                    pitch = bass_root + 7
                else:
                    pitch = bass_root
            else:
                pitch = bass_root
            dur = min(0.45, beats_per_chord - offset)
            vel = velocity if step_idx in (0, 2) else max(1, velocity - 12)
            events.append(
                NoteEvent(
                    pitch=pitch,
                    start_beat=bar_start + offset,
                    duration_beats=dur,
                    velocity=vel,
                )
            )
    return events


def euclidean_rhythm(pulses: int, steps: int, rotation: int = 0) -> list[int]:
    """Bjorklund algorithm producing maximally even binary pulse patterns."""
    if steps <= 0:
        raise ValueError(f"steps must be > 0, got {steps}")
    if pulses < 0 or pulses > steps:
        raise ValueError(f"pulses must be in [0, {steps}], got {pulses}")
    if pulses == 0:
        return [0] * steps
    if pulses == steps:
        return [1] * steps

    pattern: list[int] = []
    counts: list[int] = []
    remainders: list[int] = [pulses]
    divisor = steps - pulses
    level = 0

    while True:
        counts.append(divisor // remainders[level])
        remainders.append(divisor % remainders[level])
        divisor = remainders[level]
        level += 1
        if remainders[level] <= 1:
            break
    counts.append(divisor)

    def _build(lv: int) -> None:
        if lv == -1:
            pattern.append(0)
        elif lv == -2:
            pattern.append(1)
        else:
            for _ in range(counts[lv]):
                _build(lv - 1)
            if remainders[lv] != 0:
                _build(lv - 2)

    _build(level)
    first_one = pattern.index(1)
    pattern = pattern[first_one:] + pattern[:first_one]
    if rotation:
        rot = rotation % steps
        pattern = pattern[-rot:] + pattern[:-rot]
    return pattern


def generate_drum_pattern(bars: int = 4, style: str = "electronic") -> list[NoteEvent]:
    """Generate General MIDI drum events (36 kick, 38 snare, 42 closed hat, 39 clap)."""
    if bars <= 0:
        raise ValueError(f"bars must be > 0, got {bars}")
    style_key = style.strip().lower()
    events: list[NoteEvent] = []

    if style_key == "trap":
        kick_steps = [1, 0, 0, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 0, 0]
        snare_steps = [0, 0, 0, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0]
        hat_steps = [1] * 16
        clap_steps = [0, 0, 0, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0]
    elif style_key == "breakbeat":
        kick_steps = euclidean_rhythm(3, 16, rotation=0)
        snare_steps = [0, 0, 0, 0, 1, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0]
        hat_steps = euclidean_rhythm(11, 16, rotation=1)
        clap_steps = [0] * 16
    else:
        # Four-on-the-floor electronic default
        kick_steps = [1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0]
        snare_steps = [0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0, 1, 0, 0, 0]
        hat_steps = [0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1, 0]
        clap_steps = [0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0, 1, 0, 0, 1]

    for bar in range(bars):
        bar_offset = bar * 4.0
        for step in range(16):
            beat = bar_offset + step * 0.25
            if kick_steps[step]:
                events.append(NoteEvent(pitch=36, start_beat=beat, duration_beats=0.25, velocity=115))
            if snare_steps[step]:
                events.append(NoteEvent(pitch=38, start_beat=beat, duration_beats=0.2, velocity=102))
            if hat_steps[step]:
                vel = 84 if step % 2 == 0 else 66
                events.append(NoteEvent(pitch=42, start_beat=beat, duration_beats=0.12, velocity=vel))
            if clap_steps[step]:
                events.append(NoteEvent(pitch=39, start_beat=beat, duration_beats=0.18, velocity=92))
    return events


def quantize_notes(notes: list[NoteEvent], grid_beats: float = 0.25) -> list[NoteEvent]:
    """Snap note start times to the nearest rhythmic grid."""
    if grid_beats <= 0:
        raise ValueError(f"grid_beats must be > 0, got {grid_beats}")
    return [
        NoteEvent(
            pitch=n.pitch,
            start_beat=max(0.0, round(n.start_beat / grid_beats) * grid_beats),
            duration_beats=n.duration_beats,
            velocity=n.velocity,
        )
        for n in notes
    ]


def humanize_notes(
    notes: list[NoteEvent],
    timing_jitter_beats: float = 0.015,
    velocity_jitter: int = 8,
    seed: int = 42,
) -> list[NoteEvent]:
    """Apply deterministic seeded micro-timing and velocity humanization."""
    rng = random.Random(seed)
    result: list[NoteEvent] = []
    for n in notes:
        dt = rng.uniform(-timing_jitter_beats, timing_jitter_beats)
        dv = rng.randint(-velocity_jitter, velocity_jitter)
        result.append(
            NoteEvent(
                pitch=n.pitch,
                start_beat=max(0.0, n.start_beat + dt),
                duration_beats=n.duration_beats,
                velocity=max(1, min(127, n.velocity + dv)),
            )
        )
    return result
