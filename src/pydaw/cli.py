"""Command-line interface for pydaw-ai (`demo`, `analyze`, `serve`)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from pydaw.ai.copilot import DawCopilot
from pydaw.audio.analyzer import analyze_project_mix
from pydaw.audio.engine import AudioEngine
from pydaw.core.commands import CommandStack
from pydaw.core.project import Project
from pydaw.server.app import DawStudioState, create_server


def _cmd_demo(args: argparse.Namespace) -> int:
    project = Project(name="Demo Session", bpm=122.0, key_root="A", scale="natural_minor")
    stack = CommandStack()
    engine = AudioEngine()
    copilot = DawCopilot()

    cmd = copilot.compose_seed_arrangement(project, style=args.style, bars=args.bars)
    stack.execute(cmd, project)

    wav_path = engine.export_wav(project, args.out)
    midi_path = engine.export_midi(project, args.midi)
    report = analyze_project_mix(project, engine)

    print(
        json.dumps(
            {
                "ok": True,
                "wav": str(wav_path),
                "midi": str(midi_path),
                "tracks": len(project.tracks),
                "mix": report.master.to_dict(),
                "diagnostics": report.diagnostics,
            },
            indent=2,
        )
    )
    return 0


def _cmd_analyze(args: argparse.Namespace) -> int:
    project = Project.load_json(args.project)
    engine = AudioEngine()
    copilot = DawCopilot()
    report, plan = copilot.propose_mix_fixes(project, engine)
    print(
        json.dumps(
            {
                "ok": True,
                "report": report.to_dict(),
                "suggested_plan": plan.to_dict(),
            },
            indent=2,
        )
    )
    return 0


def _cmd_serve(args: argparse.Namespace) -> int:
    project = Project.load_json(args.project) if args.project else Project(name="Sovereign Session")
    state = DawStudioState(project=project)
    server = create_server(host=args.host, port=args.port, state=state)
    print(f"[pydaw-ai] Studio listening on http://{args.host}:{args.port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[pydaw-ai] Shutting down studio server.")
    finally:
        server.server_close()
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="pydaw", description="pydaw-ai sovereign Python DAW CLI")
    sub = parser.add_subparsers(dest="subcommand", required=True)

    p_demo = sub.add_parser("demo", help="Compose a Tier-0 seed arrangement and export WAV + MIDI")
    p_demo.add_argument("--style", default="electronic", choices=["electronic", "trap", "breakbeat"])
    p_demo.add_argument("--bars", type=int, default=4)
    p_demo.add_argument("--out", default="renders/demo.wav")
    p_demo.add_argument("--midi", default="renders/demo.mid")
    p_demo.set_defaults(func=_cmd_demo)

    p_analyze = sub.add_parser("analyze", help="Run Tier-0 mix diagnostics on a project JSON file")
    p_analyze.add_argument("--project", required=True, help="Path to project JSON")
    p_analyze.set_defaults(func=_cmd_analyze)

    p_serve = sub.add_parser("serve", help="Start the local Studio HTTP server & Vanilla UI")
    p_serve.add_argument("--host", default="127.0.0.1")
    p_serve.add_argument("--port", type=int, default=8780)
    p_serve.add_argument("--project", default=None)
    p_serve.set_defaults(func=_cmd_serve)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
