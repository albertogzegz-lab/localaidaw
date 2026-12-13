"""Unit tests for vectorized DSP synth, FX chain, AudioEngine, and Tier-0 MixAnalyzer."""

from __future__ import annotations

import tempfile
import unittest
import wave
from pathlib import Path

import numpy as np

from pydaw.ai.copilot import DawCopilot
from pydaw.audio.analyzer import analyze_project_mix, analyze_stereo
from pydaw.audio.engine import AudioEngine
from pydaw.audio.fx import apply_fx_chain
from pydaw.core.commands import CommandStack
from pydaw.core.project import EffectSpec, MidiClip, NoteEvent, Project, Track


class TestAudioEngineAndAnalyzer(unittest.TestCase):
    def test_render_solo_mute_and_wav_midi_export(self) -> None:
        proj = Project(name="AudioSmoke", bpm=120.0, sample_rate=48000)
        stack = CommandStack()
        copilot = DawCopilot()
        engine = AudioEngine()

        stack.execute(copilot.compose_seed_arrangement(proj, style="electronic", bars=2), proj)
        master, stems = engine.render_project(proj)
        self.assertEqual(master.dtype, np.float32)
        self.assertEqual(master.ndim, 2)
        self.assertEqual(master.shape[1], 2)
        self.assertGreater(float(np.max(np.abs(master))), 0.01)
        self.assertEqual(len(stems), len(proj.tracks))

        # Soloing a single track silences others
        proj.get_track("sub_bass").solo = True
        _, solo_stems = engine.render_project(proj)
        self.assertEqual(float(np.max(np.abs(solo_stems["drums"]))), 0.0)
        self.assertGreater(float(np.max(np.abs(solo_stems["sub_bass"]))), 0.01)
        proj.get_track("sub_bass").solo = False

        with tempfile.TemporaryDirectory() as tmpdir:
            wav_path = engine.export_wav(proj, Path(tmpdir) / "out.wav")
            midi_path = engine.export_midi(proj, Path(tmpdir) / "out.mid")
            self.assertTrue(wav_path.exists())
            self.assertTrue(midi_path.exists())
            self.assertEqual(midi_path.read_bytes()[:4], b"MThd")
            with wave.open(str(wav_path), "rb") as wf:
                self.assertEqual(wf.getnchannels(), 2)
                self.assertEqual(wf.getframerate(), 48000)
                self.assertGreater(wf.getnframes(), 0)

    def test_fx_chain_and_mix_analyzer_diagnostics(self) -> None:
        sr = 48000
        t = np.arange(sr // 2, dtype=np.float32) / float(sr)
        # Loud 150 Hz sine wave intentionally driving low-mid mud and clipping
        sine = (1.5 * np.sin(2.0 * np.pi * 150.0 * t)).astype(np.float32)
        stereo = np.column_stack([sine, sine])

        metrics = analyze_stereo(stereo, sr)
        self.assertGreater(metrics.clipped_samples, 0)
        self.assertAlmostEqual(metrics.stereo_correlation, 1.0, places=2)

        attenuated = apply_fx_chain(
            stereo,
            [
                EffectSpec("highpass", {"cutoff_hz": 220.0}),
                EffectSpec("gain", {"gain_db": -12.0}),
            ],
            sr,
        )
        self.assertLess(float(np.max(np.abs(attenuated))), 0.6)

        proj = Project(
            name="MuddyProject",
            tracks=[
                Track(
                    id="lead",
                    name="Loud Low Sine",
                    instrument="poly_saw",
                    volume_db=6.0,
                    clips=[
                        MidiClip(
                            id="c1",
                            name="Low",
                            start_beat=0.0,
                            length_beats=4.0,
                            notes=[NoteEvent(48, 0.0, 4.0, 127)],
                        )
                    ],
                )
            ],
        )
        report = analyze_project_mix(proj, AudioEngine())
        self.assertGreater(len(report.diagnostics), 0)


if __name__ == "__main__":
    unittest.main()
