"""Unit tests for deterministic Tier-0 music theory and rhythm generators."""

from __future__ import annotations

import unittest

from pydaw.core.project import NoteEvent
from pydaw.core.theory import (
    build_chord,
    euclidean_rhythm,
    generate_bassline_from_progression,
    generate_drum_pattern,
    generate_progression,
    humanize_notes,
    midi_to_note_name,
    note_name_to_midi,
    quantize_notes,
    scale_pitches,
)


class TestMusicTheory(unittest.TestCase):
    def test_note_name_roundtrip_and_scales(self) -> None:
        self.assertEqual(note_name_to_midi("A4"), 69)
        self.assertEqual(note_name_to_midi("C4"), 60)
        self.assertEqual(midi_to_note_name(69), "A4")
        self.assertEqual(scale_pitches("A", "natural_minor", octave=4), [69, 71, 72, 74, 76, 77, 79])
        self.assertEqual(build_chord(60, "maj7"), [60, 64, 67, 71])

    def test_progression_and_bassline(self) -> None:
        chords = generate_progression("A", "natural_minor", ["i", "VI", "III", "VII"], octave=4)
        self.assertEqual(len(chords), 12)
        bass = generate_bassline_from_progression("A", "natural_minor", ["i", "VI", "III", "VII"], octave=2)
        self.assertGreaterEqual(len(bass), 16)
        self.assertTrue(all(n.pitch < 60 for n in bass))

    def test_euclidean_and_drums(self) -> None:
        tresillo = euclidean_rhythm(3, 8)
        self.assertEqual(sum(tresillo), 3)
        self.assertEqual(len(tresillo), 8)
        self.assertEqual(tresillo, [1, 0, 0, 1, 0, 0, 1, 0])

        drums = generate_drum_pattern(bars=2, style="electronic")
        pitches = {n.pitch for n in drums}
        self.assertTrue({36, 38, 42}.issubset(pitches))

    def test_quantize_and_deterministic_humanize(self) -> None:
        raw = [NoteEvent(60, 0.11, 0.5, 90), NoteEvent(62, 0.96, 0.5, 90)]
        quantized = quantize_notes(raw, grid_beats=0.25)
        self.assertEqual([n.start_beat for n in quantized], [0.0, 1.0])

        h1 = humanize_notes(quantized, seed=99)
        h2 = humanize_notes(quantized, seed=99)
        self.assertEqual([n.to_dict() for n in h1], [n.to_dict() for n in h2])


if __name__ == "__main__":
    unittest.main()
