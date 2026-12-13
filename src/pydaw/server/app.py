"""Thread-safe Studio HTTP Server with REST API, in-memory WAV/MIDI export, and Vanilla UI."""

from __future__ import annotations

import json
import mimetypes
import threading
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from pydaw.ai.copilot import DawCopilot
from pydaw.ai.schemas import ActionPlan, compile_action_plan, parse_action_plan
from pydaw.audio.engine import AudioEngine
from pydaw.core.commands import CommandStack, SetTrackMixCommand
from pydaw.core.project import Project

MAX_REQUEST_BYTES = 1024 * 1024  # 1 MiB
STATIC_DIR = Path(__file__).resolve().parent / "static"


class _PayloadTooLargeError(Exception):
    """Raised when Content-Length or read body exceeds MAX_REQUEST_BYTES."""


class DawStudioState:
    """Thread-safe container holding canonical Project, CommandStack, Engine, and Copilot."""

    def __init__(
        self,
        project: Project | None = None,
        stack: CommandStack | None = None,
        engine: AudioEngine | None = None,
        copilot: DawCopilot | None = None,
    ) -> None:
        self.lock = threading.Lock()
        self.project = project or Project(name="Sovereign Session", bpm=122.0)
        self.stack = stack or CommandStack()
        self.engine = engine or AudioEngine()
        self.copilot = copilot or DawCopilot()

    def snapshot(self) -> dict[str, Any]:
        return {
            "project": self.project.to_dict(),
            "can_undo": self.stack.can_undo,
            "can_redo": self.stack.can_redo,
            "history": self.stack.history_summary(),
        }


def _make_handler(state: DawStudioState) -> type[BaseHTTPRequestHandler]:
    class StudioHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            # Keep server stdout clean during test suites and CLI usage
            return

        def _send_bytes(
            self,
            data: bytes,
            content_type: str,
            status: HTTPStatus = HTTPStatus.OK,
            extra_headers: dict[str, str] | None = None,
        ) -> None:
            self.send_response(int(status))
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            if extra_headers:
                for k, v in extra_headers.items():
                    self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)

        def _send_json(self, payload: dict[str, Any], status: HTTPStatus = HTTPStatus.OK) -> None:
            body = json.dumps(payload).encode("utf-8")
            self._send_bytes(body, "application/json; charset=utf-8", status=status)

        def _read_json_body(self) -> dict[str, Any]:
            raw_len = self.headers.get("Content-Length", "0").strip()
            try:
                content_length = int(raw_len)
            except ValueError as exc:
                raise ValueError("Invalid Content-Length header") from exc
            if content_length < 0:
                raise ValueError("Negative Content-Length header")
            if content_length > MAX_REQUEST_BYTES:
                raise _PayloadTooLargeError(f"Request body exceeds {MAX_REQUEST_BYTES} bytes")
            if content_length == 0:
                return {}
            data = self.rfile.read(content_length)
            if len(data) > MAX_REQUEST_BYTES:
                raise _PayloadTooLargeError(f"Request body exceeds {MAX_REQUEST_BYTES} bytes")
            if not data.strip():
                return {}
            parsed = json.loads(data.decode("utf-8"))
            if not isinstance(parsed, dict):
                raise ValueError("JSON body must be an object")
            return parsed

        def _serve_static(self, rel_path: str) -> None:
            clean = urllib.parse.unquote(rel_path).lstrip("/")
            if not clean:
                clean = "index.html"
            candidate = (STATIC_DIR / clean).resolve()
            static_root = STATIC_DIR.resolve()
            if not candidate.is_relative_to(static_root) or not candidate.is_file():
                self._send_json({"error": "Not found"}, status=HTTPStatus.NOT_FOUND)
                return
            mime, _ = mimetypes.guess_type(str(candidate))
            ctype = mime or "application/octet-stream"
            if ctype.startswith("text/") or ctype in {"application/javascript", "application/json"}:
                ctype = f"{ctype}; charset=utf-8"
            self._send_bytes(candidate.read_bytes(), ctype, status=HTTPStatus.OK)

        def do_GET(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path

            if path == "/":
                self._serve_static("index.html")
                return
            if path.startswith("/static/"):
                self._serve_static(path[len("/static/") :])
                return
            if path == "/api/health":
                self._send_json({"ok": True, "service": "pydaw-ai"})
                return
            if path == "/api/project":
                with state.lock:
                    snap = state.snapshot()
                self._send_json({"ok": True, **snap})
                return
            if path == "/api/render.wav":
                with state.lock:
                    master, _ = state.engine.render_project(state.project)
                    wav_bytes = state.engine.encode_wav_bytes(master, state.project.sample_rate)
                self._send_bytes(
                    wav_bytes,
                    "audio/wav",
                    extra_headers={"Content-Disposition": 'inline; filename="pydaw_render.wav"'},
                )
                return
            if path == "/api/export.mid":
                with state.lock:
                    midi_bytes = state.engine.encode_midi_bytes(state.project)
                self._send_bytes(
                    midi_bytes,
                    "audio/midi",
                    extra_headers={"Content-Disposition": 'attachment; filename="pydaw_project.mid"'},
                )
                return

            self._send_json({"error": "Endpoint not found"}, status=HTTPStatus.NOT_FOUND)

        def do_POST(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            try:
                body = self._read_json_body()
            except _PayloadTooLargeError as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
                return
            except (ValueError, json.JSONDecodeError) as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return

            try:
                if path == "/api/commands/seed":
                    style = str(body.get("style", "electronic"))
                    bars = int(body.get("bars", 4))
                    with state.lock:
                        cmd = state.copilot.compose_seed_arrangement(state.project, style=style, bars=bars)
                        state.stack.execute(cmd, state.project)
                        snap = state.snapshot()
                    self._send_json({"ok": True, "executed": cmd.description, **snap})
                    return

                if path == "/api/commands/mix":
                    track_id = str(body.get("track_id", "")).strip()
                    if not track_id:
                        raise ValueError("track_id is required")
                    cmd = SetTrackMixCommand(
                        track_id=track_id,
                        volume_db=body.get("volume_db"),
                        pan=body.get("pan"),
                        mute=body.get("mute"),
                        solo=body.get("solo"),
                    )
                    with state.lock:
                        state.stack.execute(cmd, state.project)
                        snap = state.snapshot()
                    self._send_json({"ok": True, "executed": cmd.description, **snap})
                    return

                if path == "/api/commands/apply-plan":
                    plan_obj = body.get("plan", body)
                    plan: ActionPlan = parse_action_plan(plan_obj, source=str(plan_obj.get("source", "api")))
                    with state.lock:
                        cmd = compile_action_plan(plan, state.project)
                        state.stack.execute(cmd, state.project)
                        snap = state.snapshot()
                    self._send_json({"ok": True, "executed": cmd.description, **snap})
                    return

                if path == "/api/undo":
                    with state.lock:
                        changed = state.stack.undo(state.project)
                        snap = state.snapshot()
                    self._send_json({"ok": True, "changed": changed, **snap})
                    return

                if path == "/api/redo":
                    with state.lock:
                        changed = state.stack.redo(state.project)
                        snap = state.snapshot()
                    self._send_json({"ok": True, "changed": changed, **snap})
                    return

                if path == "/api/analyze":
                    with state.lock:
                        report, plan = state.copilot.propose_mix_fixes(state.project, state.engine)
                    self._send_json(
                        {
                            "ok": True,
                            "report": report.to_dict(),
                            "suggested_plan": plan.to_dict(),
                        }
                    )
                    return

                if path == "/api/copilot/plan":
                    prompt = str(body.get("prompt", "")).strip()
                    if not prompt:
                        raise ValueError("prompt is required")
                    include_mix = bool(body.get("include_mix", True))
                    with state.lock:
                        report = None
                        if include_mix and state.project.tracks:
                            report, _ = state.copilot.propose_mix_fixes(state.project, state.engine)
                        plan = state.copilot.plan_from_prompt(state.project, prompt=prompt, mix_report=report)
                    self._send_json({"ok": True, "plan": plan.to_dict()})
                    return

                self._send_json({"ok": False, "error": "Endpoint not found"}, status=HTTPStatus.NOT_FOUND)
            except (ValueError, KeyError) as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
            except RuntimeError as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.BAD_GATEWAY)

    return StudioHandler


def create_server(
    host: str = "127.0.0.1",
    port: int = 8780,
    state: DawStudioState | None = None,
) -> ThreadingHTTPServer:
    """Create the Studio ThreadingHTTPServer bound to loopback by default."""
    studio_state = state or DawStudioState()
    handler_cls = _make_handler(studio_state)
    server = ThreadingHTTPServer((host, int(port)), handler_cls)
    server.daemon_threads = True
    return server
