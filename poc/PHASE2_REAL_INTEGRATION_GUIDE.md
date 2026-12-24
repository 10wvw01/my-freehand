# PoC 第二阶段：真实业务联调操作指导

> **执行对象：** 服务器 A 上的本地 Codex  
> **目标：** 在现有 FreeHand APK Agent PoC 基础上，接入真实大模型和服务器 B 的 app-reverse MCP，完成一个真实 APK 的上传、单 Worker 逆向分析和四 Worker 并发测试。  
> **执行分支：** `poc/freehand-dual-session`

## 1. 已确认的部署信息

| 项目 | 配置 |
|---|---|
| Agent 部署位置 | 服务器 A |
| Agent 部署方式 | 单个 Docker 容器 |
| 主 Agent | FreeHand 原生 TUI |
| 逆向执行 | Reverse Worker Runner，最多 4 个 Worker |
| 大模型 Provider | `openai-chat` |
| 模型名称 | 待用户填写 |
| 模型 API Base | 待用户填写 |
| 模型 API Key | 待用户填写，使用环境变量 |
| MCP 服务 | 服务器 B 上的 `app-reverse-mcp` |
| 服务器 B 本地 MCP 地址 | `http://127.0.0.1:8080/mcp` |
| MCP 传输协议 | Streamable HTTP |
| MCP 认证 | Bearer Token |
| APK 传输方式 | 使用 app-reverse MCP 提供的上传能力 |
| 单批次最大逆向并发 | 4 |
| Runner 批次超时 | 18000 秒（5 小时） |

服务器 B 的 `127.0.0.1` 是服务器 B 自身的回环地址，服务器 A 的容器不能直接访问它。第 3 节通过 SSH 隧道解决，不要求修改服务器 B 的 MCP 监听配置。

## 2. Codex 执行要求

开始操作前：

1. 检查当前分支，确认处于 `poc/freehand-dual-session`。
2. 阅读本目录的 `README.md`、Runner、Home 配置脚本、Main/Reverse Prompt 和现有测试。
3. 先运行现有测试，记录基线结果。
4. 在现有 PoC 上完成最小必要修改，不重构架构。

必须遵守：

- 不修改 FreeHand 上游源码，不引入 MCP Adapter。
- 保持一个 Main Agent + Reverse Worker Runner + 最多四个独立 Worker 的结构。
- Main Agent 继续使用 FreeHand 原生 TUI。
- Main Agent 通过原生 Bash Tool 同步调用 Runner；整批任务结束后再继续。
- app-reverse MCP 只配置在 Worker Home，不暴露给 Main Agent。
- 不虚构 MCP 工具名称、参数、上传方式或分析 Session 接口。必须从真实 MCP Tools/List 和工具 Schema 获取。
- 不把服务器 A 的本地文件路径当成服务器 B 可直接读取的路径。
- 不把 API Key、Bearer Token 或其他凭据提交到 Git。
- 若真实 MCP 不具备 APK 上传能力，或上传接口无法接收服务器 A 的 APK 内容，停止该项测试并报告接口缺口，不要伪造成功结果或擅自改用其他传输方式。

## 3. 服务器 A 与服务器 B 建立连接

在服务器 A 宿主机执行，保持 SSH 隧道进程运行：

```bash
ssh -N \
  -o ExitOnForwardFailure=yes \
  -o ServerAliveInterval=30 \
  -o ServerAliveCountMax=3 \
  -L 127.0.0.1:18080:127.0.0.1:8080 \
  <B_SSH_USER>@<B_SSH_IP>
```

其中：

- `<B_SSH_USER>`：服务器 B 的 SSH 用户。
- `<B_SSH_IP>`：服务器 B 的内网 IP 或服务器 A 可访问的 SSH 地址。
- 服务器 B 上的 MCP 服务仍使用 `127.0.0.1:8080) 监听。
- 服务器 A 本机的 `127.0.0.1:18080` 转发到服务器 B 的 `127.0.0.1:8080)。

在服务器 A 另一个终端检查：

```bash
nc -vz 127.0.0.1 18080
```

TCP 连接成功后，容器使用的 MCP Endpoint 为：

```text
http://127.0.0.1:18080/mcp
```

注意：这是服务器 A 通过隧道访问服务器 B 的地址；不是修改服务器 B 原有 MCP Endpoint。

本指导的 Docker 命令使用 Linux 的 `--network host)，使容器能够访问服务器 A 宿主机的 SSH 隧道。若服务器 A 不是 Linux Docker 主机，Codex 应按实际 Docker 网络调整，不得直接沿用该网络参数。

## 4. 配置大模型服务

在服务器 A 的仓库根目录创建运行配置：

```bash
mkdir -p poc-runtime/freehand-main
mkdir -p poc-runtime/freehand-worker
mkdir -p sample source_materials analysis milestones
```

编辑：

`poc-runtime/freehand-main/config.json`

填写用户提供的模型信息：

```json
{
  "provider": "openai-chat",
  "model": "<填写模型名称或模型ID>",
  "api_base": "<填写OpenAI兼容API Base URL>",
  "api_key_env": "LLM_API_KEY",
  "auth": "api_key",
  "reasoning_effort": "high",
  "bash_timeout_s": 18000
}
```

说明：

- `provider` 固定为 `openai-chat`。
- `model` 填模型服务商提供的准确模型 ID。
- `api_base` 填 OpenAI Chat Completions 兼容接口的 Base URL，按服务商要求填写，通常包含 `/v1)，不要填写完整的 `/chat/completions`。
- `api_key_env` 指定从环境变量 `LLM_API_KEY` 读取 API Key。
- `bash_timeout_s` 设置为 18000 秒，满足 Main Agent 调用 Runner 的五小时超时要求。

创建密钥文件：

`poc-runtime/.env`

```bash
LLM_API_KEY=<填写大模型API_KEY>
APP_REVERSE_MCP_TOKEN=<填写服务器B的Bearer Token>
```

设置文件权限：

```bash
chmod 600 poc-runtime/.env
chmod 600 poc-runtime/freehand-main/config.json
```

确保 `poc-runtime/` 已加入仓库 `.gitignore)。不得提交上述配置和密钥。

**Worker Home 不需要手工配置模型。** 现有 `prepare_homes.py` 会复制 Main Home 的 FreeHand 配置，再单独写入 app-reverse MCP 配置。

## 5. 构建并启动 Docker

在仓库根目录构建：

```bash
docker build -f poc/Dockerfile -t apk-analysis-agent-poc .
```

先运行现有离线测试：

```bash
docker run --rm apk-analysis-agent-poc \
  python -m pytest -q /opt/apk-agent/poc/tests
```

记录测试结果。若失败，先定位并修复，不要直接进入真实联调。

启动 PoC 容器：

```bash
docker run -it --rm \
  --network host \
  --name apk-agent-poc \
  --env-file poc-runtime/.env \
  -v "$PWD/poc-runtime/freehand-main:/opt/apk-agent/freehand-main" \
  -v "$PWD/poc-runtime/freehand-worker:/opt/apk-agent/freehand-worker" \
  -v "$PWD/sample:/workspace/sample:ro" \
  -v "$PWD/source_materials:/workspace/source_materials:ro" \
  -v "$PWD/analysis:/workspace/analysis" \
  -v "$PWD/milestones:/workspace/milestones" \
  apk-analysis-agent-poc
```

后续命令均在容器内执行。

## 6. 配置并验证 MCP

使用现有脚本创建 Worker Home：

```bash
python /opt/apk-agent/poc/apk_agent_poc/prepare_homes.py \
  --main-home /opt/apk-agent/freehand-main \
  --worker-home /opt/apk-agent/freehand-worker \
  --mcp-url http://127.0.0.1:18080/mcp \
  --token-env APP_REVERSE_MCP_TOKEN
```

该脚本应完成：

- 复制 Main Home 的模型配置到 Worker Home。
- 清除 Worker Home 中继承的 MCP Server 列表。
- 只添加名为 `app-reverse` 的远程 MCP Server。
- 配置 `Authorization: Bearer ${APP_REVERSE_MCP_TOKEN}`。
- 不把 Token 明文写入 Worker 的 `config.json)。

检查 MCP 配置：

```bash
FREEHAND_HOME=/opt/apk-agent/freehand-main freehand mcp list
FREEHAND_HOME=/opt/apk-agent/freehand-worker freehand mcp list
```

验收：

- Main Home 不得出现 `app-reverse)。
- Worker Home 必须出现 `app-reverse)。

查询真实 MCP 工具清单：

```bash
FREEHAND_HOME=/opt/apk-agent/freehand-worker \
  freehand mcp tools app-reverse
```

**必须保存完整工具清单及关键工具 Schema**，至少确认：

1. APK 上传工具及其完整输入参数。
2. APK 上传成功后的返回值及样本引用字段。
3. 静态分析工具如何指定 APK 或样本引用。
4. 如果服务提供分析 Session 创建/查询/关闭工具，记录其参数和生命周期；如果没有，不要自行假设存在。
5. 工具是否支持多个独立分析任务同时操作同一 APK。

如需查看单个工具 Schema：

```bash
FREEHAND_HOME=/opt/apk-agent/freehand-worker \
  freehand mcp tools app-reverse <实际工具名称>
```

## 7. 完成 APK 上传与单 Worker 测试

将待测 APK 放入服务器 A 仓库的：

`sample/<APK文件名>.apk`

APK 样本只读，不修改原始文件。

Codex 根据第 6 节获取的真实上传工具 Schema，完成最小可用的 APK 上传流程：

1. 从 `/workspace/sample/` 读取 APK。
2. 按服务器 B 实际接口要求传输 APK 内容；若接口要求 Base64 或分块，按其 Schema 和大小限制实现。
3. 上传成功后记录服务器 B 返回的样本引用。
4. 对上传结果进行核验；如服务支持文件摘要，核对 SHA256。
5. 将样本引用传递给 Worker，使 Worker 对服务器 B 上的这份 APK 执行分析。

不要只把 `/workspace/sample/xxx.apk` 这个路径传给远程服务器，除非服务器 B 明确具备访问该路径的共享文件系统。

当前 PoC 的 Runner 已支持任务批次、独立 FreeHand Session、独立工作区、最多四路并发和五小时批次超时，但尚未内置特定 app-reverse 上传工具的调用逻辑。Codex 应根据真实 Schema 做最小改造，并补充对应测试。

更新 Reverse Worker Prompt，使其明确使用上传成功返回的样本引用，而不是默认认为服务器 B 可以读取服务器 A 的本地 APK 路径。

先准备一条任务，任务内容聚焦于当前 APK 的 BAL 静态调用链：

- 后台 Activity 启动条件。
- Activity 启动执行点。
- 广告展示入口。
- 关键参数来源。
- CALL、DATA_FLOW、CONTROL_DEP 与 GAP 证据。

任务 JSON 格式沿用 Runner 当前的 `tasks` 数组结构。每个任务携带真实上传接口返回的样本引用字段；具体字段名由 Codex 根据实际 MCP 工具契约统一确定，并写入 Worker Prompt。

单 Worker 执行：

```bash
python /opt/apk-agent/poc/apk_agent_poc/runner.py \
  --tasks-file /workspace/analysis/reverse-batch.json \
  --workspace-root /workspace \
  --worker-home /opt/apk-agent/freehand-worker \
  --max-workers 1 \
  --timeout-s 18000
```

验收：

- Worker 成功启动并调用真实 app-reverse MCP 工具。
- 分析目标确实是本次上传的 APK。
- 返回可定位的代码证据和调用链结论。
- Worker 结果、日志和分析文件均落入本次批次目录。
- 不得把 MCP 工具调用成功等同于逆向分析成功。

## 8. 四 Worker 并发测试

单 Worker 验收通过后，再将同一 APK 的样本引用分配给四条独立任务：

| Worker | 任务 |
|---|---|
| R1 | Manifest、入口组件、后台 Activity 启动条件 |
| R2 | BAL 启动调用链、开关判断和参数来源 |
| R3 | 广告业务入口、广告 SDK 调用链及素材加载路径 |
| R4 | 云端配置、广告位 ID 来源、Native/加固边界 |

四条任务应相互独立、避免重复做同一段全量分析。每个 Worker 使用独立 FreeHand Session 和工作区。

执行：

```bash
python /opt/apk-agent/poc/apk_agent_poc/runner.py \
  --tasks-file /workspace/analysis/reverse-batch.json \
  --workspace-root /workspace \
  --worker-home /opt/apk-agent/freehand-worker \
  --max-workers 4 \
  --timeout-s 18000
```

验收：

- 四个 Worker 均获得独立 FreeHand Session 和工作区。
- 四个 Worker 使用同一个已上传 APK 的样本引用。
- 实际并发数不超过 4。
- Runner 阻塞等待整批任务结束。
- 单个 Worker 失败不应导致其他 Worker 的结果丢失。
- 批次结果明确列出每个 Worker 的成功/失败状态和产物路径。

如果 app-reverse 的分析 Session 是有状态的，必须依据真实服务接口为并行任务分配独立 Session；如果工具本身无状态或由服务端按请求隔离，则按实际机制执行，不额外引入虚构的 Session 管理层。

## 9. 启动 Main Agent TUI

在容器内执行：

```bash
python /opt/apk-agent/poc/apk_agent_poc/start_main.py \
  --home /opt/apk-agent/freehand-main \
  --workspace /workspace
```

在 FreeHand TUI 中验证：

1. Main Agent 可以正常调用已配置的大模型。
2. Main Agent 可以通过原生 Bash Tool 调用 Runner。
3. Main Agent 不直接访问 app-reverse MCP。
4. Runner 调用是阻塞式的，整批逆向任务完成后 Main Agent 才继续。
5. Main Agent 可以读取 Worker 归档在共享工作区中的分析产物。

Main Agent 的 Bash Tool 超时必须为 18000 秒。FreeHand 配置项为 `bash_timeout_s`，不要只设置 Runner 的 `--timeout-s` 而遗漏外层 Bash 超时。

## 10. 结果归档与验收报告

所有测试产物写入：

```text
/workspace/analysis/reverse-batches/<batch_id>/
```

每个 Worker 的日志、结果和工作区应独立保存。Codex 完成测试后，输出一份简明报告，至少包含：

| 项目 | 结果 |
|---|---|
| Git 分支及提交 | 实际分支、Commit |
| 离线测试 | 通过数/失败数 |
| 大模型连通性 | 成功/失败及模型 ID |
| MCP 连通性 | 成功/失败 |
| MCP 工具清单 | 上传工具、分析工具名称 |
| APK 上传 | 成功/失败、样本引用、SHA256（如可获取） |
| 单 Worker | 成功/失败、耗时、证据目录 |
| 四 Worker | 成功/失败、实际并发数、批次耗时 |
| Session 隔离 | 验证结果及服务端实际机制 |
| 遗留问题 | 明确列出阻塞项 |

测试通过后，将必要的代码修改、测试和文档提交到当前 PoC 分支。不要提交真实 APK、模型 API Key、MCP Token 或其他敏感材料。

## 11. 本次 PoC 的范围边界

本阶段只验证：

- FreeHand Main TUI 和模型服务。
- Reverse Worker Runner。
- app-reverse Streamable HTTP MCP 接入。
- APK 上传和静态逆向分析。
- 单 Worker 与四 Worker 并发执行。
- Worker 结果回传和 Main Agent 汇总。

本 PoC 镜像不包含 ADB、Frida、IDA、JADX 或生产 ASC MCP。手机动态复现、系统取证和最终 BAL L1/L2/L3 定级不属于本阶段验收范围。
