# 05｜WebUI、协议与文件预览

返回 [00｜总览](00-项目总览与审计索引.md) · 下一篇 [06｜实操验证](06-实操验证与审计清单.md)

## 1. 从点击追到服务器，再追到界面

1. [App](../ui/src/App.tsx) 组织会话、文件树、编辑器、终端和聊天；[WS 客户端](../ui/src/transport/wsClient.ts) 发送 `cmd.*`，跟踪连接与序号。
2. [Hub](../nanotask/server/hub.py) 调度命令；[UIProjection](../nanotask/server/projection.py) 把 RunEvent 映射到 `RunView` 中的流式文本、Timeline、审批、Artifact、Mission 和上下文指标。
3. 服务器下发 `state.snapshot` 或 `state.patch`；[Zustand Store](../ui/src/store/useAppStore.ts) 接收并更新界面。重连时检查补丁是否能补齐，不满足条件时是否回落到快照。
4. 文件、Git 审阅、快照和终端另有服务端路由，不要只在 WS 命令表里找这些操作。草稿、面板开关、源码/预览偏好等 UI 交互状态不是 Run 事件。

[protocol.py](../nanotask/server/protocol.py) 定义协议，前端使用 [生成类型](../ui/src/generated/protocol.ts)。修改后运行 `python -m nanotask codegen --out ui/src/generated/protocol.ts`，再用 `--check` 核验；不要手改生成文件。样式读 [语义主题](../ui/src/styles/theme.css)，组件不要写死 Tailwind 调色板颜色。

## 2. 常用面板及核对点

| 面板 | 用途 | 优先看 |
| --- | --- | --- |
| 模型快捷栏 | 模型、推理强度、API Surface、上下文窗口 | [QuickModelBar](../ui/src/panels/QuickModelBar.tsx)：模型配置通过 `cmd.settings.update`，上下文窗口通过 `cmd.policy.update` |
| Timeline / 工具卡片 | 运行轮次、工具参数、结果摘要和跳转 | [TimelinePanel](../ui/src/panels/TimelinePanel.tsx)、[toolDisplay](../ui/src/panels/toolDisplay.ts)：Codex 多文件补丁显示首文件和其余文件数 |
| Context / Mission | 输入 Token 与窗口、占用率、阶段状态和证据 | [ContextMeter](../ui/src/panels/ContextMeter.tsx)、[MissionBoard](../ui/src/panels/MissionBoard.tsx) |
| 文件与审阅 | 文件树、查看编辑、Git Diff、恢复预览 | [FileTreePanel](../ui/src/panels/FileTreePanel.tsx)、[DiffAuditPanel](../ui/src/panels/DiffAuditPanel.tsx)、[RestoreModal](../ui/src/panels/RestoreModal.tsx) |
| 人工决策 | 处理中断的工具审批和问题答复 | [ApprovalBanner](../ui/src/panels/ApprovalBanner.tsx)，核对当前 Run ID 及审批/回复是两个路径 |

注意：投影对单条 Timeline 工具输出文本设 **32,768 字符**上限并附截断提示。这不是整份快照大小上限；不要据此认定累计历史一定很小。截断在投影层，未改写存储中的相应事件；若输出先被工具或上下文层收敛，还应查看相关 Artifact。

## 3. Markdown 文件源码与预览

在 NanoTask 的文件树打开 `.md` 或 `.markdown`，用文件查看器顶部 **Source / Preview** 切换。第一次默认源码；本浏览器记住所选模式。源码有行号和选区引用，预览只做整文件引用。未保存时预览当前草稿；切回源码仍可继续编辑，切换本身不重新读文件或写磁盘。服务器返回部分内容时，不要把预览当作全文。

文件预览复用 [MarkdownView](../ui/src/panels/MarkdownView.tsx)，但采用更严格的文件预览模式：文件预览不执行原始 HTML、不加载图片，也不打开未接入工作区路由的相对链接。本文档中的跨文件导航在 GitHub 等阅读器中可点击，NanoTask 中请按文件树编号打开。

源码：[FileViewerPanel](../ui/src/panels/FileViewerPanel.tsx)。测试：[源码/预览与草稿](../ui/src/test/fileViewer.test.tsx)、[工具卡片](../ui/src/test/toolCards.test.tsx)、[App 交互](../ui/src/test/app.test.tsx)、[投影](../tests/unit/test_context_projection.py)。
