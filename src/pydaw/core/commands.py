"""Reversible Command Pattern and Undo/Redo stack for all Project mutations."""

from __future__ import annotations

from abc import ABC, abstractmethod
from copy import deepcopy

from pydaw.core.project import EffectSpec, MidiClip, NoteEvent, Project, Track


class Command(ABC):
    """Abstract reversible mutation operating on a canonical Project."""

    description: str = "Command"

    @abstractmethod
    def execute(self, project: Project) -> None:
        """Apply the mutation to project."""

    @abstractmethod
    def undo(self, project: Project) -> None:
        """Revert the mutation applied by execute()."""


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


class ReplaceClipNotesCommand(Command):
    """Replace the note list of an existing MIDI clip."""

    def __init__(self, track_id: str, clip_id: str, notes: list[NoteEvent]) -> None:
        self.track_id = track_id
        self.clip_id = clip_id
        self.new_notes = [deepcopy(n) for n in notes]
        self._old_notes: list[NoteEvent] | None = None
        self.description = f"Replace notes in {track_id}/{clip_id}"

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
        self._prev = (track.volume_db, track.pan, track.mute, track.solo)
        if self.volume_db is not None:
            vol = float(self.volume_db)
            if not -60.0 <= vol <= 12.0:
                raise ValueError(f"volume_db must be in [-60.0, 12.0], got {vol}")
            track.volume_db = vol
        if self.pan is not None:
            p = float(self.pan)
            if not -1.0 <= p <= 1.0:
                raise ValueError(f"pan must be in [-1.0, 1.0], got {p}")
            track.pan = p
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


class SetTempoCommand(Command):
    """Change the project BPM."""

    def __init__(self, bpm: float) -> None:
        self.new_bpm = float(bpm)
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
