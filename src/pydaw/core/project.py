"""Canonical DAW domain model with strict validation and JSON/KV serialization."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ALLOWED_TRACK_KINDS = frozenset({"midi", "audio", "bus"})
ALLOWED_SAMPLE_RATES = frozenset({44100, 48000, 96000})
ALLOWED_INSTRUMENTS = frozenset(
    {"poly_saw", "warm_pad", "sub_bass", "pluck_square", "sine_keys", "drums"}
)
ALLOWED_EFFECT_TYPES = frozenset(
    {"highpass", "lowpass", "compressor", "reverb", "delay", "gain", "limiter", "soft_clip", "vst3"}
)
UI_EFFECT_TYPES: tuple[str, ...] = (
    "highpass",
    "lowpass",
    "compressor",
    "reverb",
    "delay",
    "gain",
    "limiter",
    "soft_clip",
)
DEFAULT_EFFECT_PARAMS: dict[str, dict[str, float]] = {
    "highpass": {"cutoff_hz": 140.0},
    "lowpass": {"cutoff_hz": 8000.0},
    "compressor": {"threshold_db": -16.0, "ratio": 3.0, "attack_ms": 10.0, "release_ms": 100.0},
    "reverb": {"room_size": 0.35, "damping": 0.5, "wet_level": 0.22, "dry_level": 0.88},
    "delay": {"delay_seconds": 0.25, "feedback": 0.3, "mix": 0.25},
    "gain": {"gain_db": 0.0},
    "limiter": {"threshold_db": -0.8, "release_ms": 60.0},
    "soft_clip": {"drive": 1.5},
}


@dataclass
class NoteEvent:
    """Single MIDI note event positioned in musical beats."""

    pitch: int
    start_beat: float
    duration_beats: float
    velocity: int = 100

    def __post_init__(self) -> None:
        self.pitch = int(self.pitch)
        self.start_beat = float(self.start_beat)
        self.duration_beats = float(self.duration_beats)
        self.velocity = int(self.velocity)
        if not 0 <= self.pitch <= 127:
            raise ValueError(f"pitch must be in [0, 127], got {self.pitch}")
        if not math.isfinite(self.start_beat) or self.start_beat < 0.0:
            raise ValueError(f"start_beat must be finite and >= 0, got {self.start_beat}")
        if not math.isfinite(self.duration_beats) or self.duration_beats <= 0.0:
            raise ValueError(f"duration_beats must be finite and > 0, got {self.duration_beats}")
        if not 1 <= self.velocity <= 127:
            raise ValueError(f"velocity must be in [1, 127], got {self.velocity}")

    def to_dict(self) -> dict[str, Any]:
        return {
            "pitch": self.pitch,
            "start_beat": self.start_beat,
            "duration_beats": self.duration_beats,
            "velocity": self.velocity,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> NoteEvent:
        return cls(
            pitch=data["pitch"],
            start_beat=data["start_beat"],
            duration_beats=data["duration_beats"],
            velocity=data.get("velocity", 100),
        )


@dataclass
class MidiClip:
    """MIDI clip arranged on a track timeline."""

    id: str
    name: str
    start_beat: float
    length_beats: float
    notes: list[NoteEvent] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not self.id or not str(self.id).strip():
            raise ValueError("MidiClip.id cannot be empty")
        self.id = str(self.id)
        self.name = str(self.name)
        self.start_beat = float(self.start_beat)
        self.length_beats = float(self.length_beats)
        if not math.isfinite(self.start_beat) or self.start_beat < 0.0:
            raise ValueError(f"start_beat must be finite and >= 0, got {self.start_beat}")
        if not math.isfinite(self.length_beats) or self.length_beats <= 0.0:
            raise ValueError(f"length_beats must be finite and > 0, got {self.length_beats}")
        self.notes = [
            n if isinstance(n, NoteEvent) else NoteEvent.from_dict(n)
            for n in self.notes
        ]

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "start_beat": self.start_beat,
            "length_beats": self.length_beats,
            "notes": [n.to_dict() for n in self.notes],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MidiClip:
        return cls(
            id=data["id"],
            name=data["name"],
            start_beat=data["start_beat"],
            length_beats=data["length_beats"],
            notes=[NoteEvent.from_dict(n) for n in data.get("notes", [])],
        )


@dataclass
class EffectSpec:
    """Declarative DSP or VST3 insert effect specification."""

    effect_type: str
    params: dict[str, float] = field(default_factory=dict)
    bypass: bool = False
    plugin_path: str | None = None

    def __post_init__(self) -> None:
        if not self.effect_type or not str(self.effect_type).strip():
            raise ValueError("EffectSpec.effect_type cannot be empty")
        self.effect_type = str(self.effect_type).strip().lower()
        clean_params: dict[str, float] = {}
        for k, v in self.params.items():
            fval = float(v)
            if not math.isfinite(fval):
                raise ValueError(f"Effect parameter {k!r} must be finite, got {v!r}")
            clean_params[str(k)] = fval
        self.params = clean_params
        self.bypass = bool(self.bypass)
        if self.plugin_path is not None:
            self.plugin_path = str(self.plugin_path)

    def to_dict(self) -> dict[str, Any]:
        return {
            "effect_type": self.effect_type,
            "params": dict(self.params),
            "bypass": self.bypass,
            "plugin_path": self.plugin_path,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> EffectSpec:
        return cls(
            effect_type=data["effect_type"],
            params=dict(data.get("params", {})),
            bypass=bool(data.get("bypass", False)),
            plugin_path=data.get("plugin_path"),
        )


@dataclass
class Track:
    """Mixer and arrangement track containing clips and insert effects."""

    id: str
    name: str
    kind: str = "midi"
    instrument: str = "poly_saw"
    volume_db: float = -3.0
    pan: float = 0.0
    mute: bool = False
    solo: bool = False
    clips: list[MidiClip] = field(default_factory=list)
    fx_chain: list[EffectSpec] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not self.id or not str(self.id).strip():
            raise ValueError("Track.id cannot be empty")
        self.id = str(self.id)
        self.name = str(self.name)
        self.kind = str(self.kind).strip().lower()
        if self.kind not in ALLOWED_TRACK_KINDS:
            raise ValueError(f"Track.kind must be one of {sorted(ALLOWED_TRACK_KINDS)}, got {self.kind!r}")
        self.instrument = str(self.instrument).strip().lower()
        self.volume_db = float(self.volume_db)
        if not math.isfinite(self.volume_db) or not -60.0 <= self.volume_db <= 12.0:
            raise ValueError(f"volume_db must be in [-60.0, 12.0], got {self.volume_db}")
        self.pan = float(self.pan)
        if not math.isfinite(self.pan) or not -1.0 <= self.pan <= 1.0:
            raise ValueError(f"pan must be in [-1.0, 1.0], got {self.pan}")
        self.mute = bool(self.mute)
        self.solo = bool(self.solo)
        self.clips = [
            c if isinstance(c, MidiClip) else MidiClip.from_dict(c)
            for c in self.clips
        ]
        self.fx_chain = [
            fx if isinstance(fx, EffectSpec) else EffectSpec.from_dict(fx)
            for fx in self.fx_chain
        ]

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "kind": self.kind,
            "instrument": self.instrument,
            "volume_db": self.volume_db,
            "pan": self.pan,
            "mute": self.mute,
            "solo": self.solo,
            "clips": [c.to_dict() for c in self.clips],
            "fx_chain": [fx.to_dict() for fx in self.fx_chain],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Track:
        return cls(
            id=data["id"],
            name=data["name"],
            kind=data.get("kind", "midi"),
            instrument=data.get("instrument", "poly_saw"),
            volume_db=data.get("volume_db", -3.0),
            pan=data.get("pan", 0.0),
            mute=data.get("mute", False),
            solo=data.get("solo", False),
            clips=[MidiClip.from_dict(c) for c in data.get("clips", [])],
            fx_chain=[EffectSpec.from_dict(fx) for fx in data.get("fx_chain", [])],
        )


@dataclass
class Project:
    """Root canonical DAW project graph."""

    name: str = "Untitled"
    bpm: float = 120.0
    time_signature: tuple[int, int] = (4, 4)
    sample_rate: int = 48000
    key_root: str = "A"
    scale: str = "natural_minor"
    tracks: list[Track] = field(default_factory=list)
    master_volume_db: float = -1.0
    schema_version: str = "1.0"

    def __post_init__(self) -> None:
        self.name = str(self.name)
        self.bpm = float(self.bpm)
        if not math.isfinite(self.bpm) or not 20.0 <= self.bpm <= 300.0:
            raise ValueError(f"bpm must be in [20.0, 300.0], got {self.bpm}")
        num, den = self.time_signature
        self.time_signature = (int(num), int(den))
        if self.time_signature[0] <= 0 or self.time_signature[1] not in {1, 2, 4, 8, 16}:
            raise ValueError(f"Invalid time_signature: {self.time_signature}")
        self.sample_rate = int(self.sample_rate)
        if self.sample_rate not in ALLOWED_SAMPLE_RATES:
            raise ValueError(
                f"sample_rate must be one of {sorted(ALLOWED_SAMPLE_RATES)}, got {self.sample_rate}"
            )
        self.key_root = str(self.key_root)
        self.scale = str(self.scale)
        self.master_volume_db = float(self.master_volume_db)
        if not math.isfinite(self.master_volume_db) or not -60.0 <= self.master_volume_db <= 12.0:
            raise ValueError(
                f"master_volume_db must be in [-60.0, 12.0], got {self.master_volume_db}"
            )
        self.tracks = [
            t if isinstance(t, Track) else Track.from_dict(t)
            for t in self.tracks
        ]
        self.schema_version = str(self.schema_version)

    def get_track(self, track_id: str) -> Track:
        for track in self.tracks:
            if track.id == track_id:
                return track
        raise KeyError(f"Track not found: {track_id!r}")

    def total_beats(self, min_beats: float = 16.0) -> float:
        max_end = float(min_beats)
        for track in self.tracks:
            for clip in track.clips:
                clip_end = clip.start_beat + clip.length_beats
                if clip_end > max_end:
                    max_end = clip_end
                for note in clip.notes:
                    note_end = clip.start_beat + note.start_beat + note.duration_beats
                    if note_end > max_end:
                        max_end = note_end
        return max_end

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "name": self.name,
            "bpm": self.bpm,
            "time_signature": list(self.time_signature),
            "sample_rate": self.sample_rate,
            "key_root": self.key_root,
            "scale": self.scale,
            "master_volume_db": self.master_volume_db,
            "tracks": [t.to_dict() for t in self.tracks],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Project:
        ts_raw = data.get("time_signature", [4, 4])
        return cls(
            name=data.get("name", "Untitled"),
            bpm=data.get("bpm", 120.0),
            time_signature=(int(ts_raw[0]), int(ts_raw[1])),
            sample_rate=data.get("sample_rate", 48000),
            key_root=data.get("key_root", "A"),
            scale=data.get("scale", "natural_minor"),
            tracks=[Track.from_dict(t) for t in data.get("tracks", [])],
            master_volume_db=data.get("master_volume_db", -1.0),
            schema_version=data.get("schema_version", "1.0"),
        )

    def save_json(self, path: str | Path) -> Path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(self.to_dict(), indent=2), encoding="utf-8")
        return target

    @classmethod
    def load_json(cls, path: str | Path) -> Project:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls.from_dict(raw)

    def to_compact_kv(self) -> str:
        """Compact English KV summary optimized for low-token Tier-1 SLM context."""
        lines = [
            f"project={self.name} bpm={self.bpm:.1f} sig={self.time_signature[0]}/{self.time_signature[1]} "
            f"key={self.key_root} {self.scale} sr={self.sample_rate} master_db={self.master_volume_db:.1f} "
            f"beats={self.total_beats():.1f}"
        ]
        if not self.tracks:
            lines.append("tracks=none")
        for t in self.tracks:
            note_count = sum(len(c.notes) for c in t.clips)
            fx_list = ",".join(f.effect_type for f in t.fx_chain if not f.bypass) or "none"
            lines.append(
                f"track id={t.id} name={t.name!r} kind={t.kind} inst={t.instrument} "
                f"vol_db={t.volume_db:.1f} pan={t.pan:.2f} mute={t.mute} solo={t.solo} "
                f"clips={len(t.clips)} notes={note_count} fx=[{fx_list}]"
            )
        return "\n".join(lines)
