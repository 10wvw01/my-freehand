from __future__ import annotations

import fcntl
import json
import os
import pty
import re
import select
import shutil
import signal
import struct
import subprocess
import sys
import termios
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

POC_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(POC_ROOT))

from apk_agent_poc.prepare_homes import prepare_worker_home
from apk_agent_poc.runner import run_batch
from apk_agent_poc.start_main import prepare_main_session


def _json_response(handler: BaseHTTPRequestHandler, payload: dict[str, Any], status: int = 200) -> None:
    data = json.dumps(payload).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", str(len(data)))
    handler.end_headers()
    handler.wfile.write(data)


def _text(item: Any) -> str:
    if isinstance(item, str):
        return item
    if isinstance(item, dict):
        return " ".join(_text(value) for value in item.values())
    if isinstance(item, list):
        return " ".join(_text(value) for value in item)
    return ""


def _sse_events(output: list[dict[str, Any]], response_id: str) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = [
        {"type": "response.created", "response": {"id": response_id, "status": "in_progress", "output": []}}
    ]
    for index, item in enumerate(output):
        events.append({
            "type": "response.output_item.added",
            "output_index": index,
            "item": {**item, "status": "in_progress"},
        })
        if item.get("type") == "message":
            for part in item.get("content", []):
                events.append({
                    "type": "response.output_text.delta",
                    "output_index": index,
                    "delta": part.get("text", ""),
                })
        events.append({"type": "response.output_item.done", "output_index": index, "item": item})
    events.append({
        "type": "response.completed",
        "response": {
            "id": response_id,
            "status": "completed",
            "model": "poc-model",
            "output": [],
            "usage": {
                "input_tokens": 1200,
                "input_tokens_details": {"cached_tokens": 0},
                "output_tokens": 80,
                "output_tokens_details": {"reasoning_tokens": 0},
            },
        },
    })
    return events


class FakeResponses:
    """Local scripted Responses API. It never calls a real model or external endpoint."""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.lock = threading.Lock()
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_: Any) -> None:
                pass

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length))
                with owner.lock:
                    owner.requests.append(body)
                    request_number = len(owner.requests)
                instructions = str(body.get("instructions") or "")
                input_items = body.get("input") or []
                combined = _text(input_items)
                if "MAIN_POC_PROMPT" in instructions:
                    output = [{
                        "type": "message",
                        "id": f"main-msg-{request_number}",
                        "role": "assistant",
                        "status": "completed",
                        "content": [{"type": "output_text", "text": "MAIN_TUI_SMOKE_OK", "annotations": []}],
                    }]
                else:
                    match = re.search(r'"task_id"\s*:\s*"([^"]+)"', combined)
                    task_id = match.group(1) if match else "unknown"
                    has_tool_output = any(
                        isinstance(item, dict) and item.get("type") == "function_call_output"
                        for item in input_items
                    )
                    if has_tool_output:
                        text = f"WORKER_POC_OK task_id={task_id}"
                        output = [{
                            "type": "message",
                            "id": f"worker-msg-{request_number}",
                            "role": "assistant",
                            "status": "completed",
                            "content": [{"type": "output_text", "text": text, "annotations": []}],
                        }]
                    else:
                        arguments = json.dumps({"task_id": task_id}, ensure_ascii=False)
                        command = f"freehand mcp call app-reverse echo_task '{arguments}' --timeout 30"
                        output = [{
                            "type": "function_call",
                            "id": f"fc-{request_number}",
                            "call_id": f"call-{request_number}",
                            "name": "bash",
                            "arguments": json.dumps({"command": command, "timeout_s": 60}),
                        }]

                response_id = f"poc-response-{request_number}"
                events = _sse_events(output, response_id)
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "close")
                self.end_headers()
                for event in events:
                    payload = json.dumps(event, ensure_ascii=False)
                    self.wfile.write(f"event: {event['type']}\ndata: {payload}\n\n".encode("utf-8"))
                self.wfile.flush()
                self.close_connection = True

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)


class FakeMCP:
    """A minimal Streamable HTTP MCP endpoint with one concurrency-observed test tool."""

    def __init__(self, delay_s: float = 0.35) -> None:
        self.delay_s = delay_s
        self.active = 0
        self.max_active = 0
        self.calls: list[str] = []
        self.lock = threading.Lock()
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_: Any) -> None:
                pass

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                request = json.loads(self.rfile.read(length))
                method = request.get("method")
                request_id = request.get("id")
                if method == "notifications/initialized":
                    self.send_response(202)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                if method == "initialize":
                    _json_response(self, {
                        "jsonrpc": "2.0",
                        "id": request_id,
                        "result": {
                            "protocolVersion": "2025-06-18",
                            "capabilities": {"tools": {}},
                            "serverInfo": {"name": "fake-app-reverse", "version": "poc"},
                        },
                    })
                    return
                if method == "tools/list":
                    _json_response(self, {
                        "jsonrpc": "2.0",
                        "id": request_id,
                        "result": {
                            "tools": [{
                                "name": "echo_task",
                                "description": "Return the task identifier for the FreeHand PoC.",
                                "inputSchema": {
                                    "type": "object",
                                    "properties": {"task_id": {"type": "string"}},
                                    "required": ["task_id"],
                                },
                            }]
                        },
                    })
                    return
                if method == "tools/call":
                    arguments = (request.get("params") or {}).get("arguments") or {}
                    task_id = str(arguments.get("task_id") or "missing")
                    with owner.lock:
                        owner.active += 1
                        owner.max_active = max(owner.max_active, owner.active)
                        owner.calls.append(task_id)
                    time.sleep(owner.delay_s)
                    with owner.lock:
                        owner.active -= 1
                    _json_response(self, {
                        "jsonrpc": "2.0",
                        "id": request_id,
                        "result": {
                            "content": [{"type": "text", "text": f"MCP_OK task_id={task_id}"}],
                            "isError": False,
                        },
                    })
                    return
                _json_response(self, {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "error": {"code": -32601, "message": f"unsupported method: {method}"},
                })

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/mcp"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)


def _write_home(home: Path, model_url: str, *, mcp_url: str | None = None) -> None:
    home.mkdir(parents=True, exist_ok=True)
    config: dict[str, Any] = {
        "provider": "openai-responses",
        "model": "poc-model",
        "api_base": model_url + "/v1",
        "api_key_env": "POC_API_KEY",
        "auth": "auto",
        "stream": True,
        "session_titles": "off",
        "reasoning_effort": "low",
        "max_turns": 5,
    }
    if mcp_url:
        config["mcp_servers"] = {"app-reverse": {"url": mcp_url}}
    (home / "config.json").write_text(json.dumps(config, indent=2), encoding="utf-8")


def test_worker_home_isolated_and_copies_auth(tmp_path: Path) -> None:
    main_home = tmp_path / "main-home"
    worker_home = tmp_path / "worker-home"
    main_home.mkdir()
    (main_home / "config.json").write_text(json.dumps({
        "provider": "openai-responses",
        "model": "poc-model",
        "mcp_servers": {"should-not-leak": {"url": "http://127.0.0.1:1/mcp"}},
    }), encoding="utf-8")
    (main_home / "auth.json").write_text('{"test":"credential"}', encoding="utf-8")

    result = prepare_worker_home(main_home, worker_home, "http://127.0.0.1:9000/mcp")
    worker_config = json.loads((worker_home / "config.json").read_text(encoding="utf-8"))
    main_config = json.loads((main_home / "config.json").read_text(encoding="utf-8"))

    assert "should-not-leak" in main_config["mcp_servers"]
    assert set(worker_config["mcp_servers"]) == {"app-reverse"}
    assert worker_config["mcp_servers"]["app-reverse"]["url"] == "http://127.0.0.1:9000/mcp"
    assert worker_config["mcp_servers"]["app-reverse"]["headers"]["Authorization"] == (
        "Bearer " + "$" + "{APP_REVERSE_MCP_TOKEN}"
    )
    assert result["auth_copied"] is True
    assert (worker_home / "auth.json").read_text(encoding="utf-8") == '{"test":"credential"}'


def test_four_headless_workers_run_concurrently_and_call_streamable_http_mcp(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    freehand_bin = shutil.which("freehand")
    if not freehand_bin:
        pytest.skip("FreeHand CLI is not installed; CI installs the pinned upstream package")

    model = FakeResponses()
    mcp_server = FakeMCP()
    try:
        main_home = tmp_path / "main-home"
        worker_home = tmp_path / "worker-home"
        _write_home(main_home, model.url)
        _write_home(worker_home, model.url, mcp_url=mcp_server.url)

        workspace_root = tmp_path / "workspace"
        (workspace_root / "sample").mkdir(parents=True)
        (workspace_root / "source_materials").mkdir()
        tasks_file = tmp_path / "tasks.json"
        tasks_file.write_text(json.dumps({
            "tasks": [
                {"task_id": f"R{i}", "task": f"Perform isolated static analysis for task R{i}."}
                for i in range(1, 5)
            ]
        }), encoding="utf-8")

        monkeypatch.setenv("POC_API_KEY", "not-a-real-key")
        monkeypatch.setenv("FREEHAND_HOME", str(main_home))
        result = run_batch(
            tasks_file=tasks_file,
            workspace_root=workspace_root,
            worker_home=worker_home,
            prompt_file=POC_ROOT / "prompts" / "reverse.md",
            max_workers=4,
            timeout_s=180,
            freehand_bin=freehand_bin,
            batch_id="four-worker-test",
        )

        assert result["status"] == "success", json.dumps(result, indent=2)
        assert result["succeeded"] == 4
        assert result["failed"] == 0
        assert len({item["session_id"] for item in result["results"]}) == 4
        assert len({item["workspace"] for item in result["results"]}) == 4
        assert mcp_server.calls and set(mcp_server.calls) == {"R1", "R2", "R3", "R4"}
        assert 2 <= mcp_server.max_active <= 4
        worker_prompt_requests = [
            request for request in model.requests
            if "REVERSE_POC_PROMPT" in str(request.get("instructions"))
        ]
        assert len(worker_prompt_requests) >= 4
        assert all(
            [tool.get("name") for tool in request.get("tools", [])] == ["bash"]
            for request in worker_prompt_requests
        )

        for item in result["results"]:
            session_prompt = Path(item["session_dir"]) / "prompt.md"
            task_file = Path(item["session_dir"]) / "task.md"
            assert "Reverse Engineering Analyst — PoC Prompt" in session_prompt.read_text(encoding="utf-8")
            assert "{{WORKER_WORKSPACE}}" not in session_prompt.read_text(encoding="utf-8")
            assert "app-reverse" in task_file.read_text(encoding="utf-8")
            assert f"WORKER_POC_OK task_id={item['task_id']}" in item["summary"]
    finally:
        model.close()
        mcp_server.close()


@pytest.mark.skipif(os.name != "posix", reason="the TUI smoke test uses a POSIX pseudo-terminal")
def test_main_agent_starts_in_native_tui_with_its_own_prompt(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    freehand_bin = shutil.which("freehand")
    if not freehand_bin:
        pytest.skip("FreeHand CLI is not installed; CI installs the pinned upstream package")

    model = FakeResponses()
    master_fd = slave_fd = None
    process: subprocess.Popen[bytes] | None = None
    reader_stop = threading.Event()
    try:
        main_home = tmp_path / "main-home"
        _write_home(main_home, model.url)
        workspace = tmp_path / "workspace"
        workspace.mkdir()
        monkeypatch.setenv("POC_API_KEY", "not-a-real-key")
        monkeypatch.setenv("FREEHAND_HOME", str(main_home))

        session_dir = prepare_main_session(main_home, workspace, POC_ROOT / "prompts" / "main.md")
        assert "MAIN_POC_PROMPT" in (session_dir / "prompt.md").read_text(encoding="utf-8")

        master_fd, slave_fd = pty.openpty()
        fcntl.ioctl(slave_fd, termios.TIOCSWINSZ, struct.pack("HHHH", 30, 120, 0, 0))
        env = os.environ.copy()
        env["FREEHAND_HOME"] = str(main_home)
        env["POC_API_KEY"] = "not-a-real-key"
        env["TERM"] = "xterm-256color"
        process = subprocess.Popen(
            [freehand_bin, "--resume", session_dir.name],
            cwd=workspace,
            env=env,
            stdin=slave_fd,
            stdout=slave_fd,
            stderr=slave_fd,
            start_new_session=True,
        )
        os.close(slave_fd)
        slave_fd = None

        def drain_terminal() -> None:
            while not reader_stop.is_set():
                ready, _, _ = select.select([master_fd], [], [], 0.1)
                if not ready:
                    continue
                try:
                    data = os.read(master_fd, 8192)
                except OSError:
                    return
                if not data:
                    return

        reader = threading.Thread(target=drain_terminal, daemon=True)
        reader.start()
        time.sleep(1.0)
        os.write(master_fd, b"MAIN_TUI_TASK: Say MAIN_TUI_SMOKE_OK exactly.\r")

        deadline = time.monotonic() + 20
        observed = False
        while time.monotonic() < deadline:
            with model.lock:
                observed = any("MAIN_POC_PROMPT" in str(item.get("instructions")) for item in model.requests)
            if observed:
                break
            if process.poll() is not None:
                break
            time.sleep(0.1)

        assert observed, "FreeHand TUI did not send a request using the Main Agent prompt"
        main_requests = [
            request for request in model.requests
            if "MAIN_POC_PROMPT" in str(request.get("instructions"))
        ]
        assert main_requests
        assert set(tool.get("name") for tool in main_requests[0].get("tools", [])) == {
            "bash", "request_user_input"
        }
        assert process.poll() is None, "FreeHand TUI exited before the smoke test completed"
    finally:
        reader_stop.set()
        if process is not None and process.poll() is None:
            try:
                os.killpg(process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
        if slave_fd is not None:
            os.close(slave_fd)
        if master_fd is not None:
            os.close(master_fd)
        model.close()
