# FreeHand APK Agent Engine — PoC

## Phase 2 real integration

See [PoC 第二阶段：真实业务联调操作指导](PHASE2_REAL_INTEGRATION_GUIDE.md) for model configuration, remote MCP access, APK upload, and single-/four-Worker validation.


This PoC validates the V1.0 runtime topology in one Docker container:

- one Main Agent using the native FreeHand interactive TUI;
- one Reverse Worker Runner invoked by the Main Agent's native Bash tool;
- up to four independent FreeHand Headless Sessions per batch;
- a separate Worker FREEHAND_HOME containing the app-reverse Streamable HTTP MCP endpoint;
- an independent writable workspace per reverse task;
- synchronous batch completion and a JSON result returned to the caller.

It does not modify or fork Microsoft FreeHand. The image pins upstream commit
09a407e71fa2f7a193e88983005b41d34ce24b01 for repeatable validation.

The prompts in this PoC are short smoke-test prompts, not the production Main/Reverse prompts supplied for the APK investigation workflow. Replace them with the frozen production prompts after the runtime PoC passes.

## 1. Build

Run from the repository root:

    docker build -f poc/Dockerfile -t apk-analysis-agent-poc .

## 2. Run the offline integration tests

The tests use a local fake Responses API and a local fake Streamable HTTP MCP server. They do not call a real model, connect to a phone, or access the production reverse MCP service.

    docker run --rm apk-analysis-agent-poc python -m pytest -q /opt/apk-agent/poc/tests

The integration tests verify:

1. Main Agent session creation, role prompt injection, and startup in a real FreeHand TUI attached to a pseudo-terminal. The TUI's native interactive tool set includes Bash and request_user_input.
2. Headless Worker sessions receive only the Bash tool; request_user_input is a TUI interaction capability, not an MCP tool.
3. Worker Home isolation: app-reverse is present only in Worker Home.
4. Four independent Headless Sessions with unique workspaces.
5. Each Worker calls the fake Streamable HTTP MCP endpoint through the FreeHand MCP CLI.
6. The Runner waits for the complete batch and collects all four final responses.
7. The observed MCP tool-call concurrency reaches at least two and never exceeds four.

## 3. Start the analysis container

Example for Linux:

    docker run -it --rm --name apk-agent-poc \
      --add-host=host.docker.internal:host-gateway \
      -e OPENAI_API_KEY \
      -e APP_REVERSE_MCP_TOKEN \
      -v "$PWD/sample:/workspace/sample:ro" \
      -v "$PWD/source_materials:/workspace/source_materials:ro" \
      -v "$PWD/analysis:/workspace/analysis" \
      -v "$PWD/milestones:/workspace/milestones" \
      apk-analysis-agent-poc

If app-reverse-mcp runs on the Docker host, use an address such as
http://host.docker.internal:8000/mcp. Do not use 127.0.0.1 for a service running on the host: inside the container it refers to the container itself. If the MCP server runs in the same container, localhost is appropriate.

The PoC image intentionally does not install ADB, Frida, JADX, IDA, or the production ASC MCP. Those remain part of the full analysis environment and are outside this Agent Runtime PoC.

## 4. Prepare the two FreeHand Homes

The Main Agent and Workers use the same FreeHand installation but separate FREEHAND_HOME directories:

- /opt/apk-agent/freehand-main
- /opt/apk-agent/freehand-worker

Configure/sign in to Main Home first. For an API-key setup, pass the required key through the container environment. If using FreeHand OAuth credentials, sign in to Main Home and let the preparation script copy auth.json into Worker Home with restrictive file permissions.

Prepare Worker Home with the actual Streamable HTTP MCP endpoint:

    python /opt/apk-agent/poc/apk_agent_poc/prepare_homes.py \
      --main-home /opt/apk-agent/freehand-main \
      --worker-home /opt/apk-agent/freehand-worker \
      --mcp-url http://host.docker.internal:8000/mcp

By default, the Worker MCP Authorization header refers to APP_REVERSE_MCP_TOKEN. The token value is read from the environment at call time and is not written into config.json. If the MCP endpoint has no authentication, add --no-auth-header.

The preparation script copies Main Home's FreeHand settings and auth.json, removes its MCP server list, and adds only app-reverse to Worker Home. It does not change Main Home.

Check the two configurations:

    FREEHAND_HOME=/opt/apk-agent/freehand-main freehand mcp list
    FREEHAND_HOME=/opt/apk-agent/freehand-worker freehand mcp list

The Main Home must not list app-reverse. Worker Home must list app-reverse.

## 5. Start the Main Agent TUI

    python /opt/apk-agent/poc/apk_agent_poc/start_main.py \
      --home /opt/apk-agent/freehand-main \
      --workspace /workspace

This creates a new Main Agent Session, writes the complete Main role prompt into that Session's prompt.md before the model starts, then enters the native FreeHand TUI.

To reopen a previous Main Session:

    python /opt/apk-agent/poc/apk_agent_poc/start_main.py \
      --home /opt/apk-agent/freehand-main \
      --workspace /workspace \
      --resume SESSION_ID

## 6. Submit a reverse batch

Create /workspace/analysis/reverse-batch.json:

    {
      "tasks": [
        {
          "task_id": "R1",
          "task": "Locate the BAL background Activity launch condition and its call chain.",
          "known_context": "Use only evidence from the current APK."
        },
        {
          "task_id": "R2",
          "task": "Trace the advertisement entry point and identify the parameters passed to it."
        },
        {
          "task_id": "R3",
          "task": "Trace cloud configuration parsing, caching, and the source of the ad-slot identifier."
        },
        {
          "task_id": "R4",
          "task": "Identify relevant native boundaries and determine whether the required Java code is visible."
        }
      ]
    }

The Main Agent invokes the Runner through its native Bash tool:

    python /opt/apk-agent/poc/apk_agent_poc/runner.py \
      --tasks-file /workspace/analysis/reverse-batch.json \
      --workspace-root /workspace \
      --worker-home /opt/apk-agent/freehand-worker \
      --max-workers 4 \
      --timeout-s 18000

Set the Bash tool timeout to 18000 seconds for this call. The Runner itself enforces the same overall batch deadline. It queues tasks beyond the concurrency limit, waits for every task to reach a terminal state, and returns a concise JSON result.

Full artifacts are written to:

    /workspace/analysis/reverse-batches/<batch_id>/
      batch-result.json
      workers/<task_id>/
        session_id.txt
        result.json
        runtime/stdout.jsonl
        runtime/stderr.log
        workspace/analysis/notes/
        workspace/analysis/scripts/
        workspace/analysis/evidence/

Each Worker gets its own FreeHand Session and writable workspace. APK samples and source materials remain shared read-only inputs at /workspace/sample and /workspace/source_materials.

## 7. Current PoC boundaries

- The Runner uses FreeHand's Python session-creation API to create a native Session directory, replaces that Session's prompt.md before startup, then invokes the normal FreeHand CLI with --resume and -p. The runtime and Agent Loop are not modified.
- The upstream Session creation API is an integration point, not a stable public API. The PoC pins an upstream commit; an upstream upgrade requires rerunning the compatibility tests.
- Main and Worker Home are separate. The PoC copies auth.json for OAuth-based setups; production credential lifecycle and concurrent refresh behavior should be reviewed before deployment. API-key environment variables are also supported.
- The real app-reverse server must be concurrency-safe for up to four concurrent Worker sessions.
- This PoC verifies batch blocking, but it does not yet implement a live Worker monitor inside the Main TUI. Per-Worker logs and JSON status files are the monitoring surface.
- The five-hour deadline is the whole batch deadline, not five hours per queued Worker.
- The smoke prompts are not a substitute for the full production business prompts or the BAL evidence/reporting contract.
