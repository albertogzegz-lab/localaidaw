"""Integration tests for the Studio HTTP server endpoints and static security."""

from __future__ import annotations

import json
import threading
import unittest
import urllib.error
import urllib.request
from typing import Any
from unittest.mock import patch

from pydaw.server.app import DawStudioState, create_server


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

    def test_health_static_and_traversal_guard(self) -> None:
        status, body, ctype = self._req("GET", "/api/health")
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body)["ok"])

        status_html, html_body, _ = self._req("GET", "/")
        self.assertEqual(status_html, 200)
        self.assertIn(b"pydaw-ai Studio", html_body)

        status_trav, _, _ = self._req("GET", "/static/../../pyproject.toml")
        self.assertEqual(status_trav, 404)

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


if __name__ == "__main__":
    unittest.main()
