"""Offline project audio rendering, WAV export, and Type-1 SMF MIDI export."""

from __future__ import annotations

import io
import struct
import wave
from pathlib import Path

import numpy as np

from pydaw.audio.fx import apply_fx_chain
from pydaw.audio.synth import db_to_linear, render_midi_track
from pydaw.core.project import Project

try:
    import mido  # type: ignore

    HAS_MIDO = True
except ImportError:  # pragma: no cover - optional dependency
    mido = None  # type: ignore
    HAS_MIDO = False


class AudioEngine:
    """Deterministic stereo renderer and file exporter decoupled from UI/playback."""

    def render_project(self, project: Project) -> tuple[np.ndarray, dict[str, np.ndarray]]:
        """Render master stereo buffer (N, 2) float32 and per-track stems."""
        total_beats = project.total_beats()
        duration_s = total_beats * (60.0 / project.bpm)
        total_samples = max(1, int(round(duration_s * project.sample_rate)))

        any_solo = any(track.solo for track in project.tracks)
        master = np.zeros((total_samples, 2), dtype=np.float32)
        stems: dict[str, np.ndarray] = {}

        for track in project.tracks:
            if track.mute or (any_solo and not track.solo):
                stem = np.zeros((total_samples, 2), dtype=np.float32)
                stems[track.id] = stem
                continue

            raw_stem = render_midi_track(
                track=track,
                bpm=project.bpm,
                sample_rate=project.sample_rate,
                total_samples=total_samples,
            )
            processed_stem = apply_fx_chain(raw_stem, track.fx_chain, project.sample_rate)
            stems[track.id] = processed_stem
            master += processed_stem

        master *= db_to_linear(project.master_volume_db)
        # Gentle soft-limiter ceiling at ~ -0.3 dBFS to prevent harsh digital wraparound
        ceiling = db_to_linear(-0.3)
        peak = float(np.max(np.abs(master))) if len(master) else 0.0
        if peak > ceiling:
            master = (ceiling * np.tanh(master / ceiling)).astype(np.float32)

        return master.astype(np.float32, copy=False), stems

    @staticmethod
    def encode_wav_bytes(stereo: np.ndarray, sample_rate: int) -> bytes:
        """Encode a (N, 2) float32 buffer into 16-bit PCM WAV bytes."""
        clipped = np.clip(stereo, -1.0, 1.0)
        pcm16 = (clipped * 32767.0).astype("<i2")
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(2)
            wf.setsampwidth(2)
            wf.setframerate(int(sample_rate))
            wf.writeframes(pcm16.tobytes())
        return buf.getvalue()

    def export_wav(self, project: Project, output_path: str | Path) -> Path:
        """Render the project and write a 16-bit stereo PCM WAV file."""
        master, _ = self.render_project(project)
        target = Path(output_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(self.encode_wav_bytes(master, project.sample_rate))
        return target

    @staticmethod
    def encode_midi_bytes(project: Project, ticks_per_beat: int = 480) -> bytes:
        """Encode project MIDI tracks into Standard MIDI File (Type 1) bytes."""
        if HAS_MIDO and mido is not None:
            mid = mido.MidiFile(type=1, ticks_per_beat=ticks_per_beat)
            meta_track = mido.MidiTrack()
            meta_track.append(mido.MetaMessage("set_tempo", tempo=mido.bpm2tempo(project.bpm), time=0))
            meta_track.append(
                mido.MetaMessage(
                    "time_signature",
                    numerator=project.time_signature[0],
                    denominator=project.time_signature[1],
                    time=0,
                )
            )
            mid.tracks.append(meta_track)

            for idx, track in enumerate(project.tracks):
                if track.kind != "midi":
                    continue
                channel = 9 if track.instrument == "drums" else (idx % 15)
                if channel == 9 and track.instrument != "drums":
                    channel = 10
                events: list[tuple[int, int, int, int]] = []
                for clip in track.clips:
                    for note in clip.notes:
                        on_tick = max(0, int(round((clip.start_beat + note.start_beat) * ticks_per_beat)))
                        off_tick = max(on_tick + 1, int(round((clip.start_beat + note.start_beat + note.duration_beats) * ticks_per_beat)))
                        events.append((on_tick, 1, note.pitch, note.velocity))
                        events.append((off_tick, 0, note.pitch, 0))
                events.sort(key=lambda item: (item[0], item[1], item[2]))

                midi_track = mido.MidiTrack()
                midi_track.append(mido.MetaMessage("track_name", name=track.name, time=0))
                prev_tick = 0
                for tick, is_on, pitch, vel in events:
                    delta = tick - prev_tick
                    prev_tick = tick
                    msg_type = "note_on" if is_on else "note_off"
                    midi_track.append(mido.Message(msg_type, note=pitch, velocity=vel, channel=channel, time=delta))
                midi_track.append(mido.MetaMessage("end_of_track", time=0))
                mid.tracks.append(midi_track)

            buf = io.BytesIO()
            mid.save(file=buf)
            return buf.getvalue()

        return _encode_smf_fallback(project, ticks_per_beat=ticks_per_beat)

    def export_midi(self, project: Project, output_path: str | Path) -> Path:
        """Write a Type-1 Standard MIDI File for the project."""
        target = Path(output_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(self.encode_midi_bytes(project))
        return target


def _vlq(value: int) -> bytes:
    """Encode non-negative integer as MIDI Variable-Length Quantity."""
    out = [value & 0x7F]
    value >>= 7
    while value:
        out.append((value & 0x7F) | 0x80)
        value >>= 7
    out.reverse()
    return bytes(out)


def _encode_smf_fallback(project: Project, ticks_per_beat: int = 480) -> bytes:
    """Pure-Python Type-1 SMF writer used only when mido is unavailable."""
    tracks_bytes: list[bytes] = []
    tempo_us = int(round(60_000_000.0 / project.bpm))
    meta = bytearray()
    meta += _vlq(0) + b"\xff\x51\x03" + tempo_us.to_bytes(3, "big")
    meta += _vlq(0) + b"\xff\x2f\x00"
    tracks_bytes.append(b"MTrk" + struct.pack(">I", len(meta)) + bytes(meta))

    for idx, track in enumerate(project.tracks):
        if track.kind != "midi":
            continue
        channel = 9 if track.instrument == "drums" else (idx % 15)
        events: list[tuple[int, int, int, int]] = []
        for clip in track.clips:
            for note in clip.notes:
                on_tick = max(0, int(round((clip.start_beat + note.start_beat) * ticks_per_beat)))
                off_tick = max(on_tick + 1, int(round((clip.start_beat + note.start_beat + note.duration_beats) * ticks_per_beat)))
                events.append((on_tick, 1, note.pitch, note.velocity))
                events.append((off_tick, 0, note.pitch, 0))
        events.sort(key=lambda item: (item[0], item[1], item[2]))
        body = bytearray()
        prev_tick = 0
        for tick, is_on, pitch, vel in events:
            body += _vlq(tick - prev_tick)
            prev_tick = tick
            status = (0x90 if is_on else 0x80) | channel
            body += bytes([status, pitch & 0x7F, vel & 0x7F])
        body += _vlq(0) + b"\xff\x2f\x00"
        tracks_bytes.append(b"MTrk" + struct.pack(">I", len(body)) + bytes(body))

    header = b"MThd" + struct.pack(">IHHH", 6, 1, len(tracks_bytes), ticks_per_beat)
    return header + b"".join(tracks_bytes)
