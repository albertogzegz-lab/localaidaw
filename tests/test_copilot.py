"""Unit tests for ActionPlan validation, compilation, LocalAiClient, and DawCopilot."""

from __future__ import annotations

import unittest
from unittest.mock import patch

from pydaw.ai.client import LocalAiClient
from pydaw.ai.copilot import DawCopilot
from pydaw.ai.schemas import compile_action_plan, parse_action_plan
from pydaw.audio.engine import AudioEngine
from pydaw.core.commands import CommandStack
from pydaw.core.project import MidiClip, NoteEvent, Project, Track


class TestCopilotAndSchemas(unittest.TestCase):
    def test_loopback_security_and_invalid_schema_rejection(self) -> None:
        with self.assertRaises(ValueError):
            LocalAiClient(base_url="http://192.168.1.50:8765")
        with self.assertRaises(ValueError):
            LocalAiClient(base_url="https://example.com")

        # Out-of-range BPM or unsupported action rejected
        with self.assertRaises(ValueError):
            parse_action_plan({"summary": "bad", "actions": [{"type": "set_tempo", "bpm": 999}]})
        with self.assertRaises(ValueError):
            parse_action_plan({"summary": "bad", "actions": [{"type": "exec_shell", "cmd": "rm"}]})

    def test_compile_and_undo_mocked_tier1_plan(self) -> None:
        proj = Project(name="CopilotTest", bpm=120.0)
        stack = CommandStack()
        client = LocalAiClient()
        copilot = DawCopilot(client=client)

        mocked_payload = {
            "summary": "Add pluck lead with progression and bump tempo",
            "actions": [
                {"type": "set_tempo", "bpm": 126},
                {
                    "type": "add_track",
                    "track_id": "arp",
                    "name": "Arp Lead",
                    "instrument": "pluck_square",
                    "volume_db": -5.0,
                    "pan": 0.2,
                },
                {
                    "type": "generate_progression",
                    "track_id": "arp",
                    "numerals": ["i", "VI", "III", "VII"],
                    "octave": 4,
                    "beats_per_chord": 2.0,
                },
                {
                    "type": "add_effect",
                    "track_id": "arp",
                    "effect_type": "highpass",
                    "params": {"cutoff_hz": 180.0},
                },
            ],
        }

        with patch.object(client, "complete_json", return_value=mocked_payload):
            plan = copilot.plan_from_prompt(proj, "Add an arp track at 126 BPM")

        batch = compile_action_plan(plan, proj)
        stack.execute(batch, proj)
        self.assertEqual(proj.bpm, 126.0)
        self.assertEqual(len(proj.tracks), 1)
        self.assertEqual(proj.tracks[0].id, "arp")
        self.assertEqual(len(proj.tracks[0].clips[0].notes), 12)

        # Single undo reverts the entire AI batch cleanly
        self.assertTrue(stack.undo(proj))
        self.assertEqual(proj.bpm, 120.0)
        self.assertEqual(len(proj.tracks), 0)

    def test_tier0_mix_fix_proposal(self) -> None:
        proj = Project(
            name="HotMix",
            tracks=[
                Track(
                    id="lead",
                    name="Hot Lead",
                    instrument="poly_saw",
                    volume_db=4.0,
                    clips=[
                        MidiClip(
                            id="c1",
                            name="Chord",
                            start_beat=0.0,
                            length_beats=4.0,
                            notes=[
                                NoteEvent(48, 0.0, 4.0, 127),
                                NoteEvent(55, 0.0, 4.0, 127),
                            ],
                        )
                    ],
                )
            ],
        )
        copilot = DawCopilot()
        report, plan = copilot.propose_mix_fixes(proj, AudioEngine())
        self.assertGreater(len(report.diagnostics), 0)
        self.assertGreater(len(plan.actions), 0)


if __name__ == "__main__":
    unittest.main()
