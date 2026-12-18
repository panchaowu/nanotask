# NanoTask V2

[![CI](https://github.com/zhuzhu-Top/nanotask/actions/workflows/ci.yml/badge.svg)](https://github.com/zhuzhu-Top/nanotask/actions/workflows/ci.yml)
[![Release](https://github.com/zhuzhu-Top/nanotask/actions/workflows/release.yml/badge.svg)](https://github.com/zhuzhu-Top/nanotask/releases)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](./LICENSE)

**Cross-platform, microkernel, SDK-first AI Agent Harness & IDE WebUI.**  
跨平台微内核 AI Agent 运行时、多设备协同 SSH 工作台与现代 React IDE 控制台。

NanoTask V2 combines a tiny pure-stdlib execution kernel with composable capability packs, **session-agnostic multi-device SSH collaboration** (Local + macOS + Linux + Android + iOS in one conversation), **async multi-model subagents**, a **real interactive PTY terminal**, **MCP & Skills**, **time-machine workspace snapshots**, and an extensible **Shiki-highlighted IDE WebUI**.

---

## Key Capabilities / 核心能力

### 1. Session-Agnostic Multi-Device SSH Collaboration / 跨设备协同
- **One session, all devices**: Conversations are never locked to a single host. The AI can inspect, connect, edit files, run commands, and transfer binary/text files directly between **Local**, **macOS**, **Linux**, **Android (Toybox)**, and **iOS** in one continuous session (`host_list`, `host_connect`, `host_list_dir`, `host_read`, `host_write`, `host_exec`, `host_transfer` with SHA-256 verification).
- **Zero remote Python required**: Agentless SSH mode works out-of-the-box on macOS BSD, Linux GNU, and Android/iOS minimal shells.
- **Full WebUI SSH Manager**: Add, edit, test, browse remote directories, and delete SSH targets directly from the sidebar, supporting both key/passwordless auth and native OpenSSH `SSH_ASKPASS` password auth (persisted in SQLite, never echoed back in plaintext).

### 2. Async Multi-Model Subagents & Live Split Inspector / 异步子 Agent 监控台
- **Sync & Async background execution**: Spawn isolated child agents (`worker`, `explore`, `reviewer`, `test_runner`) with non-overlapping write-scope locking (`WriteScopeRegistry`) and `background=True` non-blocking execution (`spawn_subagent`, `subagent_list`, `subagent_status`, `subagent_wait`, `subagent_cancel`).
- **Full capability inheritance & per-subagent overrides**: Every child agent inherits all parent SSH connections, MCP tools, skills, and policies — and uses the parent model by default while supporting optional per-subagent `model` and `host` overrides.
- **Left-Tree / Right-Inspector Monitor**: Real-time streaming tree view of all root & child runs, live tool calls, streaming output, context/cache stats, and single-subagent stop controls.

### 3. Integrated Interactive PTY Terminal / 真交互式底部终端
- **Real cross-platform PTY**: Native Windows ConPTY (`pywinpty`), POSIX `pty`/`termios`, and interactive `ssh -tt` remote shells rendered with `xterm.js` + `@xterm/addon-fit`.
- **Dockable & resizable**: Docked at the bottom of the IDE workbench (`` Ctrl+` `` to toggle, drag handle to resize, maximize/restore), with instant device switching between Local and any SSH host.
- **Live Agent Tasks & Smart Completion**: Tracks running Agent background jobs in real time alongside collapsible command history, native shell `Tab` completion, and `Ctrl+Space` smart autocomplete (per-host command history + common dev/RE commands + live local/remote path completion).

### 4. MCP, Skills, Policy & Read-Only Mode / 扩展与安全护栏
- **MCP Gateway**: Connect `stdio`, `sse`, and `streamableHttp` MCP servers from `Settings -> MCP`, with health checks and one-click Claude Desktop / Cursor `mcp.json` import.
- **Skills Library**: Auto-discover `SKILL.md` directories with dual-mode loading — on-demand (`skill_list` / `skill_load`) or **Preload** directly into Block 0 (Prompt-Cache friendly).
- **Policy & Guardrails**: Configurable shell execution policy (`allow` / `ask` / `deny`), per-tool human approval gates, tool denylists, secret redaction, anti-thrash loop detection, global custom instructions, and one-click **Agent / Read-Only** mode toggle.

### 5. Prompt-Cache-First Multimodal Context Engine / 缓存优先上下文管理
- **3-Block Stable Prefix Layout**: Separates stable Block 0 (system prompt + preloaded skills + tool schemas), append-only history, and ephemeral tail so KV cache hit rates stay high (75%–90%+) across long multi-turn runs.
- **Automatic Compaction**: L1 large-output offloading & image decay (`media_retention_turns`), L2 observation clearing, and L3 structured handoff — with live occupancy & cache-hit metering in the UI.

### 6. Modern IDE WebUI, Diff Audit & Time-Machine Snapshots
- **Split-Pane IDE Workbench**: Resizable left File Tree / Sessions / Devices sidebar, inline Shiki TextMate code viewer/editor, Unified & Split Git Diff Audit with inline review comments & hunk/file revert, and right persistent AI Agent Chat dock.
- **Unified Context Chips**: Drag-and-drop files/folders, OS image/file upload, `Ctrl+V` screenshot paste, editor selection-to-chat (`Ctrl+L`), `@mention` autocomplete (`@GitChanges`, workspace files), and smart long-paste collapse.
- **Time-Machine Workspace Snapshots**: Automatic Git Shadow Index / non-Git CAS checkpoint before each run, with Restore Preview modal, 3 restore modes, and one-click **Undo Restore**.
- **Extensible Semantic Theme System**: Built-in Dark & Warm Parchment Light presets, custom accent color, font/density/width controls, live Shiki syntax token sync, and zero hardcoded palette classes.

---

## Architecture / 架构设计

NanoTask enforces strict CI-verified anti-rot invariants (`tests/architecture/test_invariants.py`):

```text
cli / server  ──►  app  ──►  packs (zero cross-pack imports)
                                │
                                ▼
                        providers / storage
                                │
                                ▼
                     platform (single OS & SSH boundary)
                                │
                                ▼
                  core (pure-stdlib microkernel, ≤12 files)
```

- **Zero Mixins** across the entire codebase.
- **Single Platform Boundary**: Only `nanotask/platform/` touches OS/PTY/Win32/POSIX APIs (Win32 JobObject & POSIX `killpg` process-tree cleanup, ConPTY/POSIX PTY, OpenSSH `SSH_ASKPASS`, `PathSandbox`, `SecretStore`).
- **UI = `render(ServerState)`**: Authoritative Python `UIProjection`, Pydantic → TypeScript zero-drift codegen (`nanotask codegen --check`), single Zustand store, and an AI Debug Bridge (`nanotask debug ui-state`).

---

## Installation / 安装

### Option 1: Install from GitHub Releases (Bundled WebUI Ready)

Download the `.whl` from [GitHub Releases](https://github.com/zhuzhu-Top/nanotask/releases) (includes pre-built React `ui_dist/`):

```bash
pip install "nanotask-2.0.0a1-py3-none-any.whl[all]"
```

### Option 2: Install from Source (Development)

```bash
git clone https://github.com/zhuzhu-Top/nanotask.git
cd nanotask
pip install -e ".[all,dev]"

# Build the React WebUI
cd ui && npm ci && npm run build && cd ..
```

---

## Quick Start / 快速上手

### Launch the IDE WebUI

```bash
# Connect to any OpenAI-compatible endpoint (OpenAI, local proxy, vLLM, Ollama, etc.)
nanotask ui --base-url http://127.0.0.1:8765/v1 --model gpt-6.2-sol --port 8787

# Optional: enable Bearer token protection for remote access
nanotask ui --base-url https://api.openai.com/v1 --api-key $OPENAI_API_KEY --token my-secret
```

Open `http://127.0.0.1:8787/` in your browser (binds `0.0.0.0:8787` by default for LAN/remote access).

### Run Headless via CLI

```bash
nanotask run "Inspect pyproject.toml and summarize dependencies" --workspace . --model gpt-5.6-sol
```

### Build a Custom Domain Agent via Python SDK

```python
from nanotask import HarnessBuilder, tool
from nanotask.packs import ContextPack, GuardrailPack, PolicyPack
from nanotask.providers import OpenAIProvider
from nanotask.server import serve_ui

@tool(name="device_ping", description="Check custom hardware status.", read_only=True)
async def device_ping(device_id: str) -> str:
    return f"{device_id}: online"

harness = (
    HarnessBuilder()
    .with_provider(OpenAIProvider(base_url="http://127.0.0.1:8765/v1", model="gpt-5.6-sol"))
    .with_tool(device_ping)
    .with_pack(ContextPack(media_retention_turns=3))
    .with_pack(GuardrailPack(max_repeat_actions=4))
    .with_pack(PolicyPack(ask_tools={"payment_confirm"}))
    .build()
)

# Attach the full NanoTask IDE WebUI in one line:
serve_ui(harness, port=8787)
```

---

## Development & Verification / 开发与测试

```bash
# Python architecture invariants, unit & integration tests
pytest -v
ruff check nanotask tests examples
mypy --python-version 3.12 nanotask
python -m nanotask codegen --out ui/src/generated/protocol.ts --check

# React UI typecheck, tests & production bundle
cd ui
npm run typecheck
npm test
npm run build
```

See `examples/minimal_agent.py`, `examples/mobile_automation_mock.py`, `docs/ARCHITECTURE.md`, and `SECURITY.md` for more details.

## License

MIT
