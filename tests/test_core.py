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
    MoveEffectCommand,
    RemoveEffectCommand,
    RemoveMidiClipCommand,
    RemoveTrackCommand,
    ReplaceClipNotesCommand,
    SetTempoCommand,
    SetTrackMixCommand,
    UpdateEffectCommand,
    UpdateMidiClipCommand,
    UpdateProjectCommand,
    UpdateTrackCommand,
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
            NoteEvent(pitch=60, start_beat=float("nan"), duration_beats=1.0)
        with self.assertRaises(ValueError):
            NoteEvent(pitch=60, start_beat=0.0, duration_beats=float("inf"))
        with self.assertRaises(ValueError):
            MidiClip(id="c1", name="Bad", start_beat=0.0, length_beats=float("inf"))
        with self.assertRaises(ValueError):
            EffectSpec(effect_type="gain", params={"gain_db": float("nan")})
        with self.assertRaises(ValueError):
            Track(id="t1", name="Bad", kind="invalid")
        with self.assertRaises(ValueError):
            Project(bpm=400.0)
        with self.assertRaises(ValueError):
            Project(bpm=float("nan"))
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

    def test_project_track_fx_and_clip_edit_commands(self) -> None:
        proj = Project(name="Original", bpm=120.0, key_root="A", scale="natural_minor", master_volume_db=-1.0)
        stack = CommandStack()

        stack.execute(
            UpdateProjectCommand(
                name="Edited Session",
                bpm=128.0,
                key_root="c#",
                scale="dorian",
                master_volume_db=-2.5,
            ),
            proj,
        )
        self.assertEqual(proj.name, "Edited Session")
        self.assertEqual(proj.bpm, 128.0)
        self.assertEqual(proj.key_root, "C#")
        self.assertEqual(proj.scale, "dorian")
        self.assertEqual(proj.master_volume_db, -2.5)

        stack.execute(AddTrackCommand(Track(id="lead", name="Lead", instrument="poly_saw")), proj)
        stack.execute(UpdateTrackCommand("lead", name="Pluck Lead", instrument="pluck_square"), proj)
        self.assertEqual(proj.get_track("lead").name, "Pluck Lead")
        self.assertEqual(proj.get_track("lead").instrument, "pluck_square")

        stack.execute(AddEffectCommand("lead", EffectSpec("highpass", {"cutoff_hz": 120.0})), proj)
        stack.execute(AddEffectCommand("lead", EffectSpec("reverb", {"room_size": 0.4, "wet_level": 0.25})), proj)
        stack.execute(
            UpdateEffectCommand("lead", fx_index=1, params={"wet_level": 0.5}, bypass=True),
            proj,
        )
        self.assertEqual(proj.get_track("lead").fx_chain[1].params["wet_level"], 0.5)
        self.assertEqual(proj.get_track("lead").fx_chain[1].params["room_size"], 0.4)
        self.assertTrue(proj.get_track("lead").fx_chain[1].bypass)

        stack.execute(MoveEffectCommand("lead", from_index=0, to_index=1), proj)
        self.assertEqual([fx.effect_type for fx in proj.get_track("lead").fx_chain], ["reverb", "highpass"])

        stack.execute(RemoveEffectCommand("lead", fx_index=0), proj)
        self.assertEqual([fx.effect_type for fx in proj.get_track("lead").fx_chain], ["highpass"])

        clip = MidiClip(
            id="c1",
            name="Hook",
            start_beat=0.0,
            length_beats=8.0,
            notes=[NoteEvent(60, 0.0, 1.0, 100)],
        )
        stack.execute(AddMidiClipCommand("lead", clip), proj)
        stack.execute(
            UpdateMidiClipCommand("lead", "c1", name="Hook Main", start_beat=4.0, length_beats=16.0),
            proj,
        )
        self.assertEqual(proj.get_track("lead").clips[0].name, "Hook Main")
        self.assertEqual(proj.get_track("lead").clips[0].start_beat, 4.0)
        self.assertEqual(proj.get_track("lead").clips[0].length_beats, 16.0)

        stack.execute(
            ReplaceClipNotesCommand(
                "lead",
                "c1",
                [NoteEvent(72, 0.0, 2.0, 110)],
                description="Transpose Hook +12",
            ),
            proj,
        )
        self.assertIn("Transpose Hook +12", stack.history_summary())

        stack.execute(RemoveMidiClipCommand("lead", "c1"), proj)
        self.assertEqual(len(proj.get_track("lead").clips), 0)

        # Full undo back to initial state
        while stack.undo(proj):
            pass
        self.assertEqual(proj.name, "Original")
        self.assertEqual(proj.bpm, 120.0)
        self.assertEqual(proj.key_root, "A")
        self.assertEqual(proj.scale, "natural_minor")
        self.assertEqual(proj.master_volume_db, -1.0)
        self.assertEqual(len(proj.tracks), 0)

        # Full redo restores every single mutation deterministically
        while stack.redo(proj):
            pass
        self.assertEqual(proj.name, "Edited Session")
        self.assertEqual(proj.get_track("lead").instrument, "pluck_square")
        self.assertEqual([fx.effect_type for fx in proj.get_track("lead").fx_chain], ["highpass"])
        self.assertEqual(len(proj.get_track("lead").clips), 0)

        # Invalid arguments and out-of-range indices raise cleanly and BatchCommand rolls back
        with self.assertRaises(ValueError):
            UpdateProjectCommand(bpm=float("nan"))
        with self.assertRaises(ValueError):
            UpdateProjectCommand(scale="unknown_scale")
        with self.assertRaises(ValueError):
            UpdateTrackCommand("lead", instrument="unknown_synth")
        with self.assertRaises(ValueError):
            UpdateEffectCommand("lead", fx_index=True, bypass=False)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            UpdateEffectCommand("lead", fx_index=0, params={"cutoff_hz": float("inf")})
        with self.assertRaises(ValueError):
            stack.execute(UpdateEffectCommand("lead", fx_index=99, bypass=True), proj)
        with self.assertRaises(ValueError):
            stack.execute(RemoveEffectCommand("lead", fx_index=-1), proj)
        with self.assertRaises(ValueError):
            stack.execute(MoveEffectCommand("lead", from_index=0, to_index=5), proj)

        batch = BatchCommand(
            "Batch rollback with new commands",
            [
                UpdateProjectCommand(bpm=140.0),
                UpdateTrackCommand("lead", name="Temp Name"),
                _FailingCommand(),
            ],
        )
        with self.assertRaises(RuntimeError):
            stack.execute(batch, proj)
        self.assertEqual(proj.bpm, 128.0)
        self.assertEqual(proj.get_track("lead").name, "Pluck Lead")


if __name__ == "__main__":
    unittest.main()
