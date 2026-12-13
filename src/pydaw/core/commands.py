"""Reversible Command Pattern and Undo/Redo stack for all Project mutations."""

from __future__ import annotations

import math
from abc import ABC, abstractmethod
from copy import deepcopy
from typing import Any

from pydaw.core.project import (
    ALLOWED_INSTRUMENTS,
    EffectSpec,
    MidiClip,
    NoteEvent,
    Project,
    Track,
)
from pydaw.core.theory import NOTE_NAME_TO_SEMITONE, SCALES


def _require_finite_float(value: Any, field_name: str) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{field_name} must be a number, got bool")
    try:
        parsed = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field_name} must be a finite number, got {value!r}") from exc
    if not math.isfinite(parsed):
        raise ValueError(f"{field_name} must be finite, got {value!r}")
    return parsed


def _require_int(value: Any, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{field_name} must be an integer, got {value!r}")
    return value


class Command(ABC):
    """Abstract reversible mutation operating on a canonical Project."""

    description: str = "Command"

    @abstractmethod
    def execute(self, project: Project) -> None:
        """Apply the mutation to project."""

    @abstractmethod
    def undo(self, project: Project) -> None:
        """Revert the mutation applied by execute()."""


class UpdateProjectCommand(Command):
    """Update root project metadata (name, bpm, key_root, scale, master_volume_db)."""

    def __init__(
        self,
        name: str | None = None,
        bpm: float | None = None,
        key_root: str | None = None,
        scale: str | None = None,
        master_volume_db: float | None = None,
    ) -> None:
        if all(v is None for v in (name, bpm, key_root, scale, master_volume_db)):
            raise ValueError("UpdateProjectCommand requires at least one field to update")

        self.name: str | None = None
        if name is not None:
            clean_name = str(name).strip()
            if not clean_name:
                raise ValueError("Project name cannot be empty")
            self.name = clean_name

        self.bpm: float | None = None
        if bpm is not None:
            parsed_bpm = _require_finite_float(bpm, "bpm")
            if not 20.0 <= parsed_bpm <= 300.0:
                raise ValueError(f"bpm must be in [20.0, 300.0], got {parsed_bpm}")
            self.bpm = parsed_bpm

        self.key_root: str | None = None
        if key_root is not None:
            clean_root = str(key_root).strip()
            if clean_root.upper() not in NOTE_NAME_TO_SEMITONE:
                raise ValueError(f"Unknown key_root: {key_root!r}")
            self.key_root = clean_root[0].upper() + clean_root[1:].lower()

        self.scale: str | None = None
        if scale is not None:
            clean_scale = str(scale).strip().lower()
            if clean_scale not in SCALES:
                raise ValueError(f"Unknown scale {scale!r}. Available: {sorted(SCALES)}")
            self.scale = clean_scale

        self.master_volume_db: float | None = None
        if master_volume_db is not None:
            parsed_master = _require_finite_float(master_volume_db, "master_volume_db")
            if not -60.0 <= parsed_master <= 12.0:
                raise ValueError(f"master_volume_db must be in [-60.0, 12.0], got {parsed_master}")
            self.master_volume_db = parsed_master

        self._prev: tuple[str, float, str, str, float] | None = None
        parts: list[str] = []
        if self.name is not None:
            parts.append(f"name={self.name!r}")
        if self.bpm is not None:
            parts.append(f"bpm={self.bpm:.1f}")
        if self.key_root is not None:
            parts.append(f"key={self.key_root}")
        if self.scale is not None:
            parts.append(f"scale={self.scale}")
        if self.master_volume_db is not None:
            parts.append(f"master={self.master_volume_db:.1f}dB")
        self.description = f"Update project ({', '.join(parts)})"

    def execute(self, project: Project) -> None:
        self._prev = (
            project.name,
            project.bpm,
            project.key_root,
            project.scale,
            project.master_volume_db,
        )
        if self.name is not None:
            project.name = self.name
        if self.bpm is not None:
            project.bpm = self.bpm
        if self.key_root is not None:
            project.key_root = self.key_root
        if self.scale is not None:
            project.scale = self.scale
        if self.master_volume_db is not None:
            project.master_volume_db = self.master_volume_db

    def undo(self, project: Project) -> None:
        if self._prev is None:
            raise RuntimeError("Cannot undo UpdateProjectCommand before execute()")
        (
            project.name,
            project.bpm,
            project.key_root,
            project.scale,
            project.master_volume_db,
        ) = self._prev


class AddTrackCommand(Command):
    """Add a new track to the project."""

    def __init__(self, track: Track) -> None:
        self.track = deepcopy(track)
        self.description = f"Add track {track.name!r} ({track.id})"

    def execute(self, project: Project) -> None:
        if any(t.id == self.track.id for t in project.tracks):
            raise ValueError(f"Duplicate track id: {self.track.id!r}")
        project.tracks.append(deepcopy(self.track))

    def undo(self, project: Project) -> None:
        for idx, track in enumerate(project.tracks):
            if track.id == self.track.id:
                project.tracks.pop(idx)
                return
        raise KeyError(f"Track {self.track.id!r} missing during undo")


class UpdateTrackCommand(Command):
    """Update track properties (name and/or instrument)."""

    def __init__(
        self,
        track_id: str,
        name: str | None = None,
        instrument: str | None = None,
    ) -> None:
        if name is None and instrument is None:
            raise ValueError("UpdateTrackCommand requires name or instrument")
        self.track_id = str(track_id)

        self.name: str | None = None
        if name is not None:
            clean_name = str(name).strip()
            if not clean_name:
                raise ValueError("Track name cannot be empty")
            self.name = clean_name

        self.instrument: str | None = None
        if instrument is not None:
            clean_inst = str(instrument).strip().lower()
            if clean_inst not in ALLOWED_INSTRUMENTS:
                raise ValueError(
                    f"Unknown instrument {instrument!r}. Available: {sorted(ALLOWED_INSTRUMENTS)}"
                )
            self.instrument = clean_inst

        self._prev: tuple[str, str] | None = None
        self.description = f"Update track {self.track_id}"

    def execute(self, project: Project) -> None:
        track = project.get_track(self.track_id)
        self._prev = (track.name, track.instrument)
        if self.name is not None:
            track.name = self.name
        if self.instrument is not None:
            track.instrument = self.instrument

    def undo(self, project: Project) -> None:
        if self._prev is None:
            raise RuntimeError("Cannot undo UpdateTrackCommand before execute()")
        track = project.get_track(self.track_id)
        track.name, track.instrument = self._prev


class RemoveTrackCommand(Command):
    """Remove an existing track from the project while preserving its index for undo."""

    def __init__(self, track_id: str) -> None:
        self.track_id = track_id
        self._removed_track: Track | None = None
        self._removed_index: int = -1
        self.description = f"Remove track {track_id}"

    def execute(self, project: Project) -> None:
        for idx, track in enumerate(project.tracks):
            if track.id == self.track_id:
                self._removed_index = idx
                self._removed_track = project.tracks.pop(idx)
                return
        raise KeyError(f"Track not found: {self.track_id!r}")

    def undo(self, project: Project) -> None:
        if self._removed_track is None:
            raise RuntimeError("Cannot undo RemoveTrackCommand before execute()")
        project.tracks.insert(self._removed_index, deepcopy(self._removed_track))


class AddMidiClipCommand(Command):
    """Append a MIDI clip to a target track."""

    def __init__(self, track_id: str, clip: MidiClip) -> None:
        self.track_id = track_id
        self.clip = deepcopy(clip)
        self.description = f"Add clip {clip.name!r} to {track_id}"

    def execute(self, project: Project) -> None:
        track = project.get_track(self.track_id)
        if any(c.id == self.clip.id for c in track.clips):
            raise ValueError(f"Duplicate clip id {self.clip.id!r} on track {self.track_id!r}")
        track.clips.append(deepcopy(self.clip))

    def undo(self, project: Project) -> None:
        track = project.get_track(self.track_id)
        for idx, clip in enumerate(track.clips):
            if clip.id == self.clip.id:
                track.clips.pop(idx)
                return
        raise KeyError(f"Clip {self.clip.id!r} missing during undo")


class UpdateMidiClipCommand(Command):
    """Update metadata/timing bounds (name, start_beat, length_beats) of an existing MIDI clip."""

    def __init__(
        self,
        track_id: str,
        clip_id: str,
        name: str | None = None,
        start_beat: float | None = None,
        length_beats: float | None = None,
    ) -> None:
        if name is None and start_beat is None and length_beats is None:
            raise ValueError("UpdateMidiClipCommand requires at least one field to update")
        self.track_id = str(track_id)
        self.clip_id = str(clip_id)

        self.name: str | None = None
        if name is not None:
            clean_name = str(name).strip()
            if not clean_name:
                raise ValueError("Clip name cannot be empty")
            self.name = clean_name

        self.start_beat: float | None = None
        if start_beat is not None:
            sb = _require_finite_float(start_beat, "start_beat")
            if sb < 0.0:
                raise ValueError(f"start_beat must be >= 0, got {sb}")
            self.start_beat = sb

        self.length_beats: float | None = None
        if length_beats is not None:
            lb = _require_finite_float(length_beats, "length_beats")
            if lb <= 0.0:
                raise ValueError(f"length_beats must be > 0, got {lb}")
            self.length_beats = lb

        self._prev: tuple[str, float, float] | None = None
        self.description = f"Update clip {self.track_id}/{self.clip_id}"

    def _find_clip(self, project: Project) -> MidiClip:
        track = project.get_track(self.track_id)
        for clip in track.clips:
            if clip.id == self.clip_id:
                return clip
        raise KeyError(f"Clip not found: {self.clip_id!r} on track {self.track_id!r}")

    def execute(self, project: Project) -> None:
        clip = self._find_clip(project)
        self._prev = (clip.name, clip.start_beat, clip.length_beats)
        if self.name is not None:
            clip.name = self.name
        if self.start_beat is not None:
            clip.start_beat = self.start_beat
        if self.length_beats is not None:
            clip.length_beats = self.length_beats

    def undo(self, project: Project) -> None:
        if self._prev is None:
            raise RuntimeError("Cannot undo UpdateMidiClipCommand before execute()")
        clip = self._find_clip(project)
        clip.name, clip.start_beat, clip.length_beats = self._prev


class RemoveMidiClipCommand(Command):
    """Remove an existing MIDI clip from a track while preserving its index for undo."""

    def __init__(self, track_id: str, clip_id: str) -> None:
        self.track_id = str(track_id)
        self.clip_id = str(clip_id)
        self._removed_clip: MidiClip | None = None
        self._removed_index: int = -1
        self.description = f"Remove clip {self.clip_id} from {self.track_id}"

    def execute(self, project: Project) -> None:
        track = project.get_track(self.track_id)
        for idx, clip in enumerate(track.clips):
            if clip.id == self.clip_id:
                self._removed_index = idx
                self._removed_clip = deepcopy(track.clips.pop(idx))
                return
        raise KeyError(f"Clip not found: {self.clip_id!r} on track {self.track_id!r}")

    def undo(self, project: Project) -> None:
        if self._removed_clip is None:
            raise RuntimeError("Cannot undo RemoveMidiClipCommand before execute()")
        track = project.get_track(self.track_id)
        track.clips.insert(self._removed_index, deepcopy(self._removed_clip))


class ReplaceClipNotesCommand(Command):
    """Replace the note list of an existing MIDI clip."""

    def __init__(
        self,
        track_id: str,
        clip_id: str,
        notes: list[NoteEvent],
        description: str | None = None,
    ) -> None:
        self.track_id = track_id
        self.clip_id = clip_id
        self.new_notes = [deepcopy(n) for n in notes]
        self._old_notes: list[NoteEvent] | None = None
        self.description = description or f"Replace notes in {track_id}/{clip_id}"

    def _find_clip(self, project: Project) -> MidiClip:
        track = project.get_track(self.track_id)
        for clip in track.clips:
            if clip.id == self.clip_id:
                return clip
        raise KeyError(f"Clip not found: {self.clip_id!r} on track {self.track_id!r}")

    def execute(self, project: Project) -> None:
        clip = self._find_clip(project)
        self._old_notes = deepcopy(clip.notes)
        clip.notes = deepcopy(self.new_notes)

    def undo(self, project: Project) -> None:
        if self._old_notes is None:
            raise RuntimeError("Cannot undo ReplaceClipNotesCommand before execute()")
        clip = self._find_clip(project)
        clip.notes = deepcopy(self._old_notes)


class SetTrackMixCommand(Command):
    """Update mixer parameters (volume_db, pan, mute, solo) on a track."""

    def __init__(
        self,
        track_id: str,
        volume_db: float | None = None,
        pan: float | None = None,
        mute: bool | None = None,
        solo: bool | None = None,
    ) -> None:
        self.track_id = track_id
        self.volume_db = volume_db
        self.pan = pan
        self.mute = mute
        self.solo = solo
        self._prev: tuple[float, float, bool, bool] | None = None
        self.description = f"Update mix on {track_id}"

    def execute(self, project: Project) -> None:
        track = project.get_track(self.track_id)
        validated_vol: float | None = None
        validated_pan: float | None = None
        if self.volume_db is not None:
            vol = _require_finite_float(self.volume_db, "volume_db")
            if not -60.0 <= vol <= 12.0:
                raise ValueError(f"volume_db must be in [-60.0, 12.0], got {vol}")
            validated_vol = vol
        if self.pan is not None:
            p = _require_finite_float(self.pan, "pan")
            if not -1.0 <= p <= 1.0:
                raise ValueError(f"pan must be in [-1.0, 1.0], got {p}")
            validated_pan = p

        self._prev = (track.volume_db, track.pan, track.mute, track.solo)
        if validated_vol is not None:
            track.volume_db = validated_vol
        if validated_pan is not None:
            track.pan = validated_pan
        if self.mute is not None:
            track.mute = bool(self.mute)
        if self.solo is not None:
            track.solo = bool(self.solo)

    def undo(self, project: Project) -> None:
        if self._prev is None:
            raise RuntimeError("Cannot undo SetTrackMixCommand before execute()")
        track = project.get_track(self.track_id)
        track.volume_db, track.pan, track.mute, track.solo = self._prev


class AddEffectCommand(Command):
    """Append an insert EffectSpec to a track's FX chain."""

    def __init__(self, track_id: str, effect: EffectSpec) -> None:
        self.track_id = track_id
        self.effect = deepcopy(effect)
        self._insert_index: int | None = None
        self.description = f"Add {effect.effect_type} to {track_id}"

    def execute(self, project: Project) -> None:
        track = project.get_track(self.track_id)
        self._insert_index = len(track.fx_chain)
        track.fx_chain.append(deepcopy(self.effect))

    def undo(self, project: Project) -> None:
        if self._insert_index is None:
            raise RuntimeError("Cannot undo AddEffectCommand before execute()")
        track = project.get_track(self.track_id)
        track.fx_chain.pop(self._insert_index)


class UpdateEffectCommand(Command):
    """Update parameters and/or bypass flag on an insert effect in a track's FX chain."""

    def __init__(
        self,
        track_id: str,
        fx_index: int,
        params: dict[str, float] | None = None,
        bypass: bool | None = None,
        replace_params: bool = False,
    ) -> None:
        if params is None and bypass is None:
            raise ValueError("UpdateEffectCommand requires params or bypass")
        self.track_id = str(track_id)
        self.fx_index = _require_int(fx_index, "fx_index")
        self.replace_params = bool(replace_params)

        self.params: dict[str, float] | None = None
        if params is not None:
            if not isinstance(params, dict):
                raise ValueError("params must be a dict")
            self.params = {
                str(k): _require_finite_float(v, f"params[{k!r}]")
                for k, v in params.items()
            }

        self.bypass = None if bypass is None else bool(bypass)
        self._prev_effect: EffectSpec | None = None
        self.description = f"Update FX #{self.fx_index} on {self.track_id}"

    def execute(self, project: Project) -> None:
        track = project.get_track(self.track_id)
        if not 0 <= self.fx_index < len(track.fx_chain):
            raise ValueError(f"fx_index {self.fx_index} out of range for track {self.track_id!r}")
        prev_fx = track.fx_chain[self.fx_index]
        if self.params is not None:
            new_params = dict(self.params) if self.replace_params else {**prev_fx.params, **self.params}
        else:
            new_params = dict(prev_fx.params)
        new_bypass = prev_fx.bypass if self.bypass is None else self.bypass
        updated = EffectSpec(
            effect_type=prev_fx.effect_type,
            params=new_params,
            bypass=new_bypass,
            plugin_path=prev_fx.plugin_path,
        )
        self._prev_effect = deepcopy(prev_fx)
        track.fx_chain[self.fx_index] = updated

    def undo(self, project: Project) -> None:
        if self._prev_effect is None:
            raise RuntimeError("Cannot undo UpdateEffectCommand before execute()")
        track = project.get_track(self.track_id)
        track.fx_chain[self.fx_index] = deepcopy(self._prev_effect)


class RemoveEffectCommand(Command):
    """Remove an insert effect from a track's FX chain."""

    def __init__(self, track_id: str, fx_index: int) -> None:
        self.track_id = str(track_id)
        self.fx_index = _require_int(fx_index, "fx_index")
        self._removed_effect: EffectSpec | None = None
        self.description = f"Remove FX #{self.fx_index} from {self.track_id}"

    def execute(self, project: Project) -> None:
        track = project.get_track(self.track_id)
        if not 0 <= self.fx_index < len(track.fx_chain):
            raise ValueError(f"fx_index {self.fx_index} out of range for track {self.track_id!r}")
        self._removed_effect = deepcopy(track.fx_chain.pop(self.fx_index))

    def undo(self, project: Project) -> None:
        if self._removed_effect is None:
            raise RuntimeError("Cannot undo RemoveEffectCommand before execute()")
        track = project.get_track(self.track_id)
        track.fx_chain.insert(self.fx_index, deepcopy(self._removed_effect))


class MoveEffectCommand(Command):
    """Reorder an insert effect inside a track's FX chain."""

    def __init__(self, track_id: str, from_index: int, to_index: int) -> None:
        self.track_id = str(track_id)
        self.from_index = _require_int(from_index, "from_index")
        self.to_index = _require_int(to_index, "to_index")
        self._executed = False
        self.description = f"Move FX {self.from_index} -> {self.to_index} on {self.track_id}"

    def execute(self, project: Project) -> None:
        track = project.get_track(self.track_id)
        n = len(track.fx_chain)
        if not 0 <= self.from_index < n or not 0 <= self.to_index < n:
            raise ValueError(
                f"FX move indices ({self.from_index}, {self.to_index}) out of range [0, {n - 1}]"
            )
        fx = track.fx_chain.pop(self.from_index)
        track.fx_chain.insert(self.to_index, fx)
        self._executed = True

    def undo(self, project: Project) -> None:
        if not self._executed:
            raise RuntimeError("Cannot undo MoveEffectCommand before execute()")
        track = project.get_track(self.track_id)
        fx = track.fx_chain.pop(self.to_index)
        track.fx_chain.insert(self.from_index, fx)


class SetTempoCommand(Command):
    """Change the project BPM."""

    def __init__(self, bpm: float) -> None:
        self.new_bpm = _require_finite_float(bpm, "bpm")
        if not 20.0 <= self.new_bpm <= 300.0:
            raise ValueError(f"bpm must be in [20.0, 300.0], got {self.new_bpm}")
        self._old_bpm: float | None = None
        self.description = f"Set tempo to {self.new_bpm:.1f} BPM"

    def execute(self, project: Project) -> None:
        self._old_bpm = project.bpm
        project.bpm = self.new_bpm

    def undo(self, project: Project) -> None:
        if self._old_bpm is None:
            raise RuntimeError("Cannot undo SetTempoCommand before execute()")
        project.bpm = self._old_bpm


class BatchCommand(Command):
    """Atomic composite command that rolls back partial execution on error."""

    def __init__(self, description: str, commands: list[Command]) -> None:
        self.description = description
        self.commands = list(commands)

    def execute(self, project: Project) -> None:
        executed: list[Command] = []
        try:
            for cmd in self.commands:
                cmd.execute(project)
                executed.append(cmd)
        except Exception:
            for done_cmd in reversed(executed):
                done_cmd.undo(project)
            raise

    def undo(self, project: Project) -> None:
        for cmd in reversed(self.commands):
            cmd.undo(project)


class CommandStack:
    """Linear Undo/Redo history manager for Project mutations."""

    def __init__(self, max_history: int = 200) -> None:
        self._undo_stack: list[Command] = []
        self._redo_stack: list[Command] = []
        self._max_history = max(1, int(max_history))

    @property
    def can_undo(self) -> bool:
        return bool(self._undo_stack)

    @property
    def can_redo(self) -> bool:
        return bool(self._redo_stack)

    def execute(self, command: Command, project: Project) -> None:
        command.execute(project)
        self._undo_stack.append(command)
        if len(self._undo_stack) > self._max_history:
            self._undo_stack.pop(0)
        self._redo_stack.clear()

    def undo(self, project: Project) -> bool:
        if not self._undo_stack:
            return False
        cmd = self._undo_stack.pop()
        cmd.undo(project)
        self._redo_stack.append(cmd)
        return True

    def redo(self, project: Project) -> bool:
        if not self._redo_stack:
            return False
        cmd = self._redo_stack.pop()
        cmd.execute(project)
        self._undo_stack.append(cmd)
        return True

    def history_summary(self) -> list[str]:
        return [cmd.description for cmd in self._undo_stack]
