"""Thread-safe Studio HTTP Server with REST API, in-memory WAV/MIDI export, and Vanilla UI."""

from __future__ import annotations

import json
import math
import mimetypes
import re
import threading
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from pydaw.ai.copilot import DawCopilot
from pydaw.ai.schemas import ActionPlan, compile_action_plan, parse_action_plan
from pydaw.audio.engine import AudioEngine
from pydaw.core.commands import (
    AddEffectCommand,
    AddMidiClipCommand,
    AddTrackCommand,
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
from pydaw.core.project import (
    ALLOWED_EFFECT_TYPES,
    ALLOWED_INSTRUMENTS,
    DEFAULT_EFFECT_PARAMS,
    UI_EFFECT_TYPES,
    EffectSpec,
    MidiClip,
    NoteEvent,
    Project,
    Track,
)
from pydaw.core.theory import SCALES, SEMITONE_TO_NAME, humanize_notes, quantize_notes

MAX_REQUEST_BYTES = 1024 * 1024  # 1 MiB
MAX_NOTES_PER_CLIP = 4096
STATIC_DIR = Path(__file__).resolve().parent / "static"


class _PayloadTooLargeError(Exception):
    """Raised when Content-Length or read body exceeds MAX_REQUEST_BYTES."""


def _parse_float(value: Any, field_name: str) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{field_name} must be a finite number, got bool")
    try:
        parsed = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field_name} must be a finite number, got {value!r}") from exc
    if not math.isfinite(parsed):
        raise ValueError(f"{field_name} must be finite, got {value!r}")
    return parsed


def _parse_int(value: Any, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{field_name} must be an integer, got {value!r}")
    return value


def _parse_bool(value: Any, field_name: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{field_name} must be a boolean, got {value!r}")
    return value


def _slugify_id(text: str, fallback: str = "item") -> str:
    slug = re.sub(r"[^a-z0-9_]+", "_", text.strip().lower()).strip("_")
    return slug or fallback


def _unique_id(base: str, existing: set[str]) -> str:
    candidate = base
    suffix = 2
    while candidate in existing:
        candidate = f"{base}_{suffix}"
        suffix += 1
    return candidate


def _parse_note_list(raw_notes: Any) -> list[NoteEvent]:
    if not isinstance(raw_notes, list):
        raise ValueError("notes must be a list of note objects")
    if len(raw_notes) > MAX_NOTES_PER_CLIP:
        raise ValueError(f"notes exceeds maximum length of {MAX_NOTES_PER_CLIP}")
    parsed: list[NoteEvent] = []
    for idx, item in enumerate(raw_notes):
        if not isinstance(item, dict):
            raise ValueError(f"notes[{idx}] must be an object")
        if "pitch" not in item or "start_beat" not in item or "duration_beats" not in item:
            raise ValueError(f"notes[{idx}] requires pitch, start_beat, and duration_beats")
        pitch = _parse_int(item["pitch"], f"notes[{idx}].pitch")
        start_beat = _parse_float(item["start_beat"], f"notes[{idx}].start_beat")
        duration_beats = _parse_float(item["duration_beats"], f"notes[{idx}].duration_beats")
        vel_raw = item.get("velocity", 100)
        velocity = _parse_int(vel_raw, f"notes[{idx}].velocity")
        parsed.append(
            NoteEvent(
                pitch=pitch,
                start_beat=start_beat,
                duration_beats=duration_beats,
                velocity=velocity,
            )
        )
    return parsed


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
            if path == "/api/capabilities":
                self._send_json(
                    {
                        "ok": True,
                        "instruments": sorted(ALLOWED_INSTRUMENTS),
                        "effect_types": list(UI_EFFECT_TYPES),
                        "default_effect_params": {
                            k: dict(v) for k, v in DEFAULT_EFFECT_PARAMS.items()
                        },
                        "scales": sorted(SCALES.keys()),
                        "roots": list(SEMITONE_TO_NAME),
                    }
                )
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
                self.close_connection = True
                self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
                return
            except (ValueError, json.JSONDecodeError) as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return

            try:
                if path == "/api/commands/seed":
                    style = str(body.get("style", "electronic"))
                    bars = _parse_int(body.get("bars", 4), "bars")
                    with state.lock:
                        cmd = state.copilot.compose_seed_arrangement(state.project, style=style, bars=bars)
                        state.stack.execute(cmd, state.project)
                        snap = state.snapshot()
                    self._send_json({"ok": True, "executed": cmd.description, **snap})
                    return

                if path == "/api/commands/tempo":
                    if "bpm" not in body or body["bpm"] is None:
                        raise ValueError("bpm is required")
                    bpm = _parse_float(body["bpm"], "bpm")
                    cmd = SetTempoCommand(bpm)
                    with state.lock:
                        state.stack.execute(cmd, state.project)
                        snap = state.snapshot()
                    self._send_json({"ok": True, "executed": cmd.description, **snap})
                    return

                if path == "/api/commands/project":
                    name = body.get("name")
                    bpm = _parse_float(body["bpm"], "bpm") if body.get("bpm") is not None else None
                    key_root = body.get("key_root")
                    scale = body.get("scale")
                    master_volume_db = (
                        _parse_float(body["master_volume_db"], "master_volume_db")
                        if body.get("master_volume_db") is not None
                        else None
                    )
                    cmd = UpdateProjectCommand(
                        name=str(name) if name is not None else None,
                        bpm=bpm,
                        key_root=str(key_root) if key_root is not None else None,
                        scale=str(scale) if scale is not None else None,
                        master_volume_db=master_volume_db,
                    )
                    with state.lock:
                        state.stack.execute(cmd, state.project)
                        snap = state.snapshot()
                    self._send_json({"ok": True, "executed": cmd.description, **snap})
                    return

                if path == "/api/commands/tracks/add":
                    raw_name = body.get("name")
                    name = str(raw_name).strip() if raw_name is not None else ""
                    if not name:
                        raise ValueError("name is required")
                    instrument = str(body.get("instrument", "poly_saw")).strip().lower()
                    if instrument not in ALLOWED_INSTRUMENTS:
                        raise ValueError(
                            f"Unsupported instrument {instrument!r}. Available: {sorted(ALLOWED_INSTRUMENTS)}"
                        )
                    kind = str(body.get("kind", "midi")).strip().lower()
                    volume_db = _parse_float(body.get("volume_db", -4.0), "volume_db")
                    pan = _parse_float(body.get("pan", 0.0), "pan")
                    create_default_clip = (
                        _parse_bool(body["create_default_clip"], "create_default_clip")
                        if "create_default_clip" in body and body["create_default_clip"] is not None
                        else False
                    )
                    clip_length_beats = _parse_float(
                        body.get("clip_length_beats", 16.0), "clip_length_beats"
                    )
                    explicit_tid = body.get("track_id")
                    explicit_tid_clean = (
                        str(explicit_tid).strip() if explicit_tid is not None else ""
                    )

                    with state.lock:
                        existing_ids = {t.id for t in state.project.tracks}
                        tid = (
                            explicit_tid_clean
                            if explicit_tid_clean
                            else _unique_id(_slugify_id(name, "track"), existing_ids)
                        )
                        clips: list[MidiClip] = []
                        if create_default_clip:
                            clips.append(
                                MidiClip(
                                    id=f"{tid}_clip_1",
                                    name=f"{name} Clip 1",
                                    start_beat=0.0,
                                    length_beats=clip_length_beats,
                                    notes=[],
                                )
                            )
                        track = Track(
                            id=tid,
                            name=name,
                            kind=kind,
                            instrument=instrument,
                            volume_db=volume_db,
                            pan=pan,
                            clips=clips,
                        )
                        cmd = AddTrackCommand(track)
                        state.stack.execute(cmd, state.project)
                        snap = state.snapshot()
                    self._send_json(
                        {"ok": True, "executed": cmd.description, "track_id": track.id, **snap}
                    )
                    return

                if path == "/api/commands/tracks/update":
                    track_id = str(body.get("track_id", "")).strip()
                    if not track_id:
                        raise ValueError("track_id is required")
                    name = str(body["name"]) if body.get("name") is not None else None
                    instrument = (
                        str(body["instrument"]) if body.get("instrument") is not None else None
                    )
                    cmd = UpdateTrackCommand(track_id=track_id, name=name, instrument=instrument)
                    with state.lock:
                        state.stack.execute(cmd, state.project)
                        snap = state.snapshot()
                    self._send_json({"ok": True, "executed": cmd.description, **snap})
                    return

                if path == "/api/commands/tracks/remove":
                    track_id = str(body.get("track_id", "")).strip()
                    if not track_id:
                        raise ValueError("track_id is required")
                    cmd = RemoveTrackCommand(track_id)
                    with state.lock:
                        state.stack.execute(cmd, state.project)
                        snap = state.snapshot()
                    self._send_json({"ok": True, "executed": cmd.description, **snap})
                    return

                if path == "/api/commands/mix":
                    track_id = str(body.get("track_id", "")).strip()
                    if not track_id:
                        raise ValueError("track_id is required")
                    volume_db = (
                        _parse_float(body["volume_db"], "volume_db")
                        if body.get("volume_db") is not None
                        else None
                    )
                    pan = (
                        _parse_float(body["pan"], "pan")
                        if body.get("pan") is not None
                        else None
                    )
                    mute = (
                        _parse_bool(body["mute"], "mute")
                        if body.get("mute") is not None
                        else None
                    )
                    solo = (
                        _parse_bool(body["solo"], "solo")
                        if body.get("solo") is not None
                        else None
                    )
                    cmd = SetTrackMixCommand(
                        track_id=track_id,
                        volume_db=volume_db,
                        pan=pan,
                        mute=mute,
                        solo=solo,
                    )
                    with state.lock:
                        state.stack.execute(cmd, state.project)
                        snap = state.snapshot()
                    self._send_json({"ok": True, "executed": cmd.description, **snap})
                    return

                if path == "/api/commands/fx/add":
                    track_id = str(body.get("track_id", "")).strip()
                    if not track_id:
                        raise ValueError("track_id is required")
                    effect_type = str(body.get("effect_type", "")).strip().lower()
                    if effect_type not in ALLOWED_EFFECT_TYPES:
                        raise ValueError(
                            f"Unsupported effect_type {effect_type!r}. Available: {sorted(ALLOWED_EFFECT_TYPES)}"
                        )
                    raw_params = body.get("params")
                    user_params: dict[str, float] = {}
                    if raw_params is not None:
                        if not isinstance(raw_params, dict):
                            raise ValueError("params must be an object")
                        user_params = {
                            str(k): _parse_float(v, f"params[{k!r}]")
                            for k, v in raw_params.items()
                        }
                    bypass = (
                        _parse_bool(body["bypass"], "bypass")
                        if "bypass" in body and body["bypass"] is not None
                        else False
                    )
                    merged_params = {**DEFAULT_EFFECT_PARAMS.get(effect_type, {}), **user_params}
                    plugin_path = (
                        str(body["plugin_path"]) if body.get("plugin_path") is not None else None
                    )
                    cmd = AddEffectCommand(
                        track_id=track_id,
                        effect=EffectSpec(
                            effect_type=effect_type,
                            params=merged_params,
                            bypass=bypass,
                            plugin_path=plugin_path,
                        ),
                    )
                    with state.lock:
                        state.stack.execute(cmd, state.project)
                        snap = state.snapshot()
                    self._send_json({"ok": True, "executed": cmd.description, **snap})
                    return

                if path == "/api/commands/fx/update":
                    track_id = str(body.get("track_id", "")).strip()
                    if not track_id:
                        raise ValueError("track_id is required")
                    fx_index = _parse_int(body.get("fx_index"), "fx_index")
                    raw_params = body.get("params")
                    params: dict[str, float] | None = None
                    if raw_params is not None:
                        if not isinstance(raw_params, dict):
                            raise ValueError("params must be an object")
                        params = {
                            str(k): _parse_float(v, f"params[{k!r}]")
                            for k, v in raw_params.items()
                        }
                    bypass = (
                        _parse_bool(body["bypass"], "bypass")
                        if "bypass" in body and body["bypass"] is not None
                        else None
                    )
                    replace_params = (
                        _parse_bool(body["replace_params"], "replace_params")
                        if "replace_params" in body and body["replace_params"] is not None
                        else False
                    )
                    cmd = UpdateEffectCommand(
                        track_id=track_id,
                        fx_index=fx_index,
                        params=params,
                        bypass=bypass,
                        replace_params=replace_params,
                    )
                    with state.lock:
                        state.stack.execute(cmd, state.project)
                        snap = state.snapshot()
                    self._send_json({"ok": True, "executed": cmd.description, **snap})
                    return

                if path == "/api/commands/fx/remove":
                    track_id = str(body.get("track_id", "")).strip()
                    if not track_id:
                        raise ValueError("track_id is required")
                    fx_index = _parse_int(body.get("fx_index"), "fx_index")
                    cmd = RemoveEffectCommand(track_id=track_id, fx_index=fx_index)
                    with state.lock:
                        state.stack.execute(cmd, state.project)
                        snap = state.snapshot()
                    self._send_json({"ok": True, "executed": cmd.description, **snap})
                    return

                if path == "/api/commands/fx/move":
                    track_id = str(body.get("track_id", "")).strip()
                    if not track_id:
                        raise ValueError("track_id is required")
                    from_index = _parse_int(body.get("from_index"), "from_index")
                    to_index = _parse_int(body.get("to_index"), "to_index")
                    cmd = MoveEffectCommand(
                        track_id=track_id, from_index=from_index, to_index=to_index
                    )
                    with state.lock:
                        state.stack.execute(cmd, state.project)
                        snap = state.snapshot()
                    self._send_json({"ok": True, "executed": cmd.description, **snap})
                    return

                if path == "/api/commands/clips/add":
                    track_id = str(body.get("track_id", "")).strip()
                    if not track_id:
                        raise ValueError("track_id is required")
                    start_beat = _parse_float(body.get("start_beat", 0.0), "start_beat")
                    length_beats = _parse_float(body.get("length_beats", 16.0), "length_beats")
                    notes = (
                        _parse_note_list(body["notes"])
                        if "notes" in body and body["notes"] is not None
                        else []
                    )
                    raw_name = body.get("name")
                    explicit_cid = body.get("clip_id")
                    explicit_cid_clean = (
                        str(explicit_cid).strip() if explicit_cid is not None else ""
                    )

                    with state.lock:
                        track = state.project.get_track(track_id)
                        existing_cids = {c.id for c in track.clips}
                        clip_name = (
                            str(raw_name).strip()
                            if raw_name is not None and str(raw_name).strip()
                            else f"{track.name} Clip {len(track.clips) + 1}"
                        )
                        cid = (
                            explicit_cid_clean
                            if explicit_cid_clean
                            else _unique_id(f"{track_id}_clip_{len(track.clips) + 1}", existing_cids)
                        )
                        clip = MidiClip(
                            id=cid,
                            name=clip_name,
                            start_beat=start_beat,
                            length_beats=length_beats,
                            notes=notes,
                        )
                        cmd = AddMidiClipCommand(track_id, clip)
                        state.stack.execute(cmd, state.project)
                        snap = state.snapshot()
                    self._send_json(
                        {"ok": True, "executed": cmd.description, "clip_id": clip.id, **snap}
                    )
                    return

                if path == "/api/commands/clips/update":
                    track_id = str(body.get("track_id", "")).strip()
                    clip_id = str(body.get("clip_id", "")).strip()
                    if not track_id or not clip_id:
                        raise ValueError("track_id and clip_id are required")
                    name = str(body["name"]) if body.get("name") is not None else None
                    start_beat = (
                        _parse_float(body["start_beat"], "start_beat")
                        if body.get("start_beat") is not None
                        else None
                    )
                    length_beats = (
                        _parse_float(body["length_beats"], "length_beats")
                        if body.get("length_beats") is not None
                        else None
                    )
                    cmd = UpdateMidiClipCommand(
                        track_id=track_id,
                        clip_id=clip_id,
                        name=name,
                        start_beat=start_beat,
                        length_beats=length_beats,
                    )
                    with state.lock:
                        state.stack.execute(cmd, state.project)
                        snap = state.snapshot()
                    self._send_json({"ok": True, "executed": cmd.description, **snap})
                    return

                if path == "/api/commands/clips/remove":
                    track_id = str(body.get("track_id", "")).strip()
                    clip_id = str(body.get("clip_id", "")).strip()
                    if not track_id or not clip_id:
                        raise ValueError("track_id and clip_id are required")
                    cmd = RemoveMidiClipCommand(track_id=track_id, clip_id=clip_id)
                    with state.lock:
                        state.stack.execute(cmd, state.project)
                        snap = state.snapshot()
                    self._send_json({"ok": True, "executed": cmd.description, **snap})
                    return

                if path == "/api/commands/clips/notes":
                    track_id = str(body.get("track_id", "")).strip()
                    clip_id = str(body.get("clip_id", "")).strip()
                    if not track_id or not clip_id:
                        raise ValueError("track_id and clip_id are required")
                    if "notes" not in body:
                        raise ValueError("notes is required")
                    parsed_notes = _parse_note_list(body["notes"])
                    cmd = ReplaceClipNotesCommand(track_id=track_id, clip_id=clip_id, notes=parsed_notes)
                    with state.lock:
                        state.stack.execute(cmd, state.project)
                        snap = state.snapshot()
                    self._send_json({"ok": True, "executed": cmd.description, **snap})
                    return

                if path == "/api/commands/clips/transform":
                    track_id = str(body.get("track_id", "")).strip()
                    clip_id = str(body.get("clip_id", "")).strip()
                    operation = str(body.get("operation", "")).strip().lower()
                    if not track_id or not clip_id or not operation:
                        raise ValueError("track_id, clip_id, and operation are required")

                    with state.lock:
                        track = state.project.get_track(track_id)
                        target_clip = next((c for c in track.clips if c.id == clip_id), None)
                        if target_clip is None:
                            raise KeyError(f"Clip not found: {clip_id!r} on track {track_id!r}")

                        if operation == "quantize":
                            grid_beats = _parse_float(body.get("grid_beats", 0.25), "grid_beats")
                            transformed = quantize_notes(target_clip.notes, grid_beats=grid_beats)
                            desc = f"Quantize {track_id}/{clip_id} ({grid_beats:g} beats)"
                        elif operation == "humanize":
                            timing_jitter = _parse_float(
                                body.get("timing_jitter_beats", 0.015), "timing_jitter_beats"
                            )
                            if not 0.0 <= timing_jitter <= 0.5:
                                raise ValueError("timing_jitter_beats must be in [0.0, 0.5]")
                            velocity_jitter = _parse_int(
                                body.get("velocity_jitter", 8), "velocity_jitter"
                            )
                            if not 0 <= velocity_jitter <= 64:
                                raise ValueError("velocity_jitter must be in [0, 64]")
                            seed = _parse_int(body.get("seed", 42), "seed")
                            transformed = humanize_notes(
                                target_clip.notes,
                                timing_jitter_beats=timing_jitter,
                                velocity_jitter=velocity_jitter,
                                seed=seed,
                            )
                            desc = f"Humanize {track_id}/{clip_id}"
                        elif operation == "transpose":
                            semitones = _parse_int(body.get("semitones", 0), "semitones")
                            if not -48 <= semitones <= 48:
                                raise ValueError(f"semitones must be in [-48, 48], got {semitones}")
                            transformed = [
                                NoteEvent(
                                    pitch=max(0, min(127, n.pitch + semitones)),
                                    start_beat=n.start_beat,
                                    duration_beats=n.duration_beats,
                                    velocity=n.velocity,
                                )
                                for n in target_clip.notes
                            ]
                            desc = f"Transpose {track_id}/{clip_id} ({semitones:+d} st)"
                        else:
                            raise ValueError(f"Unsupported transform operation: {operation!r}")

                        cmd = ReplaceClipNotesCommand(
                            track_id=track_id,
                            clip_id=clip_id,
                            notes=transformed,
                            description=desc,
                        )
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
            except (ValueError, KeyError, IndexError) as exc:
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
