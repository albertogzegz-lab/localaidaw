"""Integration tests for the Studio HTTP server endpoints and static security."""

from __future__ import annotations

import http.client
import json
import threading
import unittest
import urllib.error
import urllib.request
from typing import Any
from unittest.mock import patch

from pydaw.server.app import MAX_REQUEST_BYTES, DawStudioState, create_server


class TestStudioServer(unittest.TestCase):
    def setUp(self) -> None:
        self.state = DawStudioState()
        self.server = create_server(host="127.0.0.1", port=0, state=self.state)
        self.port = self.server.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2.0)

    def _req(self, method: str, path: str, payload: dict[str, Any] | None = None) -> tuple[int, bytes, str]:
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        headers = {"Content-Type": "application/json"} if payload is not None else {}
        req = urllib.request.Request(f"{self.base_url}{path}", data=data, headers=headers, method=method)
        try:
            with self.opener.open(req, timeout=5.0) as resp:
                return resp.status, resp.read(), resp.headers.get("Content-Type", "")
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read(), exc.headers.get("Content-Type", "")

    def test_health_static_capabilities_and_guards(self) -> None:
        status, body, _ = self._req("GET", "/api/health")
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body)["ok"])

        status_caps, caps_body, _ = self._req("GET", "/api/capabilities")
        self.assertEqual(status_caps, 200)
        caps = json.loads(caps_body)
        self.assertTrue(caps["ok"])
        self.assertIn("poly_saw", caps["instruments"])
        self.assertIn("reverb", caps["effect_types"])
        self.assertIn("highpass", caps["default_effect_params"])
        self.assertIn("natural_minor", caps["scales"])
        self.assertEqual(len(caps["roots"]), 12)

        status_html, html_body, _ = self._req("GET", "/")
        self.assertEqual(status_html, 200)
        self.assertIn(b"pydaw-ai Studio", html_body)

        status_pr, pr_body, pr_ct = self._req("GET", "/static/piano_roll.js")
        self.assertEqual(status_pr, 200)
        self.assertIn("javascript", pr_ct)
        self.assertIn(b"PianoRollEditor", pr_body)

        status_trav, _, _ = self._req("GET", "/static/../../pyproject.toml")
        self.assertEqual(status_trav, 404)

        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5.0)
        try:
            conn.putrequest("POST", "/api/commands/tempo")
            conn.putheader("Content-Type", "application/json")
            conn.putheader("Content-Length", str(MAX_REQUEST_BYTES + 64))
            conn.endheaders()
            resp = conn.getresponse()
            self.assertEqual(resp.status, 413)
        finally:
            conn.close()

    def test_seed_undo_redo_analyze_render_and_copilot(self) -> None:
        st, body, _ = self._req("POST", "/api/commands/seed", {"style": "electronic", "bars": 2})
        self.assertEqual(st, 200)
        data = json.loads(body)
        self.assertEqual(len(data["project"]["tracks"]), 4)
        self.assertTrue(data["can_undo"])

        # Analyze
        st_an, body_an, _ = self._req("POST", "/api/analyze", {})
        self.assertEqual(st_an, 200)
        an_data = json.loads(body_an)
        self.assertIn("master", an_data["report"])
        self.assertIn("suggested_plan", an_data)

        # Render WAV and export MIDI
        st_wav, wav_bytes, wav_ct = self._req("GET", "/api/render.wav")
        self.assertEqual(st_wav, 200)
        self.assertIn("audio/wav", wav_ct)
        self.assertEqual(wav_bytes[:4], b"RIFF")

        st_mid, mid_bytes, _ = self._req("GET", "/api/export.mid")
        self.assertEqual(st_mid, 200)
        self.assertEqual(mid_bytes[:4], b"MThd")

        # Undo & Redo
        st_u, body_u, _ = self._req("POST", "/api/undo", {})
        self.assertEqual(st_u, 200)
        self.assertEqual(len(json.loads(body_u)["project"]["tracks"]), 0)

        st_r, body_r, _ = self._req("POST", "/api/redo", {})
        self.assertEqual(st_r, 200)
        self.assertEqual(len(json.loads(body_r)["project"]["tracks"]), 4)

        # Copilot plan + apply
        mock_resp = {
            "summary": "Set tempo 128",
            "actions": [{"type": "set_tempo", "bpm": 128}],
        }
        with patch.object(self.state.copilot.client, "complete_json", return_value=mock_resp):
            st_cp, body_cp, _ = self._req("POST", "/api/copilot/plan", {"prompt": "128 bpm"})
        self.assertEqual(st_cp, 200)
        plan = json.loads(body_cp)["plan"]

        st_ap, body_ap, _ = self._req("POST", "/api/commands/apply-plan", {"plan": plan})
        self.assertEqual(st_ap, 200)
        self.assertEqual(json.loads(body_ap)["project"]["bpm"], 128.0)

    def test_tempo_project_tracks_fx_and_piano_roll_edit_apis(self) -> None:
        # 1. Tempo and project edits
        st, body, _ = self._req("POST", "/api/commands/tempo", {"bpm": 134.5})
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(body)["project"]["bpm"], 134.5)

        st, body, _ = self._req(
            "POST",
            "/api/commands/project",
            {"name": "Live Jam", "key_root": "D", "scale": "dorian", "master_volume_db": -2.0},
        )
        self.assertEqual(st, 200)
        proj = json.loads(body)["project"]
        self.assertEqual(proj["name"], "Live Jam")
        self.assertEqual(proj["key_root"], "D")
        self.assertEqual(proj["scale"], "dorian")
        self.assertEqual(proj["master_volume_db"], -2.0)

        # 2. Track add (with and without default clip), duplicate ID / bad instrument rejection
        st, body, _ = self._req(
            "POST",
            "/api/commands/tracks/add",
            {"name": "Lead Synth", "instrument": "poly_saw", "create_default_clip": True, "clip_length_beats": 8.0},
        )
        self.assertEqual(st, 200)
        added = json.loads(body)
        tid = added["track_id"]
        self.assertEqual(tid, "lead_synth")
        self.assertEqual(len(added["project"]["tracks"][0]["clips"]), 1)
        self.assertEqual(added["project"]["tracks"][0]["clips"][0]["length_beats"], 8.0)

        st_dup, _, _ = self._req(
            "POST",
            "/api/commands/tracks/add",
            {"track_id": "lead_synth", "name": "Dup", "instrument": "poly_saw"},
        )
        self.assertEqual(st_dup, 400)

        st_bad_inst, _, _ = self._req(
            "POST",
            "/api/commands/tracks/add",
            {"name": "Bad", "instrument": "invalid_synth"},
        )
        self.assertEqual(st_bad_inst, 400)

        st, body, _ = self._req(
            "POST",
            "/api/commands/tracks/add",
            {"name": "Bass", "instrument": "sub_bass", "create_default_clip": False},
        )
        self.assertEqual(st, 200)
        self.assertEqual(len(json.loads(body)["project"]["tracks"][1]["clips"]), 0)

        st, body, _ = self._req(
            "POST",
            "/api/commands/tracks/update",
            {"track_id": "lead_synth", "name": "Square Lead", "instrument": "pluck_square"},
        )
        self.assertEqual(st, 200)
        lead_track = json.loads(body)["project"]["tracks"][0]
        self.assertEqual(lead_track["name"], "Square Lead")
        self.assertEqual(lead_track["instrument"], "pluck_square")

        # 3. FX chain add, update, move, remove, and invalid guards
        st, body, _ = self._req(
            "POST",
            "/api/commands/fx/add",
            {"track_id": "lead_synth", "effect_type": "highpass", "params": {"cutoff_hz": 180.0}},
        )
        self.assertEqual(st, 200)
        st, body, _ = self._req(
            "POST",
            "/api/commands/fx/add",
            {"track_id": "lead_synth", "effect_type": "reverb"},
        )
        self.assertEqual(st, 200)
        fx_chain = json.loads(body)["project"]["tracks"][0]["fx_chain"]
        self.assertEqual([f["effect_type"] for f in fx_chain], ["highpass", "reverb"])
        self.assertIn("wet_level", fx_chain[1]["params"])

        st, body, _ = self._req(
            "POST",
            "/api/commands/fx/update",
            {"track_id": "lead_synth", "fx_index": 1, "params": {"wet_level": 0.45}, "bypass": True},
        )
        self.assertEqual(st, 200)
        fx1 = json.loads(body)["project"]["tracks"][0]["fx_chain"][1]
        self.assertEqual(fx1["params"]["wet_level"], 0.45)
        self.assertTrue(fx1["bypass"])

        st, body, _ = self._req(
            "POST",
            "/api/commands/fx/move",
            {"track_id": "lead_synth", "from_index": 0, "to_index": 1},
        )
        self.assertEqual(st, 200)
        self.assertEqual(
            [f["effect_type"] for f in json.loads(body)["project"]["tracks"][0]["fx_chain"]],
            ["reverb", "highpass"],
        )

        st, body, _ = self._req(
            "POST",
            "/api/commands/fx/remove",
            {"track_id": "lead_synth", "fx_index": 0},
        )
        self.assertEqual(st, 200)
        self.assertEqual(
            [f["effect_type"] for f in json.loads(body)["project"]["tracks"][0]["fx_chain"]],
            ["highpass"],
        )

        st_bad_fx, _, _ = self._req(
            "POST",
            "/api/commands/fx/update",
            {"track_id": "lead_synth", "fx_index": True, "bypass": False},
        )
        self.assertEqual(st_bad_fx, 400)
        st_oob_fx, _, _ = self._req(
            "POST",
            "/api/commands/fx/remove",
            {"track_id": "lead_synth", "fx_index": 99},
        )
        self.assertEqual(st_oob_fx, 400)

        # 4. Clips CRUD, Piano Roll notes, and Tier-0 transforms
        st, body, _ = self._req(
            "POST",
            "/api/commands/clips/add",
            {"track_id": "bass", "name": "Bass Riff", "start_beat": 0.0, "length_beats": 4.0},
        )
        self.assertEqual(st, 200)
        bass_cid = json.loads(body)["clip_id"]

        st, body, _ = self._req(
            "POST",
            "/api/commands/clips/update",
            {"track_id": "bass", "clip_id": bass_cid, "name": "Bass Riff A", "length_beats": 8.0},
        )
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(body)["project"]["tracks"][1]["clips"][0]["length_beats"], 8.0)

        # Replace notes with slightly off-grid timings
        raw_notes = [
            {"pitch": 38, "start_beat": 0.11, "duration_beats": 0.5, "velocity": 100},
            {"pitch": 45, "start_beat": 0.96, "duration_beats": 0.5, "velocity": 95},
        ]
        st, body, _ = self._req(
            "POST",
            "/api/commands/clips/notes",
            {"track_id": "bass", "clip_id": bass_cid, "notes": raw_notes},
        )
        self.assertEqual(st, 200)

        # Quantize
        st, body, _ = self._req(
            "POST",
            "/api/commands/clips/transform",
            {"track_id": "bass", "clip_id": bass_cid, "operation": "quantize", "grid_beats": 0.25},
        )
        self.assertEqual(st, 200)
        q_notes = json.loads(body)["project"]["tracks"][1]["clips"][0]["notes"]
        self.assertEqual([n["start_beat"] for n in q_notes], [0.0, 1.0])

        # Transpose +12
        st, body, _ = self._req(
            "POST",
            "/api/commands/clips/transform",
            {"track_id": "bass", "clip_id": bass_cid, "operation": "transpose", "semitones": 12},
        )
        self.assertEqual(st, 200)
        t_notes = json.loads(body)["project"]["tracks"][1]["clips"][0]["notes"]
        self.assertEqual([n["pitch"] for n in t_notes], [50, 57])

        # Humanize
        st, body, _ = self._req(
            "POST",
            "/api/commands/clips/transform",
            {"track_id": "bass", "clip_id": bass_cid, "operation": "humanize", "seed": 7},
        )
        self.assertEqual(st, 200)
        self.assertEqual(len(json.loads(body)["project"]["tracks"][1]["clips"][0]["notes"]), 2)

        # Render WAV and MIDI after edits
        st_wav, wav_bytes, _ = self._req("GET", "/api/render.wav")
        self.assertEqual(st_wav, 200)
        self.assertEqual(wav_bytes[:4], b"RIFF")

        st_mid, mid_bytes, _ = self._req("GET", "/api/export.mid")
        self.assertEqual(st_mid, 200)
        self.assertEqual(mid_bytes[:4], b"MThd")

        # Clip remove & Track remove + undo
        st, body, _ = self._req(
            "POST",
            "/api/commands/clips/remove",
            {"track_id": "bass", "clip_id": bass_cid},
        )
        self.assertEqual(st, 200)
        self.assertEqual(len(json.loads(body)["project"]["tracks"][1]["clips"]), 0)

        st, body, _ = self._req("POST", "/api/commands/tracks/remove", {"track_id": "bass"})
        self.assertEqual(st, 200)
        self.assertEqual(len(json.loads(body)["project"]["tracks"]), 1)

        st, body, _ = self._req("POST", "/api/undo", {})
        self.assertEqual(st, 200)
        self.assertEqual(len(json.loads(body)["project"]["tracks"]), 2)


if __name__ == "__main__":
    unittest.main()
