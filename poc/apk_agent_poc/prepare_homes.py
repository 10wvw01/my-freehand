"""Prepare an isolated Worker FREEHAND_HOME without exposing its MCP server to the Main Agent."""
from __future__ import annotations

import argparse
import json
import os
import shutil
from pathlib import Path
from typing import Any


def prepare_worker_home(
    main_home: Path,
    worker_home: Path,
    mcp_url: str,
    token_env: str | None = "APP_REVERSE_MCP_TOKEN",
) -> dict[str, Any]:
    main_home = main_home.resolve()
    worker_home = worker_home.resolve()
    if main_home == worker_home:
        raise ValueError("Main and Worker FREEHAND_HOME directories must be different")
    if not mcp_url.startswith(("http://", "https://")):
        raise ValueError("MCP URL must be an HTTP(S) Streamable HTTP endpoint")

    worker_home.mkdir(parents=True, exist_ok=True, mode=0o700)
    source_config = main_home / "config.json"
    settings: dict[str, Any] = {}
    if source_config.is_file():
        loaded = json.loads(source_config.read_text(encoding="utf-8"))
        if not isinstance(loaded, dict):
            raise ValueError(f"{source_config} must contain a JSON object")
        settings = dict(loaded)

    # Copy the Main Agent's model/provider preferences, but never inherit its MCP
    # server list. The Worker Home receives only the reverse-analysis endpoint.
    settings.pop("mcp_servers", None)
    headers = {}
    if token_env:
        headers["Authorization"] = "Bearer " + "$" + "{" + token_env + "}"
    settings["mcp_servers"] = {
        "app-reverse": {
            "url": mcp_url,
            **({"headers": headers} if headers else {}),
        }
    }
    config_path = worker_home / "config.json"
    temp_path = config_path.with_suffix(".json.tmp")
    temp_path.write_text(json.dumps(settings, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.chmod(temp_path, 0o600)
    os.replace(temp_path, config_path)

    auth_source = main_home / "auth.json"
    auth_target = worker_home / "auth.json"
    copied_auth = False
    if auth_source.is_file():
        shutil.copy2(auth_source, auth_target)
        os.chmod(auth_target, 0o600)
        copied_auth = True

    os.chmod(worker_home, 0o700)
    return {
        "worker_home": str(worker_home),
        "config_file": str(config_path),
        "auth_copied": copied_auth,
        "mcp_server": "app-reverse",
        "mcp_url": mcp_url,
        "token_env": token_env,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Create the Worker FreeHand Home and configure app-reverse MCP.")
    parser.add_argument("--main-home", type=Path, default=Path("/opt/apk-agent/freehand-main"))
    parser.add_argument("--worker-home", type=Path, default=Path("/opt/apk-agent/freehand-worker"))
    parser.add_argument("--mcp-url", required=True)
    parser.add_argument("--token-env", default="APP_REVERSE_MCP_TOKEN")
    parser.add_argument("--no-auth-header", action="store_true")
    args = parser.parse_args()

    result = prepare_worker_home(
        args.main_home,
        args.worker_home,
        args.mcp_url,
        token_env=None if args.no_auth_header else args.token_env,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if not result["auth_copied"]:
        print(
            "No auth.json was copied. Provide the same model API key through the environment, "
            "or sign in/configure credentials for the Worker Home.",
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
