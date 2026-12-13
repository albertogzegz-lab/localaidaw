"""Unit tests for canonical Project serialization, validation, and CommandStack."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from pydaw.core.commands import (
    AddEffectCommand,
    AddMidiClipCommand,
    AddTrackCommand,
    BatchCommand,
    Command,
    CommandStack,
    RemoveTrackCommand,
    ReplaceClipNotesCommand,
    SetTempoCommand,
    SetTrackMixCommand,
)
from pydaw.core.project import EffectSpec, MidiClip, NoteEvent, Project, Track


class _FailingCommand(Command):
    description = "Failing test command"

    def execute(self, project: Project) -> None:
        raise RuntimeError("boom")

    def undo(self, project: Project) -> None:
        return


class TestCoreDomainAndCommands(unittest.TestCase):
    def test_validation_guards(self) -> None:
        with self.assertRaises(ValueError):
            NoteEvent(pitch=128, start_beat=0.0, duration_beats=1.0)
        with self.assertRaises(ValueError):
            NoteEvent(pitch=60, start_beat=-0.5, duration_beats=1.0)
        with self.assertRaises(ValueError):
            NoteEvent(pitch=60, start_beat=0.0, duration_beats=0.0)
        with self.assertRaises(ValueError):
            Track(id="t1", name="Bad", kind="invalid")
        with self.assertRaises(ValueError):
            Project(bpm=400.0)
        with self.assertRaises(ValueError):
            Project(sample_rate=12345)

    def test_project_roundtrip_json_and_compact_kv(self) -> None:
        clip = MidiClip(
            id="c1",
            name="Lead",
            start_beat=0.0,
            length_beats=4.0,
            notes=[NoteEvent(pitch=69, start_beat=0.0, duration_beats=1.0, velocity=95)],
        )
        track = Track(
            id="t_lead",
            name="Lead",
            instrument="poly_saw",
            volume_db=-4.0,
            pan=0.25,
            clips=[clip],
            fx_chain=[EffectSpec("highpass", {"cutoff_hz": 120.0})],
        )
        proj = Project(name="TestMix", bpm=124.0, tracks=[track])

        with tempfile.TemporaryDirectory() as tmpdir:
            out_file = Path(tmpdir) / "proj.json"
            proj.save_json(out_file)
            loaded = Project.load_json(out_file)

        self.assertEqual(loaded.to_dict(), proj.to_dict())
        kv = loaded.to_compact_kv()
        self.assertIn("project=TestMix", kv)
        self.assertIn("track id=t_lead", kv)

    def test_command_stack_undo_redo_and_batch_rollback(self) -> None:
        proj = Project(name="UndoTest", bpm=120.0)
        stack = CommandStack()

        track = Track(id="t1", name="Keys", instrument="sine_keys")
        clip = MidiClip(
            id="c1",
            name="Clip 1",
            start_beat=0.0,
            length_beats=4.0,
            notes=[NoteEvent(60, 0.0, 1.0, 90)],
        )

        stack.execute(AddTrackCommand(track), proj)
        stack.execute(AddMidiClipCommand("t1", clip), proj)
        stack.execute(SetTrackMixCommand("t1", volume_db=-6.0, pan=-0.5, mute=True), proj)
        stack.execute(AddEffectCommand("t1", EffectSpec("gain", {"gain_db": -1.0})), proj)
        stack.execute(SetTempoCommand(130.0), proj)
        stack.execute(
            ReplaceClipNotesCommand("t1", "c1", [NoteEvent(64, 0.0, 2.0, 100)]),
            proj,
        )

        self.assertEqual(proj.bpm, 130.0)
        self.assertEqual(proj.get_track("t1").clips[0].notes[0].pitch, 64)
        self.assertTrue(stack.can_undo)

        # Undo back to initial state
        while stack.undo(proj):
            pass
        self.assertEqual(len(proj.tracks), 0)
        self.assertEqual(proj.bpm, 120.0)
        self.assertTrue(stack.can_redo)

        # Redo all
        while stack.redo(proj):
            pass
        self.assertEqual(len(proj.tracks), 1)
        self.assertEqual(proj.bpm, 130.0)
        self.assertEqual(proj.get_track("t1").volume_db, -6.0)

        # Remove track and undo restores exact track
        stack.execute(RemoveTrackCommand("t1"), proj)
        self.assertEqual(len(proj.tracks), 0)
        stack.undo(proj)
        self.assertEqual(len(proj.tracks), 1)

        # Atomic BatchCommand rollback on exception
        batch = BatchCommand(
            "Atomic fail",
            [SetTempoCommand(145.0), _FailingCommand()],
        )
        with self.assertRaises(RuntimeError):
            stack.execute(batch, proj)
        self.assertEqual(proj.bpm, 130.0)


if __name__ == "__main__":
    unittest.main()
