"""Tier-0 deterministic arranger/mixer and Tier-1 localAi DawCopilot."""

from __future__ import annotations

from pydaw.ai.client import LocalAiClient
from pydaw.ai.schemas import ActionPlan, compile_action_plan, parse_action_plan
from pydaw.audio.analyzer import MixReport, analyze_project_mix
from pydaw.audio.engine import AudioEngine
from pydaw.core.commands import BatchCommand
from pydaw.core.project import Project

_SYSTEM_PROMPT = """You are a precise DAW symbolic planner. Return ONLY a JSON object matching:
{
  "summary": "short description",
  "actions": [
    {"type": "set_tempo", "bpm": 124},
    {"type": "add_track", "track_id": "arp_lead", "name": "Arp Lead", "instrument": "pluck_square", "volume_db": -6.0, "pan": 0.25},
    {"type": "generate_progression", "track_id": "chords", "numerals": ["i", "VI", "III", "VII"], "octave": 4, "beats_per_chord": 4.0},
    {"type": "generate_bassline", "track_id": "bass", "numerals": ["i", "VI", "III", "VII"], "octave": 2, "beats_per_chord": 4.0},
    {"type": "generate_drums", "track_id": "drums", "bars": 4, "style": "electronic"},
    {"type": "set_mix", "track_id": "bass", "volume_db": -4.5, "pan": 0.0},
    {"type": "add_effect", "track_id": "chords", "effect_type": "highpass", "params": {"cutoff_hz": 140.0}}
  ]
}
Allowed instruments: poly_saw, warm_pad, sub_bass, pluck_square, sine_keys, drums.
Allowed effect_type: highpass, lowpass, compressor, reverb, delay, gain, limiter, soft_clip.
Never emit out-of-range values. Reference existing track IDs or add_track IDs created earlier in the list."""


class DawCopilot:
    """Coordinates Tier-0 composition/mix fixes and Tier-1 localAi planning."""

    def __init__(self, client: LocalAiClient | None = None) -> None:
        self.client = client or LocalAiClient()

    def compose_seed_arrangement(
        self,
        project: Project,
        style: str = "electronic",
        bars: int = 4,
    ) -> BatchCommand:
        """Tier-0 deterministic 4-track seed arrangement compiled to a single BatchCommand."""
        style_key = style.strip().lower()
        if style_key == "trap":
            numerals = ["i", "VI", "iv", "v"]
            target_bpm = 138.0
        elif style_key == "breakbeat":
            numerals = ["i", "VII", "VI", "VII"]
            target_bpm = 132.0
        else:
            numerals = ["i", "VI", "III", "VII"]
            target_bpm = 122.0

        numerals = numerals[: max(1, min(len(numerals), bars))]
        while len(numerals) < bars:
            numerals.append(numerals[len(numerals) % 4])

        actions = [
            {"type": "set_tempo", "bpm": target_bpm},
            {
                "type": "add_track",
                "track_id": "drums",
                "name": "Drums",
                "instrument": "drums",
                "volume_db": -3.5,
                "pan": 0.0,
            },
            {
                "type": "generate_drums",
                "track_id": "drums",
                "bars": bars,
                "style": style_key if style_key in {"electronic", "trap", "breakbeat"} else "electronic",
            },
            {
                "type": "add_track",
                "track_id": "sub_bass",
                "name": "Sub Bass",
                "instrument": "sub_bass",
                "volume_db": -4.5,
                "pan": 0.0,
            },
            {
                "type": "generate_bassline",
                "track_id": "sub_bass",
                "numerals": numerals,
                "octave": 2,
                "beats_per_chord": 4.0,
                "velocity": 100,
            },
            {
                "type": "add_track",
                "track_id": "chords",
                "name": "Main Chords",
                "instrument": "poly_saw",
                "volume_db": -7.5,
                "pan": -0.18,
            },
            {
                "type": "generate_progression",
                "track_id": "chords",
                "numerals": numerals,
                "octave": 4,
                "beats_per_chord": 4.0,
                "velocity": 82,
            },
            {
                "type": "add_effect",
                "track_id": "chords",
                "effect_type": "highpass",
                "params": {"cutoff_hz": 140.0},
            },
            {
                "type": "add_track",
                "track_id": "pad",
                "name": "Atmosphere Pad",
                "instrument": "warm_pad",
                "volume_db": -9.5,
                "pan": 0.22,
            },
            {
                "type": "generate_progression",
                "track_id": "pad",
                "numerals": numerals,
                "octave": 5,
                "beats_per_chord": 4.0,
                "velocity": 70,
            },
            {
                "type": "add_effect",
                "track_id": "pad",
                "effect_type": "highpass",
                "params": {"cutoff_hz": 220.0},
            },
            {
                "type": "add_effect",
                "track_id": "pad",
                "effect_type": "reverb",
                "params": {"room_size": 0.45, "wet_level": 0.28, "dry_level": 0.85},
            },
        ]
        plan = parse_action_plan(
            {"summary": f"Tier-0 Seed Arrangement ({style_key}, {bars} bars)", "actions": actions},
            source="tier0",
        )
        return compile_action_plan(plan, project)

    def propose_mix_fixes(
        self,
        project: Project,
        engine: AudioEngine,
    ) -> tuple[MixReport, ActionPlan]:
        """Tier-0 deterministic mix analysis and concrete corrective ActionPlan."""
        report = analyze_project_mix(project, engine)
        actions: list[dict] = []
        codes = {d["code"] for d in report.diagnostics}

        if "CLIPPING" in codes or "HEADROOM_TIGHT" in codes:
            for track in project.tracks:
                if not track.mute:
                    new_vol = max(-60.0, round(track.volume_db - 2.5, 2))
                    actions.append({"type": "set_mix", "track_id": track.id, "volume_db": new_vol})

        if "TOO_QUIET" in codes:
            for track in project.tracks:
                if not track.mute:
                    new_vol = min(6.0, round(track.volume_db + 3.0, 2))
                    actions.append({"type": "set_mix", "track_id": track.id, "volume_db": new_vol})

        if "LOW_MID_MUD" in codes:
            for track in project.tracks:
                if track.instrument not in {"sub_bass", "drums"}:
                    has_hp = any(fx.effect_type == "highpass" and not fx.bypass for fx in track.fx_chain)
                    if not has_hp:
                        actions.append(
                            {
                                "type": "add_effect",
                                "track_id": track.id,
                                "effect_type": "highpass",
                                "params": {"cutoff_hz": 160.0},
                            }
                        )

        if "PHASE_RISK" in codes:
            for track in project.tracks:
                if abs(track.pan) > 0.35:
                    actions.append({"type": "set_mix", "track_id": track.id, "pan": round(track.pan * 0.5, 2)})

        if not actions and project.tracks:
            # No issues found: still return a harmless non-empty headroom check or gentle limiter
            first_id = project.tracks[0].id
            actions.append(
                {
                    "type": "add_effect",
                    "track_id": first_id,
                    "effect_type": "gain",
                    "params": {"gain_db": 0.0},
                }
            )
            summary = "Mix is balanced; no corrective gain staging needed"
        elif not actions:
            raise ValueError("Project has no tracks to mix")
        else:
            summary = f"Tier-0 Mix Fixes ({', '.join(sorted(codes))})"

        plan = parse_action_plan({"summary": summary, "actions": actions}, source="tier0")
        return report, plan

    def plan_from_prompt(
        self,
        project: Project,
        prompt: str,
        mix_report: MixReport | None = None,
    ) -> ActionPlan:
        """Delegate symbolic arrangement/mixing prompt to localAi Tier-1 SLM."""
        clean_prompt = prompt.strip()
        if not clean_prompt:
            raise ValueError("Prompt cannot be empty")
        parts = [
            "PROJECT_STATE:",
            project.to_compact_kv(),
        ]
        if mix_report is not None:
            parts.append("MIX_TELEMETRY:")
            parts.append(mix_report.to_compact_kv())
        parts.append("OPERATOR_REQUEST:")
        parts.append(clean_prompt)
        user_msg = "\n".join(parts)

        raw_json = self.client.complete_json(_SYSTEM_PROMPT, user_msg)
        return parse_action_plan(raw_json, source="tier1")
