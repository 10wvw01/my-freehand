"""Create a role-prompted FreeHand session and enter the native interactive TUI."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from pathlib import Path


def prepare_main_session(home: Path, workspace: Path, prompt_file: Path) -> Path:
    home = home.resolve()
    workspace = workspace.resolve()
    prompt_file = prompt_file.resolve()
    if not prompt_file.is_file():
        raise FileNotFoundError(f"Main Agent prompt not found: {prompt_file}")

    os.environ["FREEHAND_HOME"] = str(home)
    from freehand import session

    settings = session.read_settings()
    mcp_servers = settings.get("mcp_servers") if isinstance(settings.get("mcp_servers"), dict) else {}
    if "app-reverse" in mcp_servers:
        raise RuntimeError(
            "Main Agent FREEHAND_HOME must not configure app-reverse; keep that server in Worker Home only"
        )

    session_dir = session.create(workspace, interactive=True, project=False)
    prompt = prompt_file.read_text(encoding="utf-8")
    (session_dir / "prompt.md").write_text(prompt.rstrip() + "\n", encoding="utf-8")
    return session_dir


def main() -> int:
    parser = argparse.ArgumentParser(description="Start the APK Main Agent in FreeHand's native TUI.")
    parser.add_argument("--home", type=Path, default=Path("/opt/apk-agent/freehand-main"))
    parser.add_argument("--workspace", type=Path, default=Path("/workspace"))
    parser.add_argument(
        "--prompt-file",
        type=Path,
        default=Path(__file__).resolve().parents[1] / "prompts" / "main.md",
    )
    parser.add_argument("--resume", default=None, help="resume an existing Main Agent session ID")
    parser.add_argument("--prepare-only", action="store_true", help="create a session and print its ID without TUI")
    parser.add_argument("--freehand-bin", default=shutil.which("freehand") or "freehand")
    args = parser.parse_args()

    os.environ["FREEHAND_HOME"] = str(args.home.resolve())
    if args.resume:
        session_id = args.resume
    else:
        session_dir = prepare_main_session(args.home, args.workspace, args.prompt_file)
        session_id = session_dir.name

    if args.prepare_only:
        print(session_id)
        return 0

    command = [args.freehand_bin, "--resume", session_id]
    os.execvp(command[0], command)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
