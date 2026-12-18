# NanoTask V2 彻底重构实施方案（定稿可执行版）

> **版本**：V2.0 Final Approved Specification  
> **定位**：跨平台（Windows / macOS / Linux + SSH 远程设备）、纯 Python 微内核、SDK-First 外部二次开发底座、后端状态驱动瘦前端 + AI Debug Bridge 的可持续维护 Agent Harness。  
> **已全部锁定核心决策**：
> 1. **100% 彻底清零（Total Clean Slate）**：不再保留仓库任何 V1 历史内容（包括旧 `nanotask/`、`tests/`、`web/`、`desktop/`、`nanotask/skills/`、`mcp_servers/` 及一切兼容层），确保 V2 项目绝对纯净清晰；
> 2. **底座与界面彻底解耦**：纯 Python 微内核 + 可插拔能力包（Packs），零 UI 耦合；
> 3. **界面路线**：保留高颜值现代 Web 界面，彻底重写为 **瘦 React 19 + Tailwind v4 + shadcn/ui + 单一 Zustand Store**，后端权威状态驱动 + **AI Debug Bridge**；**彻底删除 `desktop/`（Tauri/Rust）**；
> 4. **SSH 远程开发为一等公民**：双模式支持（**远程 Daemon over SSH 隧道** + **无代理 `SSHTarget`**）；
> 5. **上下文架构**：**Prompt Cache 优先 + 真实 Token 计量 + L1 入场落盘 / L2 仅清旧工具输出 / L3 结构化防失忆归档 + 多模态图像自动衰减 (`media_retention_turns`) + 可选模型主动归档 & 用户 Pin**；
> 6. **文件回滚**：采用 `packs/git_iso/`（Git `write-tree` / Worktree）+ 非 Git 目录可选写前备份 Hook，废弃旧自研 `changes/` Blob 事务；
> 7. **打包方式**：单包 `nanotask` + `pyproject.toml` extras 分层（核心最轻，利于二次开发嵌入与远端 Daemon 秒级部署）；
> 8. **SDK-First 外部二次开发引擎**：业务代码完全放在外部项目通过 `import nanotask` 组装；底座原生提供多模态 `ContentPart`、`@tool`、`HarnessProfile`（含 `on_bootstrap` 与 `deps` 注入）、`ExitVerifier`（`PASS/FAIL/NEED_HUMAN`）、`GuardrailPack`（防原地打转）、`RunHandle`（实时 `steer`/暂停/分叉）以及一行 `serve_ui(harness)` 复用全套前端与 Debug Bridge。

---

## 1. 现状审计与 V1 根因总结

### 1.1 V1 仓库量化现状

| 目录 | 文件数 | 行数 | 结构性病灶 |
| --- | ---: | ---: | --- |
| `nanotask/tools/` | 32 | 5,384 | `ToolGateway` 拼装 5 Mixin，`MCPGateway` 拼装 2 Mixin；工具、沙箱、策略、输出落盘、审批混杂 |
| `nanotask/storage/` | 17 | 3,845 | `SQLiteRepository` 继承 12 Mixin，背负 13 个历史 Migration |
| `nanotask/runtime/` | 27 | 3,204 | `AgentRuntime` 继承 5 Phase Mixin，控制流被硬拆成 27 个碎片文件 |
| `nanotask/application/` | 18 | 2,753 | 强耦合 `ApplicationContainer` 与多处生命周期重建胶水 |
| `nanotask/server/` | 15 | 2,427 | ~50 个分散 REST 端点，前后端状态投影与路由紧耦合 |
| `nanotask/context/` + `changes/` | 13 | 2,348 | 上下文强绑定存储；自研 980 行文件 Blob 事务无法捕获 Shell 修改 |
| 其余后端 (`providers/`, `subagents/`, `capabilities/`, `domain/`, `config/`, `cli/`, root) | 32 | 3,966 | 多处 Mixin 与旧路径 Facade |
| `web/` | 67 | 9,421 | 状态散落于组件 `useEffect` 与 SSE 拼接；20+ 零散手写 CSS；必须开浏览器/Playwright 才能排查问题 |
| `desktop/` + `scripts/*css*` | 8+ | ~300+ | 额外引入 Rust + Tauri 2 构建链与 CSS 清理脚本 |
| **V1 总计** | **225+** | **33,400+** | **Python + TS + CSS + Rust 四栈混杂，26+ 个 Mixin 拼出 5 个上帝类** |

### 1.2 V2 目标体量对比

| 模块 | V1 体量 | V2 目标体量 | 缩减与收益 |
| --- | --- | --- | --- |
| Python 核心底座 (`core/platform/providers/storage/packs/app/cli`) | 139 文件 / 21,500 行 | **~36 文件 / ~5,800 行** | **-73%**，零 Mixin，30 分钟可审计内核 |
| 协议服务层 (`server/`) | 15 文件 / 2,427 行 | **5 文件 / ~550 行** | **-77%**，单 WS 通道 + 权威 Projection + Debug Bridge |
| 现代瘦前端 (`ui/`) | 67 文件 / 9,421 行 (含 20+ CSS) | **~25 文件 / ~2,500 行 (零手写分散 CSS)** | **-73%**，Tailwind v4 + shadcn/ui + 离线 Vitest 回放 |
| 桌面套壳 (`desktop/`) | Tauri 2 + Rust 链 | **0（彻底删除）** | 去掉 Rust 构建与签名负担；改用独立浏览器 App 窗口 |
| **全仓库合计** | **225+ 文件 / 33,400+ 行** | **~66 文件 / ~8,850 行** | **整体瘦身 ~74%，阅读与审计路径缩短 3~4 倍** |

---

## 2. 不可妥协的 7 条架构铁律（CI 自动门禁强制执行）

以下铁律由 `tests/architecture/test_invariants.py` 在每次提交和 CI 中自动检查，**违反即构建失败**，防止项目长期演进后再次腐化：

1. **铁律 1 — Zero Mixins（零 Mixin 继承）**：严禁定义含 `Mixin` 的类，严禁任何类继承超过 1 个具体基类（`Protocol` / `Enum` 除外）。所有协作通过显式依赖注入（Composition）与 Hook 管线实现。
2. **铁律 2 — Microkernel Budget（微内核克制）**：`nanotask/core/` 严格限制在 **≤ 12 文件、≤ 1,800 非空非注释行、零第三方重依赖（纯 Python 标准库）**。
3. **铁律 3 — Single Platform Boundary（跨平台唯一边界）**：全仓库**仅允许 `nanotask/platform/`** 出现 `os.name`、`sys.platform`、`msvcrt`、`fcntl`、`winreg`、`ctypes.windll` 等 OS 分支。
4. **铁律 4 — Strict DAG & Zero Cross-Pack Imports（严格单向分层）**：
   - 依赖方向：`ui -> (protocol) -> server / cli -> app -> packs -> providers / storage -> platform -> core`。
   - **Pack 之间禁止互相 import**；跨 Pack 协作仅能通过 `core` 事件、State Bag 或 Protocol 接口完成。
5. **铁律 5 — `UI = render(ServerState)`（瘦前端铁律）**：所有会话状态、Run 状态机、审批队列、子 Agent 树、Diff 投影均在 Python `server/projection.py` 计算；前端仅维护单一 Zustand Store，禁止在 React 组件里拼接业务逻辑或直接维护平行状态机。
6. **铁律 6 — Fail-Closed & Zero Silent Fallback（失败关闭，零静默降级）**：无静默模型/传输/MCP/凭证后端回退；未授权调用默认拒绝；凭证严禁出现在日志、Prompt、错误消息、事件流及 Debug Bridge 遥测中。
7. **铁律 7 — Strict Typing & Cohesion（全量严格类型 + 高内聚）**：Python 侧全量通过 `mypy --strict`，单函数圈复杂度 ≤ 15；前端 `tsc --noEmit` 严格模式零报错；协议类型由 Pydantic 自动生成，CI 校验零漂移。

---

## 3. 目标系统总架构与目录树

```text
+===========================================================================+
| Layer 5: Thin Modern UI (ui/ — React 19 + TS + Tailwind v4 + shadcn/ui)   |
|   单一 Zustand Store | 自动生成 protocol.ts | ?fixture= 回放 | Debug Bridge |
+=====================================^=====================================+
                                      | 单条 WebSocket (Snapshot / Seq Patch / Command)
                                      | + Debug Bridge 遥测回传 (仅 127.0.0.1)
+=====================================v=====================================+
| Layer 4: Thin Control Plane & CLI (server/ + cli/)                        |
|   server/: Authoritative Projection | WS Hub | Multi-Host SSH Proxy |     |
|            AI Debug Bridge API                                            |
|   cli/:    run / ui / daemon / inspect / replay / doctor / debug / codegen|
+=====================================^=====================================+
                                      |
+=====================================v=====================================+
| Layer 3: Composition & Secondary Dev SDK (app/)                           |
|   HarnessBuilder | HarnessProfile | RunHandle | RunSupervisor | Hosts   |
+=====================================^=====================================+
                                      |
+=====================================v=====================================+
| Layer 2: Composable Capability Packs (packs/ — 彼此零耦合，自由插拔)       |
|   fs | shell | context | policy | skills | mcp | subagents | git_iso |    |
|   guardrails (反原地打转 / ExitVerifier / NEED_HUMAN)                     |
+=====================================^=====================================+
                                      |
+=====================================v=====================================+
| Layer 1: Cross-Platform & Infra (platform/ + providers/ + storage/)       |
|   platform/:  ExecutionTarget (Local + Agentless SSH) | SSH Daemon Tunnel |
|               ProcessTree (Win JobObject/POSIX killpg) | Sandbox | Secrets|
|   providers/: OpenAI (Responses/Chat + StallWatchdog) | Anthropic | Mock  |
|   storage/:   MemoryStore | JSONLStore | SQLiteStore (极简 6 表)          |
+=====================================^=====================================+
                                      |
+=====================================v=====================================+
| Layer 0: Microkernel (core/ — 纯标准库，<= 12 文件，<= 1,800 行)           |
|   RunEngine | HookPipeline | EventBus | ToolRegistry | Budget | Replay    |
+===========================================================================+
```

### 3.1 精确目标目录树

```text
nanotask/
├── __init__.py                     # 稳定公共 SDK 导出：Harness, HarnessBuilder, HarnessProfile, RunHandle,
│                                   #   Pack, Tool, tool, Hook, ExitVerifier, VerifyResult, TextPart, ImagePart, Artifact
├── core/                           # [L0] 纯标准库微内核（零第三方依赖）
│   ├── types.py                    # ContentPart (Text/Image/ArtifactRef), Message, ToolCall, ToolResult, RunState, Checkpoint
│   ├── events.py                   # 强类型 RunEvent 联合体 + EventBus (异步扇出 + 严格单调 seq)
│   ├── hooks.py                    # Hook 协议, HookPipeline, HookDecision (ALLOW/MODIFY/DENY/PAUSE/RETRY/STOP)
│   ├── tools.py                    # Tool 协议, @tool 装饰器, ToolSpec, ToolContext (含 deps), ToolRegistry
│   ├── protocols.py                # Provider, Store, ContextAssembler, ExecutionTarget, ExitVerifier, ApprovalBroker
│   ├── cancellation.py             # CancellationToken, RunCancelled (父子级联取消)
│   ├── budget.py                   # TurnBudget, TimeBudget, TokenBudget, CostMeter
│   ├── pack.py                     # Pack 协议与依赖声明
│   ├── engine.py                   # RunEngine：单一清晰的异步 Turn Loop (~180 行，支持 steer 队列与 ExitVerifier)
│   └── replay.py                   # ReplayProvider + 离线确定性回放校验器
│
├── platform/                       # [L1] 全仓库唯一允许 OS/SSH 底层分支的边界层
│   ├── paths.py                    # Win/macOS/Linux 标准目录 + NANOTASK_HOME 覆盖
│   ├── encoding.py                 # UTF-8 优先 + Windows ANSI/OEM 增量流解码器
│   ├── lock.py                     # 跨进程文件锁 (Win msvcrt / POSIX fcntl + PID 诊断)
│   ├── sandbox.py                  # PathSandbox (逐级 symlink 校验, Win 保留名/大小写/.git 保护)
│   ├── secrets.py                  # SecretStore 协议 + Keyring / Env / EncryptedFile 三种显式后端
│   ├── process.py                  # 本地进程树引擎 (Win32 JobObject 强杀 / POSIX setsid+killpg / 日志流)
│   ├── target.py                   # ExecutionTarget 实现：LocalTarget & Agentless SSHTarget (ControlMaster)
│   └── ssh.py                      # ~/.ssh/config 解析、ControlMaster 复用池、远端 Daemon 隧道拉起与保活
│
├── providers/                      # [L1] 模型接入层（零 Mixin）
│   ├── base.py                     # ProviderCapabilities, DeltaCallback, ProviderError 分类
│   ├── transport.py                # 共享 HTTP/SSE 传输 + 退避重试 + Stall Watchdog + 密钥脱敏
│   ├── openai.py                   # OpenAI-compatible (Responses API + Chat Completions)
│   ├── anthropic.py                # Anthropic Messages API 原生适配
│   └── model_limits.py             # 模型上下文窗口与输出上限注册表
│
├── storage/                        # [L1] 极简持久化层（零 Mixin）
│   ├── memory.py                   # InMemoryStore（单测 / 无状态脚本）
│   ├── jsonl.py                    # JSONLStore（单次运行审计、Fixture 录制与回放）
│   └── sqlite.py                   # SQLiteStore（极简 6 表：workspaces/threads/runs/events/checkpoints/pack_state）
│
├── packs/                          # [L2] 可自由组合的能力包（彼此严禁互相 import）
│   ├── fs/                         # 读写、glob、grep、outline、上下文感知 apply_patch（基于 ExecutionTarget）
│   │   ├── pack.py
│   │   └── patch.py
│   ├── shell/                      # exec、exec_argv、后台进程日志流与分页（基于 ExecutionTarget）
│   │   ├── pack.py
│   │   └── manager.py
│   ├── context/                    # [已定型] 新一代上下文引擎（零旧方案残留，见第 5 节）
│   │   ├── pack.py                 # 挂载 before_model (三层渐进治理) + after_tool (L1 入场落盘)
│   │   ├── layout.py               # Prompt Cache 优先三区布局 + 真实 Token/Cache 计量器
│   │   ├── compaction.py           # L2 块级工具输出清空 + L3 结构化防失忆归档 + 可选主动归档/Pin
│   │   └── offload.py              # L1 大工具结果入场即落盘 (.nanotask/artifacts/<call_id>)
│   ├── policy/                     # Allow/Deny/Ask 策略规则、HITL 审批挂起、出入边界密钥/PII 脱敏
│   │   ├── pack.py
│   │   ├── rules.py
│   │   └── privacy.py
│   ├── skills/                     # 通用懒加载 Skill 机制（仅提供规范与引擎，不捆绑历史遗留技能文件）
│   │   ├── pack.py
│   │   └── library.py
│   ├── mcp/                        # 懒发现/校验/调用、单类连接池、per-server 健康隔离（零 Mixin）
│   │   ├── pack.py
│   │   ├── client.py
│   │   └── gateway.py
│   ├── subagents/                  # 复用 HarnessBuilder 派发子引擎、角色能力表、写作用域互斥
│   │   ├── pack.py
│   │   └── roles.py
│   ├── git_iso/                    # Git 状态/Diff/write-tree/Worktree 回滚 + 非 Git 目录可选写前备份 Hook
│   │   └── pack.py
│   └── guardrails/                 # 长任务自救护栏 Pack：反原地打转 (Thrash/Stall)、ExitVerifier 挂载、NEED_HUMAN 人工接管
│       └── pack.py
│
├── app/                            # [L3] 二次开发装配与多主机运行监督层
│   ├── config.py                   # Strict Pydantic 配置（TOML/ENV/代码统一，extra="forbid"）
│   ├── profile.py                  # HarnessProfile（系统提示词、on_bootstrap、tools、verifiers、context_extra_slots）
│   ├── builder.py                  # HarnessBuilder Fluent API（含 with_profile / with_deps / with_pack）
│   ├── handle.py                   # RunHandle（运行中人机协同：steer / pause / resume / cancel / fork / events()）
│   ├── presets.py                  # 内置基础预设：minimal(), coding()
│   ├── supervisor.py               # RunSupervisor（多设备/多会话并发隔离、WorkspaceGuard 读写锁、Crash Recovery）
│   └── hosts.py                    # HostRegistry（管理 local + ssh:// 多主机连接与模式切换）
│
├── server/                         # [L4] 薄控制面协议服务（~550 行，基于 aiohttp 原生 HTTP+WS）
│   ├── protocol.py                 # Pydantic 契约：ClientCommand, ServerMessage, UIStateSnapshot, DebugPayload
│   ├── projection.py               # 权威 UIProjection：EventStream -> 确定性 UIStateSnapshot / Patch
│   ├── hub.py                      # 单条 WebSocket Hub（断线按 last_seq 补发、心跳、多主机代理转发）
│   ├── debug_bridge.py             # AI Debug Bridge 端点（ui-state/diff、ui-action、遥测存储与脱敏）
│   └── app.py                      # aiohttp 工厂 + `serve_ui(harness)` 一行嵌入入口（强绑定 127.0.0.1 + 随机 Token）
│
└── cli/                            # [L4] CLI 与 AI 诊断运维入口
    └── main.py                     # run / ui / daemon / inspect / replay / doctor / debug / codegen / db

ui/                                 # [L5] 现代瘦前端（React 19 + TS + Tailwind v4 + shadcn/ui + Zustand）
├── package.json                    # 仅保留核心依赖，零手写 CSS 清理脚本
├── index.html
├── src/
│   ├── generated/protocol.ts       # 由 `nanotask codegen` 自动生成，严禁手工编辑
│   ├── store/useAppStore.ts        # 全应用唯一 Zustand Store（直收 Snapshot/Patch，零业务状态机）
│   ├── transport/wsClient.ts       # 单条 WS 客户端（自动重连 + last_seq 补齐 + Debug Bridge 遥测回传）
│   ├── debug/bridge.ts             # 捕获错误/console、暴露 semantic ui-action 调度、支持 ?fixture= 模式
│   ├── styles/theme.css            # 唯一 CSS 文件（Tailwind v4 + 主题色变量）
│   ├── components/ui/              # 标准 shadcn/ui 原语组件
│   ├── panels/                     # 清晰划分的视图面板（HostSwitcher, ThreadList, Timeline, DiffView,
│   │                               #   ToolCard, SubagentTree, ApprovalModal, ContextMeter, TerminalPane, Settings）
│   └── test/                       # 基于真实 events.jsonl Fixture 的毫秒级 Vitest (JSDOM) 测试套件
└── scripts/screenshot.mjs          # 仅用于 `nanotask debug screenshot --fixture` 单帧静态截图验收
```

---

## 4. 核心引擎与二次开发接口契约（Layer 0 & Layer 3）

### 4.1 微内核 `RunEngine`（单一可读异步循环）

控制流彻底收敛在一个 ~180 行的 `RunEngine.run()` 中，审计人员一眼可见完整执行路径：

```python
class RunEngine:
    def __init__(
        self,
        *,
        provider: Provider,
        tools: ToolRegistry,
        hooks: HookPipeline,
        store: Store,
        event_bus: EventBus,
        context_assembler: ContextAssembler,
    ) -> None: ...

    async def run(self, state: RunState, *, cancel: CancellationToken) -> RunResult:
        await self.hooks.emit_before_run(state)
        try:
            while not state.is_terminal:
                cancel.raise_if_cancelled()
                state.budget.check_turn_and_time()

                # 1. 上下文装配 + before_model Hook（注入提示词、压缩/自主裁剪、Token 计量）
                prompt_ctx = await self.context_assembler.build(state, self.tools.specs(state))
                decision = await self.hooks.run_before_model(state, prompt_ctx)
                if decision.action == HookAction.STOP:
                    state.finish(decision.outcome, decision.reason)
                    break

                # 2. 流式调用模型（广播 delta，受 cancel 与 stall watchdog 保护）
                response = await self.provider.complete(
                    prompt_ctx.messages,
                    prompt_ctx.tool_specs,
                    on_delta=lambda d: self._emit_delta(state, d),
                    cancel=cancel,
                )
                state.budget.record_usage(response.usage)

                # 3. after_model Hook（输出审查、脱敏、可选 StopGuard）
                model_decision = await self.hooks.run_after_model(state, response)
                if model_decision.action == HookAction.RETRY_TURN:
                    state.append_system_feedback(model_decision.feedback)
                    continue
                if not response.tool_calls:
                    state.finish(RunOutcome.SUCCESS, response.text)
                    break

                # 4. 工具执行（只读工具支持受控并发，写工具串行；逐个过 before_tool / after_tool）
                paused = await self._execute_tool_calls(state, response.tool_calls, cancel)
                if paused:
                    await self._save_checkpoint(state, status=RunStatus.WAITING_APPROVAL)
                    return state.to_result()

                # 5. 每 Turn 原子落盘 Checkpoint（Crash Recovery 唯一边界）
                await self._save_checkpoint(state)
        except RunCancelled:
            state.finish(RunOutcome.CANCELLED, "cancelled")
        finally:
            await self.hooks.emit_after_run(state)
            await self._persist_terminal_state(state)
        return state.to_result()
```

### 4.2 五点 `HookPipeline`（确定性优先级 + Fail-Closed 短路）

- 5 个核心扩展点：`before_model`、`after_model`、`before_tool`、`after_tool`、`on_event`（辅以 `before_run` / `after_run`）。
- 显式优先级分层：**安全与沙箱（10）< 策略与审批（20）< 隐私脱敏（30）< 业务与工作流（50）< 观测与计量（90）**。
- 决策枚举：`ALLOW | MODIFY | DENY | PAUSE_FOR_APPROVAL | RETRY_TURN | STOP`。
- 遇 `DENY` / `STOP` / `PAUSE_FOR_APPROVAL` 立即短路，并自动发出 `hook.decision` 事件留痕。

### 4.3 SDK-First 外部二次开发引擎（已定型）

`nanotask` 自身保持绝对纯净通用，**严禁将任何特定领域业务（如 Android/iOS 驱动或逆向脚本）写进本仓库**；外部项目只需 `pip install nanotask`（按需加 extras），围绕以下 **6 个稳定原语**自由组合更强的自动化与长任务能力：

1. **多模态内容一等公民（`ContentPart`）**：
   - `ToolResult` 原生支持 `TextPart`、`ImagePart(path/bytes, summary)`、`ArtifactRefPart`，由 `providers/` 自动适配多模态模型编码；前端通用 Artifact 面板自动渲染截图、Diff、表格与代码。
2. **领域装配对象（`HarnessProfile` + `@tool` + `deps` 注入）**：
   - 外部项目通过 `@tool` 快速注册带 Pydantic 校验的异步工具，通过 `with_deps({"device": driver})` 显式注入外部驱动或客户端对象（零全局状态）；
   - `HarnessProfile` 封装领域分层系统提示词、开局环境探针 `on_bootstrap`（起跑前自动注入设备状态/初始截图等事实）、专属工具集、上下文归档额外槽位（`context_extra_slots`）以及验收器列表。
3. **任务结束确定性验证器（`ExitVerifier`）**：
   - 模型宣称完成准备退出时，由引擎自动运行 `verifiers`，返回三种明确结果：
     - `VerifyResult.pass_(evidence)`：放行结束；
     - `VerifyResult.fail(feedback, parts=[...])`：拦截结束，将精准差异/最新截图回喂模型由其自主修正；
     - `VerifyResult.need_human(reason)`：挂起 Run 并通知 UI/CLI 请求人工接管（如处理手机验证码、二次认证）。
4. **长任务自救护栏（`packs/guardrails/`）**：
   - 内置反原地打转检测（Thrash / Stall Detector）：连续 N 轮重复相似操作或无进展报错时自动注入纠偏提醒，超过阈值转 `NEED_HUMAN` 暂停等待人工处理；配合每 Turn Checkpoint 支持任意点崩溃续跑。
5. **运行中人机协同句柄（`RunHandle`）**：
   - 支持无头脚本或 UI 对运行中的长任务随时执行 `steer(text)`（实时注入纠偏指令）、`pause()`、`resume()`、`cancel()`、`fork(at_turn=N)`，以及 `async for event in handle.events()` 消费结构化事件流；支持同一 `RunSupervisor` 并发驱动多台设备或主机且完全隔离。
6. **一行挂载全套现代 UI 与 AI Debug Bridge（`serve_ui(harness)`）**：
   - 外部项目**零前端代码**即可直接复现 NanoTask 全套瘦 React 界面（实时截图 Artifact 视图、审批与人工接管弹窗、ContextMeter、实时 `steer` 输入框以及 `nanotask debug ui-state` 诊断桥）。

### 4.4 外部二次开发代码样板（以移动端自动化长任务为例）

```python
# 位于外部独立业务仓库（如 mobile_auto/agent.py），零侵入 nanotask 源码
from pydantic import BaseModel
from nanotask import (
    HarnessBuilder, HarnessProfile, ToolResult, TextPart, ImagePart,
    ExitVerifier, VerifyResult, tool,
)
from nanotask.packs import ContextPack, PolicyPack, GuardrailPack
from nanotask.providers import OpenAIProvider
from nanotask.server import serve_ui

class TapArgs(BaseModel):
    x: int
    y: int

@tool(description="点击屏幕坐标并返回最新截图")
async def tap(args: TapArgs, ctx) -> ToolResult:
    device = ctx.deps["device"]
    await device.tap(args.x, args.y)
    png_path = await device.screenshot()
    return ToolResult(parts=[
        TextPart(f"Tapped ({args.x}, {args.y}), activity={device.current_activity()}"),
        ImagePart(path=png_path, summary=f"after tap ({args.x},{args.y})"),
    ])

class TargetPageVerifier(ExitVerifier):
    async def verify(self, state, ctx) -> VerifyResult:
        device = ctx.deps["device"]
        if await device.has_text("任务已完成"):
            return VerifyResult.pass_("目标完成页已确认")
        return VerifyResult.fail(
            feedback="尚未到达目标完成页，请观察最新截图继续操作",
            parts=[ImagePart(path=await device.screenshot())],
        )

profile = HarnessProfile(
    name="mobile_automation",
    system_prompt="你是移动端自动化执行专家。每次操作后结合最新截图确认状态；遇到验证码或异常阻塞请求人工接管。",
    on_bootstrap=capture_initial_device_state,
    tools=[tap, swipe, input_text, launch_app],
    verifiers=[TargetPageVerifier()],
    context_extra_slots=["当前页面路径与账号状态", "已点击但无效的控件/坐标"],
)

harness = (
    HarnessBuilder()
    .with_provider(OpenAIProvider(model="gpt-5.6-sol"))
    .with_profile(profile)
    .with_deps({"device": my_adb_or_ios_driver})
    .with_pack(ContextPack(media_retention_turns=3))     # 仅保留近 3 轮原图，历史截图自动降级防爆窗
    .with_pack(GuardrailPack(max_repeat_actions=4))      # 防死循环，卡住自动提醒或转人工
    .with_pack(PolicyPack(ask_tools={"payment_confirm", "uninstall_app"}))
    .build()
)

# 方式 A：纯代码脚本/批量运行 + 实时纠偏
handle = harness.start("完成注册并填写测试资料")
await handle.steer("如果弹出系统权限弹窗一律点击允许")
result = await handle.wait()

# 方式 B：一行启动全套现代 UI（实时看截图、人工接管验证码、AI Debug Bridge）
serve_ui(harness, port=8765)
```

---

## 5. V2 新一代上下文工程方案（已锁定，彻底重写）

彻底废弃 V1 的字符估算（`chars_per_token=4`）、篡改历史调用参数（`_elided` 补丁）、盲目自动 RAG 注入以及黑盒滑窗数学。V2 上下文引擎（`nanotask/packs/context/`，目标 ≤ 450 行）遵循 **Prompt Cache 优先 + 真实 Token 计量 + 三层渐进治理 + 主动控盘** 四项原则：

### 5.1 Prompt Cache 友好的三区布局（最大化 KV Cache 命中率）

```text
[Block 0: Immutable Static Prefix]   ← 整个 Run 字节级锁定不变，最大化命中 Provider Prompt Cache
  - System Prompt + 固定 Tool Schemas + 预加载 Skills

[Block 1: Append-Only Transcript]    ← 严格追加，绝不篡改任何历史 assistant.tool_calls 参数
  - User / Assistant / ToolResult 完整交互流

[Block 2: Ephemeral Tail (仅挂末尾)] ← 易变运行状态只追加在消息最末尾，绝不插队破坏前缀缓存
  - 实时计量条：[Context: 52k/200k (26%) | Cache: 93% | Turn 8/50]
  - 可选 Pack 注入的瞬态提醒（审批结果、验证失败反馈等）
```

- **Pull, Don't Push**：彻底取消每轮自动 RAG 片段注入；历史与代码检索一律由模型按需主动调用工具获取。
- **真实 Token 计量**：以 Provider 上一轮返回的真实 `input_tokens` / `cached_tokens` 为基准，仅对本轮尚未发送的新增消息做精确 Token 估算（优先使用模型对应 tokenizer 或校准系数），彻底淘汰 `chars / 4`。

### 5.2 三层渐进式治理（由轻到重，永不破坏调用语义）

| 层级 | 触发条件 | 执行策略 | 设计收益 |
| --- | --- | --- | --- |
| **L1：入场即落盘与图像自动衰减 (Offloading & Media Decay)** | 工具文本返回超过阈值（默认 8KB~16KB）在 `after_tool` **即时落盘**；多模态图像保留窗口由 `media_retention_turns`（默认 3 轮）控制 | 超大文本落盘至 `.nanotask/artifacts/<call_id>.txt`，历史仅写 `头尾预览 + 大小 + 路径`（模型直接用普通 `read`/`grep` 查，砍掉专用 `stored_output`）；超过保留轮次的早期 `ImagePart` 自动剥离像素，降级为 `[Archived image: path | summary]`，原图永久保留磁盘供 UI 查看 | 历史从诞生起就精简不可变，移动端长任务 50+ 轮截图绝不爆窗，零破坏 Prompt Cache |
| **L2：块级旧工具输出清空 (Observation Clearing)** | 真实上下文占用触及软阈值（默认 **65%**） | 一次性将早期已消化轮次的**大 `tool_result` 返回体**替换为极简占位（如 `[Cleared: read foo.py (420 lines); artifact saved]`）；**绝不修改 `assistant` 文本与 `tool_calls` 参数**；单次释放 ~25% 空间 | 根除 V1 `_elided` 导致模型模仿参数报错的顽疾；按大块批量清理，保住后续多轮 Cache 命中 |
| **L3：结构化防失忆归档 (Structured Handoff)** | 触及硬阈值（默认 **82%**），或由**模型/用户主动触发** | 生成强约束 5 槽位结构化交接快照，替换早期历史形成新的干净前缀；完整原始历史永久保存在 `events` 表中，随时可 `recall_history` 回溯 | 防止压缩失忆、丢失关键路径/偏移/报错或重复踩坑 |

### 5.3 防失忆结构化归档模板（5 个强约束槽位，支持二次开发扩展）

归档不再是笼统自由摘要，默认强制结构化输出 5 个核心槽位（二次开发头套可追加领域专属槽位）：
1. **原始目标（Verbatim）**：逐字保留用户原始需求，禁止二次转述失真；
2. **已验证事实与锚点（Pinned Evidence）**：关键文件路径、符号/地址/版本、已证实约束（必须带证据来源，不许模糊概括）；
3. **已排除的死胡同（Dead Ends）**：记录已试错且证实无效的思路，防止压缩后模型失忆重走弯路；
4. **当前进度与下一步（Active State）**：已完成事项、正在进行的动作、剩余阻塞项；
5. **热窗口原文（Tail Verbatim）**：原样保留最近 3~4 轮完整消息与工具交互，保证推理连续性。

### 5.4 模型主动归档 + 用户显式控盘

- **模型主动归档（可选开关）**：向强模型暴露轻量元工具 `context_checkpoint`（将当前阶段冗长的探索日志主动折叠为一条结构化结论）与 `pin_fact`（把关键发现钉选到永不被压缩区）。
- **用户可视化控盘（UI + CLI）**：
  - 前端 `ContextMeter` 面板实时展示真实 Token 占比、KV Cache 命中率与各区大小；
  - 支持对任意关键消息一键 **Pin（永不压缩）**、一键手动触发结构化归档、或对指定历史消息做裁剪（Drop/Edit），所有人为干预均记录为可审计、可回放的事件。

---

## 6. 跨平台与双模式 SSH 远程工程方案（Layer 1）

### 5.1 跨平台基础设施边界（`nanotask/platform/`）

| 模块 | Windows | macOS / Linux | 统一安全与行为不变量 |
| --- | --- | --- | --- |
| `process.py` | Win32 `CreateJobObjectW` (`KILL_ON_JOB_CLOSE`) + `CREATE_NEW_PROCESS_GROUP`；先 `CTRL_BREAK_EVENT`，超时 `TerminateJobObject` 杀整棵进程树；显式拦截 `.bat/.cmd` 的非 shell 调用 | `start_new_session=True`；先 `os.killpg(pgid, SIGTERM)`，超时 `SIGKILL` | 绝不遗留孙子孤儿进程；stdout/stderr 均流式写日志文件按字节分页 |
| `encoding.py` | UTF-8 增量解码优先，回退系统 ANSI/OEM CodePage，统一 `\n` | UTF-8 增量解码，安全处理二进制与截断多字节 | 永不因编码异常崩溃 |
| `sandbox.py` | 盘符大小写感知、拦截保留设备名（`CON/NUL/PRN/AUX/COM*/LPT*`）与 UNC 越权、逐级解析父目录 symlink、禁写 `.git` | `realpath` + 逐级 symlink 防逃逸 + 禁写 `.git` | 对模型统一展示 POSIX 相对路径；默认 Fail-Closed |
| `lock.py` | `msvcrt.locking(LK_NBLCK)` | `fcntl.flock(LOCK_EX \| LOCK_NB)` | 锁文件记录 `{pid, host, started_at}` 冲突即给可读诊断 |
| `secrets.py` | 显式选择 `keyring` / `env` / `encrypted_file` | 显式选择 `keyring` / `env` / `encrypted_file` (`0600`) | **无静默明文回退**；SSH 无头 Linux 推荐显式配置 `env` 或 `encrypted_file` |
| `paths.py` | `%LOCALAPPDATA%\nanotask` | macOS `~/Library/Application Support/nanotask`；Linux `$XDG_DATA_HOME/nanotask` | 支持 `NANOTASK_HOME` 统一覆盖 |

### 5.2 SSH 远程设备双模式设计（一等公民）

直接复用用户本机 `~/.ssh/config`（含 `IdentityFile`、`ProxyJump` 跳板机、端口与用户名），无需重复配置凭证：

#### 模式 A：Remote Daemon over SSH 隧道（主力模式，类 VS Code / Cursor Remote）
- **工作原理**：
  1. 本机运行单一 `nanotask` Web UI + Hub；用户在界面左上角选择目标主机（`local` 或 `ssh://<host_alias>`）。
  2. `platform/ssh.py` 通过本机 OpenSSH 在远端以 `ssh -N -L`（或 stdio 隧道）拉起轻量 `nanotask daemon --stdio`（远端只需最小纯 Python 安装，**零 Node / 零前端依赖**）。
  3. 本机 `server/hub.py` 将前端针对该主机的 WS Command 与事件流透明路由到远端 Daemon。
- **核心优势**：
  - 远端文件读写、ripgrep、`apply_patch`、编译测试、后台进程、Git、远端 MCP 全部在远端原生执行，零网络往返延迟；
  - 断网/合盖后远端任务不中断，重连后按 `last_seq` 瞬间补齐全部事件与日志；
  - 远端 Daemon 仅监听远端 loopback / stdio，**绝不向公网或局域网暴露未鉴权端口**。

#### 模式 B：Agentless `SSHTarget`（无代理直连模式，针对无法安装 Python 的受限设备）
- **工作原理**：
  - `platform/target.py` 定义统一 `ExecutionTarget` 协议（`read_bytes`, `write_bytes`, `stat`, `list_dir`, `glob`, `spawn_process`）。
  - `LocalTarget` 调用本机文件与 `platform/process.py`；
  - `SSHTarget` 基于 OpenSSH `ControlMaster=auto` + `ControlPersist=10m` 复用单一长连接（避免每次操作重新握手），通过 SFTP / 远端 shell 通道透明执行文件操作与命令。
- **核心优势**：即使远端是极简 Linux 容器、嵌入式开发板、或不能安装 Python 3.11+ 的测试机，也能零部署直接挂载 `FsPack` / `ShellPack` 修改代码、跑脚本，并享受完全一致的策略审批、沙箱校验与日志审计。

---

## 7. 现代瘦前端 + 后端权威状态 + AI Debug Bridge（Layer 4 & 5）

这是彻底根治 V1“前端难调试、AI 无法高效介入”的核心架构设计：

### 7.1 通信协议（告别 50 个零散 REST 接口）

- **唯一实时通道**：`WS /ws?token=<session_token>`（仅监听 `127.0.0.1`）。
- **下行消息（Server -> UI）**：
  - `state.snapshot`：完整权威 `UIStateSnapshot`（首次连接或重连版本号落后太多时下发）；
  - `state.patch`：带严格递增 `seq` 的结构化增量补丁（文本 delta、工具状态更新、审批队列变化、子 Agent 状态）；
  - `debug.request`：由 AI Debug Bridge 触发的语义动作指令（仅在开启 Debug Bridge 时生效）。
- **上行消息（UI -> Server）**：
  - `cmd.*`：强类型语义命令（`cmd.run.start`, `cmd.run.cancel`, `cmd.run.resume`, `cmd.approval.decide`, `cmd.host.switch`, `cmd.thread.create` 等）；
  - `debug.telemetry`：轻量前端健康回传（`window.onerror`, `unhandledrejection`, 最近 50 条 `console.error`, 当前活跃视图与 Store 摘要）。
- **极简辅助 HTTP 端点（≤ 4 个）**：`/api/health`、`/api/fixtures/{run_id}`（供离线回放加载）、`/api/debug/*`（供 CLI Debug Bridge 调用）、以及静态托管 `ui/dist/`。

### 7.2 AI Debug Bridge 四大机制（零浏览器排错闭环）

| 机制 | 具体实现 | 解决的痛点 |
| --- | --- | --- |
| **1. Schema 自动代码生成** | `nanotask codegen` 从 `server/protocol.py` (Pydantic) 自动导出 JSON Schema 并生成 `ui/src/generated/protocol.ts`；CI 检查文件未过期 | 编译期直接拦截前后端字段不匹配，不再等到打开浏览器才白屏 |
| **2. `events.jsonl` 离线 Fixture + Vitest 回放** | 任意一次真实 Run 的 `events.jsonl` 可直接喂给 `ui/src/test/` 的 **Vitest (JSDOM)**，毫秒级还原 Zustand Store 与 DOM；同时支持浏览器 `?fixture=<file>` 秒级重放 | **95% 的 UI 逻辑、状态错乱、审批弹窗 Bug 无需启动后端和浏览器即可由 AI 定位并写回归测试验证** |
| **3. CLI 运行时自省与语义驱动** | 3 条专供 AI 与开发者调用的命令：<br>- `nanotask debug ui-state [--diff]`：打印浏览器当前 Store JSON、前端错误堆栈，并自动与后端权威 Projection 做 Diff；<br>- `nanotask debug ui-action <json>`：向 Store 派发语义动作并返回新状态；<br>- `nanotask debug screenshot --fixture <f> -o out.png`：纯视觉排版问题时单帧无头截图 | 彻底替代脆弱的 Playwright CSS 选择器盲点循环；3 秒定位是后端推错还是前端画错 |
| **4. Tailwind v4 + shadcn/ui（零分散 CSS）** | 仅保留单一 `ui/src/styles/theme.css`，所有布局与组件基于标准 Radix/shadcn 原语 + Tailwind Utility Classes | 消灭 V1 20+ 个手写 CSS 文件与清理脚本，颜值看齐 Cursor/Linear，AI 修改局部样式零副作用 |

**Debug Bridge 安全边界**：
- 仅绑定 `127.0.0.1` + 会话随机 Bearer Token；
- 所有进入 `debug.telemetry` 和 `ui-state` 的数据必经统一 Secret Redactor，严禁泄露任何 API Key / Token / 密码；
- 生产非调试模式默认可关闭 `ui-action` 写入能力（只保留只读诊断）。

---

## 8. 极简持久化设计（告别 12 Mixin / 13 Migration）

统一 `Store` 协议支持三种后端：`InMemoryStore`（单测）、`JSONLStore`（轻量审计与 Fixture 录制）、`SQLiteStore`（启用新库 `nanotask_v2.sqlite3`，不背负 V1 13 个历史 Migration）。

SQLite 仅保留 **6 张表**（~450 行代码）：

| 表名 | 核心列与职责 |
| --- | --- |
| `workspaces` | `id, host_id, name, root_path, created_at, meta_json`（原生记录所属主机 `local` / `ssh://...`） |
| `threads` | `id, workspace_id, parent_thread_id, fork_event_seq, title, config_json, updated_at` |
| `runs` | `id, thread_id, parent_run_id, status, outcome, spec_json, resume_gen, created_at, ended_at` |
| `events` | `(run_id, seq) PK, kind, payload_json, created_at`（不可变单一事实来源） |
| `checkpoints` | `(run_id, turn) PK, event_seq, state_json, context_manifest_json, created_at`（原子恢复点） |
| `pack_state` | `(scope_type, scope_id, pack_name, key) PK, version, sha256, value_json, updated_at`（所有 Pack 命名空间状态 + 乐观锁） |

**核心收益**：Plan 版本、审批单、CapabilitySession、WorkingSet 及**任意外部二次开发 Pack** 的持久化都复用 `pack_state`，**扩展新功能零 SQL 迁移**。

---

## 9. 依赖分层与 100% 彻底清零处置清单

### 9.1 `pyproject.toml` 单包 Extras 分层（已锁定）

| 安装命令 | 包含依赖 | 适用场景 |
| --- | --- | --- |
| `pip install nanotask` | `pydantic`, `httpx`, `typer` | 极简核心 + 跨平台 + OpenAI + SSH 远端 Daemon + 二次开发最小嵌入 |
| `pip install "nanotask[mcp]"` | + `mcp` | 启用懒加载 MCP 能力包 |
| `pip install "nanotask[server]"` | + `aiohttp` | 启用本地 Web UI 托管、WS Hub 与 AI Debug Bridge |
| `pip install "nanotask[keyring]"` | + `keyring` | 启用桌面 OS 凭据管理器后端 |
| `pip install "nanotask[all]"` | 以上全部 | 本地完整交互工作站 |

### 9.2 100% 彻底清零原则（Total Clean Slate）

本次重构**不再保留仓库内任何 V1 历史内容与遗留资产**（全部归档至只读 Git Tag `v1-archive` 后从工作分支彻底清空）：
- 删除全部 V1 `nanotask/`、`tests/`、`web/`、`desktop/`、`scripts/`、`nanotask/skills/`、`mcp_servers/` 与旧文档，不留任何旧路径 Facade、旧 Schema 迁移脚本、旧 CSS 补丁或历史业务包袱。
- V2 从干净骨架重新建立，只吸收架构层面的正确设计思想（如 Fail-Closed 安全边界、SSE Stall Watchdog、懒发现 MCP/Skill 协议机制、Crash Checkpoint 思想），不搬运历史技术债。

---

## 10. 分阶段执行路线图与硬验收门禁（Phase 0 ~ Phase 6）

每个阶段必须**全部测试 + 架构门禁全绿**后才能进入下一阶段，杜绝边写边腐化。

### Phase 0：归档基线、立架构门禁与工程脚手架（0.5 天）
- **交付**：
  1. 在当前状态打 Git Tag `v1-archive`，切出 `v2-refactor` 分支；
  2. 彻底清空全部 V1 遗留目录（`nanotask/`、`tests/`、`web/`、`desktop/`、`scripts/`、`mcp_servers/` 等），按 9.1 节重写 `pyproject.toml`（配置 `mypy --strict`、`ruff`、extras）；
  3. 率先落地 `tests/architecture/test_invariants.py`（AST 依赖图、零 Mixin、跨平台边界隔离、内核行数门禁、无循环导入）。
- **验收命令**：`pytest tests/architecture`、`ruff check`、`mypy nanotask` 全部退出码 0。

### Phase 1：Layer 0 微内核 `core/` + Layer 1 跨平台与 SSH 底层 `platform/`（2.5 天）
- **交付**：
  1. 实现 `core/` 全部 10 个模块（`RunEngine`、5 点 `HookPipeline`、`EventBus`、预算、取消、`ReplayProvider`）；
  2. 实现 `platform/` 全部 8 个模块（含 Windows JobObject 进程树强杀 + POSIX `killpg`、逐级 symlink 沙箱、三种显式 SecretBackend、`LocalTarget`、`SSHTarget` ControlMaster 封装与 `ssh.py` 配置/隧道器）；
  3. 实现 `storage/memory.py` 与 `storage/jsonl.py`。
- **验收**：
  - `ReplayProvider` 跑通完整多轮循环、Hook 拦截/修改/审批暂停与恢复、父子级联取消、预算熔断；
  - 跨平台实测通过：父进程拉起孙进程后强杀零残留、symlink 与 Windows 保留名越权拦截、文件锁冲突诊断、`~/.ssh/config` 解析与 Mock SSH 通道测试。

### Phase 2：模型层 `providers/` + 极简 6 表 `storage/sqlite.py`（1.5 天）
- **交付**：
  1. 去 Mixin 重构 `providers/openai.py`（Responses + Chat 双面 + SSE Stall Watchdog + 退避重试 + 凭证严格脱敏）与 `providers/anthropic.py`；
  2. 实现 6 表 `storage/sqlite.py`（WAL、严格事件 seq、Checkpoint 原子恢复、`pack_state` 乐观锁与 SHA-256）。
- **验收**：SSE 假死看门狗测试、断线重试测试、模拟中途崩溃后 `resume()` 精确恢复且工具调用幂等去重测试全绿。

### Phase 3：9 个零耦合可组合能力包 `packs/`（3.5 天）
- **交付**：依次实现 `fs`、`shell`（均基于 `ExecutionTarget`，天然支持本地与 SSH）、`context`（Prompt Cache 三区布局 + 真实 Token 计量 + L1 落盘/图像衰减 + L2 仅清旧工具输出 + L3 结构化防失忆归档 + 主动归档/Pin）、`policy`（含隐私双向脱敏与 HITL 审批）、`skills`、`mcp`（零 Mixin 懒发现网关）、`subagents`、`git_iso`（Git 回滚 + 非 Git 写前备份 Hook）、`guardrails`（反原地打转检测 + `ExitVerifier` + `NEED_HUMAN` 人工接管）。
- **验收**：每个 Pack 具备独立单元测试；AST 门禁证实 Pack 间零交叉 import；`FsPack`/`ShellPack` 同时通过 `LocalTarget` 与 `SSHTarget` 契约测试；`ContextPack` 通过多模态 20 轮图像自动衰减与 Prompt Cache 前缀稳定性测试。

### Phase 4：SDK-First 装配层 `app/` + CLI + 远程 SSH Daemon（2 天）
- **交付**：
  1. 实现 `HarnessProfile`、`HarnessBuilder`（含 `with_deps`）、`RunHandle`（实时 `steer`/`pause`/`resume`/`cancel`/`fork`/`events()`）、`presets.py`、`config.py`、`RunSupervisor`（多设备/多会话隔离 + `WorkspaceGuard`）、`HostRegistry`（管理 `local` + `ssh://` 隧道与远端 `nanotask daemon` 自动拉起/断线重连）；
  2. 实现 `cli/main.py`：`run`、`daemon`、`inspect`、`replay`、`doctor`、`db`、`codegen`；
  3. 编写 2 个外部二次开发样板（`examples/minimal_agent.py`、`examples/mobile_automation_mock.py` 模拟截图+`ExitVerifier`+`steer`+人工接管）纳入 CI 验证。
- **验收**：CLI 端到端闭环全绿；外部模拟自动化脚本跑通多模态截图、验证打回、实时 `steer` 与人工接管全链路；SSH 远端 Daemon 隧道与断线按 `last_seq` 续传集成测试通过。

### Phase 5：薄控制面 `server/` + `serve_ui(harness)` + AI Debug Bridge（1.5 天）
- **交付**：
  1. 实现 `server/protocol.py`、`projection.py`、`hub.py`（单 WS + 多主机路由）、`debug_bridge.py`、`app.py`（含供外部项目一行调用的 `serve_ui(harness)`）；
  2. 实现 `nanotask codegen` 自动生成 `ui/src/generated/protocol.ts`；
  3. 实现 CLI 诊断命令：`nanotask debug ui-state [--diff]`、`nanotask debug ui-action`、`nanotask debug screenshot`。
- **验收**：WebSocket 快照/增量补丁/断线补发单测全绿；`serve_ui(harness)` 嵌入外部 Profile 联调测试通过；Debug Bridge 脱敏测试与 Projection Diff 测试通过。

### Phase 6：现代瘦前端 `ui/` + 离线 Fixture 测试 + 三平台 CI 收口（2.5~3 天）
- **交付**：
  1. 搭建 `ui/`（React 19 + TS + Tailwind v4 + shadcn/ui + 单一 Zustand Store + 单一 `theme.css`）；
  2. 实现核心面板：主机切换器（`local` / `ssh://` 状态与延迟）、会话与分支树、流式 Markdown/代码/Mermaid 时间线、可折叠工具卡片、通用 Artifact 面板（实时设备截图/Diff/表格/大输出）、子 Agent 树、审批与人工接管弹窗、实时 `steer` 纠偏栏、上下文 Token/Cache 计量与 Pin 面板、终端日志面板、设置面板；
  3. 接入 `?fixture=` 离线回放与 Debug Bridge 遥测回传，完成基于真实 `events.jsonl` 的 Vitest (JSDOM) 测试套件与单帧 `screenshot.mjs`；
  4. 更新 `docs/ARCHITECTURE.md`（与 V2 100% 对齐），配置 `windows-latest` / `ubuntu-latest` / `macos-latest` 三平台 GitHub Actions CI 与 wheel 打包验证（仅内含纯净后端与 `ui/dist`）。
- **验收**：三平台 CI 全绿（Python 单测 + 架构门禁 + `mypy --strict` + `codegen` 零漂移校验 + 前端 `tsc` + `vitest` + wheel 打包校验），准备合并至 `main`。

---

## 11. 定稿核对清单

- [x] **100% 彻底清零**：所有 V1 遗留资产归档到 `v1-archive` tag 后清空，从零构建纯净 V2。
- [x] **微内核与防腐化门禁**：`core/` ≤ 1,800 行纯标准库、零 Mixin、严格单向分层、仅 `platform/` 允许 OS/SSH 分支、全量 `mypy --strict`。
- [x] **新一代上下文引擎**：Prompt Cache 三区优先 + 真实 Token 计量 + L1 落盘与 `media_retention_turns` 图像衰减 + L2 仅清旧工具输出 + L3 结构化防失忆归档 + 主动归档 & 用户 Pin。
- [x] **跨平台与双模式 SSH**：Win/macOS/Linux 进程树/沙箱/锁/显式凭证 + 远端 SSH Daemon 隧道 + 无代理 `SSHTarget`。
- [x] **SDK-First 外部二次开发**：多模态 `ContentPart`、`@tool`、`HarnessProfile`、`ExitVerifier`、`GuardrailPack`、`RunHandle(steer/pause/resume/fork)` + 一行 `serve_ui(harness)`。
- [x] **现代瘦前端 + AI Debug Bridge**：React 19 + Tailwind v4 + shadcn/ui + 单一 Zustand Store + 自动生成协议类型 + `events.jsonl` Vitest 离线回放 + `nanotask debug ui-state/ui-action/screenshot`，彻底删除 Tauri `desktop/`。
