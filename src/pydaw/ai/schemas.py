"""Strict ActionPlan schema validation and BatchCommand compilation."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

from pydaw.core.commands import (
    AddEffectCommand,
    AddMidiClipCommand,
    AddTrackCommand,
    BatchCommand,
    Command,
    SetTempoCommand,
    SetTrackMixCommand,
)
from pydaw.core.project import EffectSpec, MidiClip, Project, Track
from pydaw.core.theory import (
    SCALES,
    generate_bassline_from_progression,
    generate_drum_pattern,
    generate_progression,
)

ALLOWED_ACTION_TYPES = frozenset(
    {
        "add_track",
        "generate_progression",
        "generate_bassline",
        "generate_drums",
        "set_mix",
        "add_effect",
        "set_tempo",
    }
)

ALLOWED_EFFECT_TYPES = frozenset(
    {"highpass", "lowpass", "compressor", "reverb", "delay", "gain", "limiter", "soft_clip", "vst3"}
)

ALLOWED_INSTRUMENTS = frozenset(
    {"poly_saw", "warm_pad", "sub_bass", "pluck_square", "sine_keys", "drums"}
)


@dataclass
class ActionPlan:
    """Validated symbolic DAW action plan emitted by Tier-0 rules or Tier-1 SLM."""

    summary: str
    actions: list[dict[str, Any]]
    source: str = "tier0"

    def to_dict(self) -> dict[str, Any]:
        return {
            "summary": self.summary,
            "source": self.source,
            "actions": list(self.actions),
        }


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9_]+", "_", text.strip().lower()).strip("_")
    return slug or "track"


def _validate_action(raw: Any, index: int) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError(f"Action[{index}] must be an object")
    atype = str(raw.get("type", "")).strip().lower()
    if atype not in ALLOWED_ACTION_TYPES:
        raise ValueError(f"Action[{index}] unsupported type: {atype!r}")

    if atype == "add_track":
        name = str(raw.get("name", "")).strip()
        if not name:
            raise ValueError(f"Action[{index}] add_track requires non-empty name")
        track_id = str(raw.get("track_id", "")).strip() or _slugify(name)
        instrument = str(raw.get("instrument", "poly_saw")).strip().lower()
        if instrument not in ALLOWED_INSTRUMENTS:
            raise ValueError(f"Action[{index}] invalid instrument: {instrument!r}")
        volume_db = float(raw.get("volume_db", -4.0))
        pan = float(raw.get("pan", 0.0))
        if not -60.0 <= volume_db <= 12.0:
            raise ValueError(f"Action[{index}] volume_db out of range: {volume_db}")
        if not -1.0 <= pan <= 1.0:
            raise ValueError(f"Action[{index}] pan out of range: {pan}")
        return {
            "type": "add_track",
            "track_id": track_id,
            "name": name,
            "kind": str(raw.get("kind", "midi")).strip().lower(),
            "instrument": instrument,
            "volume_db": volume_db,
            "pan": pan,
        }

    if atype in {"generate_progression", "generate_bassline"}:
        track_id = str(raw.get("track_id", "")).strip()
        if not track_id:
            raise ValueError(f"Action[{index}] {atype} requires track_id")
        numerals = raw.get("numerals")
        if not isinstance(numerals, list) or not numerals:
            raise ValueError(f"Action[{index}] {atype} requires non-empty numerals list")
        octave = int(raw.get("octave", 2 if atype == "generate_bassline" else 4))
        if not 0 <= octave <= 7:
            raise ValueError(f"Action[{index}] octave out of range: {octave}")
        beats_per_chord = float(raw.get("beats_per_chord", 4.0))
        if not 0.5 <= beats_per_chord <= 16.0:
            raise ValueError(f"Action[{index}] beats_per_chord out of range: {beats_per_chord}")
        scale = str(raw.get("scale", "")).strip().lower()
        if scale and scale not in SCALES:
            raise ValueError(f"Action[{index}] unknown scale: {scale!r}")
        out: dict[str, Any] = {
            "type": atype,
            "track_id": track_id,
            "numerals": [str(n).strip() for n in numerals],
            "octave": octave,
            "beats_per_chord": beats_per_chord,
            "start_beat": max(0.0, float(raw.get("start_beat", 0.0))),
            "velocity": max(1, min(127, int(raw.get("velocity", 96 if atype == "generate_bassline" else 84)))),
        }
        if raw.get("root"):
            out["root"] = str(raw["root"]).strip()
        if scale:
            out["scale"] = scale
        if raw.get("clip_name"):
            out["clip_name"] = str(raw["clip_name"]).strip()
        return out

    if atype == "generate_drums":
        track_id = str(raw.get("track_id", "")).strip()
        if not track_id:
            raise ValueError(f"Action[{index}] generate_drums requires track_id")
        bars = int(raw.get("bars", 4))
        if not 1 <= bars <= 32:
            raise ValueError(f"Action[{index}] bars out of range [1..32]: {bars}")
        style = str(raw.get("style", "electronic")).strip().lower()
        return {
            "type": "generate_drums",
            "track_id": track_id,
            "bars": bars,
            "style": style,
            "start_beat": max(0.0, float(raw.get("start_beat", 0.0))),
        }

    if atype == "set_mix":
        track_id = str(raw.get("track_id", "")).strip()
        if not track_id:
            raise ValueError(f"Action[{index}] set_mix requires track_id")
        out = {"type": "set_mix", "track_id": track_id}
        if raw.get("volume_db") is not None:
            vol = float(raw["volume_db"])
            if not -60.0 <= vol <= 12.0:
                raise ValueError(f"Action[{index}] volume_db out of range: {vol}")
            out["volume_db"] = vol
        if raw.get("pan") is not None:
            pan = float(raw["pan"])
            if not -1.0 <= pan <= 1.0:
                raise ValueError(f"Action[{index}] pan out of range: {pan}")
            out["pan"] = pan
        if raw.get("mute") is not None:
            out["mute"] = bool(raw["mute"])
        if raw.get("solo") is not None:
            out["solo"] = bool(raw["solo"])
        return out

    if atype == "add_effect":
        track_id = str(raw.get("track_id", "")).strip()
        if not track_id:
            raise ValueError(f"Action[{index}] add_effect requires track_id")
        etype = str(raw.get("effect_type", "")).strip().lower()
        if etype not in ALLOWED_EFFECT_TYPES:
            raise ValueError(f"Action[{index}] unsupported effect_type: {etype!r}")
        params_raw = raw.get("params", {})
        if not isinstance(params_raw, dict):
            raise ValueError(f"Action[{index}] params must be a dict")
        params = {str(k): float(v) for k, v in params_raw.items()}
        return {
            "type": "add_effect",
            "track_id": track_id,
            "effect_type": etype,
            "params": params,
            "plugin_path": raw.get("plugin_path"),
        }

    # set_tempo
    bpm = float(raw.get("bpm", 0.0))
    if not 20.0 <= bpm <= 300.0:
        raise ValueError(f"Action[{index}] bpm out of range [20..300]: {bpm}")
    return {"type": "set_tempo", "bpm": bpm}


def parse_action_plan(raw: dict[str, Any] | str, source: str = "tier1") -> ActionPlan:
    """Parse and strictly validate a raw JSON string or dict into an ActionPlan."""
    if isinstance(raw, str):
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid ActionPlan JSON: {exc}") from exc
    elif isinstance(raw, dict):
        data = raw
    else:
        raise ValueError("ActionPlan input must be dict or JSON string")

    if not isinstance(data, dict):
        raise ValueError("ActionPlan root must be a JSON object")

    summary = str(data.get("summary", "AI Action Plan")).strip() or "AI Action Plan"
    actions_raw = data.get("actions")
    if not isinstance(actions_raw, list) or not actions_raw:
        raise ValueError("ActionPlan requires a non-empty 'actions' list")

    validated = [_validate_action(item, idx) for idx, item in enumerate(actions_raw)]
    return ActionPlan(summary=summary, actions=validated, source=source)


def compile_action_plan(plan: ActionPlan, project: Project) -> BatchCommand:
    """Compile a validated ActionPlan into an atomic reversible BatchCommand."""
    commands: list[Command] = []
    # Track IDs and clip counts simulated during compilation for deterministic resolution
    known_clip_counts: dict[str, int] = {t.id: len(t.clips) for t in project.tracks}
    pending_track_ids: dict[str, str] = {}

    def _resolve_track_id(tid: str) -> str:
        if tid in known_clip_counts:
            return tid
        if tid in pending_track_ids:
            return pending_track_ids[tid]
        raise KeyError(f"Target track_id {tid!r} does not exist in project or earlier add_track actions")

    for idx, act in enumerate(plan.actions):
        atype = act["type"]
        if atype == "add_track":
            base_id = act["track_id"]
            candidate_id = base_id
            suffix = 2
            while candidate_id in known_clip_counts:
                candidate_id = f"{base_id}_{suffix}"
                suffix += 1
            pending_track_ids[base_id] = candidate_id
            known_clip_counts[candidate_id] = 0
            track = Track(
                id=candidate_id,
                name=act["name"],
                kind=act.get("kind", "midi"),
                instrument=act["instrument"],
                volume_db=act["volume_db"],
                pan=act["pan"],
            )
            commands.append(AddTrackCommand(track))

        elif atype == "generate_progression":
            tid = _resolve_track_id(act["track_id"])
            root = act.get("root", project.key_root)
            scale = act.get("scale", project.scale)
            notes = generate_progression(
                root=root,
                scale=scale,
                numerals=act["numerals"],
                octave=act["octave"],
                beats_per_chord=act["beats_per_chord"],
                velocity=act["velocity"],
            )
            clip_num = known_clip_counts[tid] + 1
            known_clip_counts[tid] = clip_num
            length_beats = len(act["numerals"]) * act["beats_per_chord"]
            clip = MidiClip(
                id=f"{tid}_clip_{clip_num}_{idx}",
                name=act.get("clip_name", "AI Progression"),
                start_beat=act["start_beat"],
                length_beats=length_beats,
                notes=notes,
            )
            commands.append(AddMidiClipCommand(tid, clip))

        elif atype == "generate_bassline":
            tid = _resolve_track_id(act["track_id"])
            root = act.get("root", project.key_root)
            scale = act.get("scale", project.scale)
            notes = generate_bassline_from_progression(
                root=root,
                scale=scale,
                numerals=act["numerals"],
                octave=act["octave"],
                beats_per_chord=act["beats_per_chord"],
                velocity=act["velocity"],
            )
            clip_num = known_clip_counts[tid] + 1
            known_clip_counts[tid] = clip_num
            length_beats = len(act["numerals"]) * act["beats_per_chord"]
            clip = MidiClip(
                id=f"{tid}_clip_{clip_num}_{idx}",
                name=act.get("clip_name", "AI Bassline"),
                start_beat=act["start_beat"],
                length_beats=length_beats,
                notes=notes,
            )
            commands.append(AddMidiClipCommand(tid, clip))

        elif atype == "generate_drums":
            tid = _resolve_track_id(act["track_id"])
            notes = generate_drum_pattern(bars=act["bars"], style=act["style"])
            clip_num = known_clip_counts[tid] + 1
            known_clip_counts[tid] = clip_num
            clip = MidiClip(
                id=f"{tid}_clip_{clip_num}_{idx}",
                name=f"Drums ({act['style']})",
                start_beat=act["start_beat"],
                length_beats=float(act["bars"] * 4),
                notes=notes,
            )
            commands.append(AddMidiClipCommand(tid, clip))

        elif atype == "set_mix":
            tid = _resolve_track_id(act["track_id"])
            commands.append(
                SetTrackMixCommand(
                    track_id=tid,
                    volume_db=act.get("volume_db"),
                    pan=act.get("pan"),
                    mute=act.get("mute"),
                    solo=act.get("solo"),
                )
            )

        elif atype == "add_effect":
            tid = _resolve_track_id(act["track_id"])
            commands.append(
                AddEffectCommand(
                    track_id=tid,
                    effect=EffectSpec(
                        effect_type=act["effect_type"],
                        params=act.get("params", {}),
                        plugin_path=act.get("plugin_path"),
                    ),
                )
            )

        elif atype == "set_tempo":
            commands.append(SetTempoCommand(act["bpm"]))

    return BatchCommand(description=plan.summary, commands=commands)
