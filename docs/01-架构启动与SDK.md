# 01｜架构、启动与 SDK

返回 [00｜总览](00-项目总览与审计索引.md) · 下一篇 [02｜运行与恢复](02-运行事件与恢复.md)

## 1. 按职责读目录

| 层 | 负责 | 优先读 |
| --- | --- | --- |
| CLI / Server | 启动参数、会话和设备控制、HTTP/WS、UI 投影；不写模型循环 | [CLI](../nanotask/cli/main.py)、[HTTP 应用](../nanotask/server/app.py)、[Hub](../nanotask/server/hub.py) |
| App | 选择并组装 Provider、Store、Pack 和执行目标，管理 RunHandle | [Builder](../nanotask/app/builder.py)、[Preset](../nanotask/app/presets.py)、[Supervisor](../nanotask/app/supervisor.py) |
| Packs | 挂载工具、Hook、Verifier、上下文组装器等能力 | [注册接口](../nanotask/core/pack.py)、[工具装配](../nanotask/app/presets.py) |
| Providers / Storage | 对接模型服务；保存和读取事件、检查点、运行元数据 | [Provider 实现目录](../nanotask/providers/)、[存储实现目录](../nanotask/storage/) |
| Platform | OS、文件路径、SSH、进程、PTY、凭据与工作区快照实现 | [ExecutionTarget 实现](../nanotask/platform/target.py)、[沙箱](../nanotask/platform/sandbox.py) |
| Core | 通过协议定义协作边界；负责模型轮次、工具调用、Hook、状态与事件 | [核心协议](../nanotask/core/protocols.py)、[RunEngine](../nanotask/core/engine.py) |
| UI | 根据服务端投影显示会话、设置和 Agent 状态，同时维护本地交互状态 | [App](../ui/src/App.tsx)、[Zustand](../ui/src/store/useAppStore.ts) |

分层图表示允许的依赖方向，不表示每次调用必须穿过所有中间层。例如上层可使用 Core 的协议，两个 Pack 之间则经由 App 装配或约定的接口协作，而非互相导入。

## 2. 六条架构不变量

1. **零 Mixin**：`nanotask/` 不引入 `*Mixin` 或多个具体基类。
2. **微内核预算**：`core/` 仅使用标准库，Python 文件不超 12 个，代码不超 1,800 行。
3. **单一平台边界**：`msvcrt`、`fcntl`、`winreg`、`termios`、`pty` 及规定的 OS 判别和 Win32 API 访问集中在 `platform/`。
4. **单向分层、零跨 Pack 导入**：功能组合在上层，不能用 Pack 间导入偷渡依赖。
5. **声明式 `__init__.py`、不跨模块导入私有符号**：包入口只声明公共接口，不放业务逻辑。
6. **后端状态驱动 UI、协议同步和语义颜色**：`protocol.py` 变更必须重新生成 TS；组件使用 `bg-surface` 等语义 Token。

**Zero Legacy** 是额外的演进纪律：替换旧契约时一并迁移调用方、fixture、测试和文档，不维持废弃开关或双轨数据。核对 [工程规则](../AGENTS.md)、[架构测试](../tests/architecture/test_invariants.py) 与 [工作区规则](../.nanotask/rules/no-legacy.md)；静态断言不代替对接口语义的人工审阅。

## 3. 三种装配方式

- **`minimal_harness`**：Shell、Context 和 Policy 的小组合，不代表没有执行能力。适用于对比内核与完整 IDE 的差异，不应在真实仓库用任意提示词试跑。
- **`coding_harness`**：装配文件、Web、上下文、策略、反复调用护栏；再按只读、Git 环境、主机目录、MCP、Skills、子任务和自迭代配置增减工具。真实清单读 `coding_harness` 及各 Pack 的 `register`，不要用固定工具总数断言所有模式。
- **SDK 自定义**：`HarnessBuilder` 配上 Provider、工具、Store 与 Pack；`HarnessProfile` 提供复用的装配约定，依赖可通过 `with_deps` 传入。`Harness.start` 返回 `RunHandle`，可等待结果、取消或实时注入用户反馈；`serve_ui(harness)` 可把自定义 Harness 接入工作台。可从 [最小示例](../examples/minimal_agent.py) 开始，再看 [离线 ReplayProvider](../nanotask/core/replay.py)。

## 4. 启动顺序与审阅问题

`python -m nanotask` 交给 CLI；`ui` 打开 SQLite、装配本地 Harness、创建 Hub 和 HTTP 应用；HTTP 应用启动时调用 `hydrate_from_store`，关闭时清理 Hub。正常 UI 数据目录使用目录锁，传入自定义 `--db` 的路径与锁行为应单独核对。生产或调试启动先确认监听地址，不要直接按默认值对网络开放。

| 自查问题 | 证据入口 |
| --- | --- |
| 能否用离线模型和 Store 跑通一轮，而不启动 UI？ | [SDK/Server/CLI 测试](../tests/unit/test_app_server_cli.py)、[内核测试](../tests/unit/test_core_engine.py) |
| 新增工具该放在哪层？为何不直接从另一个 Pack 导入实现？ | [Preset 装配](../nanotask/app/presets.py)、[PackRegistrar](../nanotask/core/pack.py) |
| 当前模型的工作区规则来自哪里？SSH 是否与本地同样注入？ | `presets.py` 的 `_build_coding_system_prompt`、[规则发现](../nanotask/app/rules.py)。当前此处的自动工作区规则读取在 `LocalTarget` 分支内。 |
