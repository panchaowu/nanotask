import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "../App";
import { useAppStore } from "../store/useAppStore";
import { NanoTaskWSClient } from "../transport/wsClient";

const SAMPLE_FIXTURE_JSONL = [
  JSON.stringify({
    run_id: "run_demo",
    seq: 1,
    kind: "run.started",
    payload: {
      turn: 0,
      system_prompt: "You are a surgical coding agent.",
      tools: ["read", "edit", "exec"],
      prompt: "Check pyproject.toml and summarize",
    },
    timestamp: "",
  }),
  JSON.stringify({
    run_id: "run_demo",
    seq: 2,
    kind: "user.message",
    payload: { turn: 0, text: "Check pyproject.toml and summarize" },
    timestamp: "",
  }),
  JSON.stringify({ run_id: "run_demo", seq: 3, kind: "turn.started", payload: { turn: 1 }, timestamp: "" }),
  JSON.stringify({
    run_id: "run_demo",
    seq: 3,
    kind: "context.built",
    payload: {
      estimated_tokens: 12000,
      total_tokens: 120,
      compactions: 2,
      last_real_input_tokens: 10000,
      last_cached_tokens: 8000,
      occupancy_pct: 9.4,
      decayed_images: 4,
    },
    timestamp: "",
  }),
  JSON.stringify({
    run_id: "run_demo",
    seq: 4,
    kind: "tool.started",
    payload: { call_id: "tc_read", tool: "read", arguments: { path: "pyproject.toml" } },
    timestamp: "",
  }),
  JSON.stringify({
    run_id: "run_demo",
    seq: 5,
    kind: "tool.completed",
    payload: {
      call_id: "tc_read",
      tool: "read",
      is_error: false,
      duration_ms: 14,
      preview: "name = nanotask",
      output: "[project]\nname = \"nanotask\"\nversion = \"2.0.0a0\"",
    },
    timestamp: "",
  }),
  JSON.stringify({
    run_id: "run_demo",
    seq: 6,
    kind: "model.delta",
    payload: { text: "Inspecting **project** `nanotask`\n\n```python\ndef solve(x: int) -> int:\n    return x + 1\n```" },
    timestamp: "",
  }),
  JSON.stringify({ run_id: "run_demo", seq: 7, kind: "model.completed", payload: { turn: 1 }, timestamp: "" }),
  JSON.stringify({
    run_id: "run_demo",
    seq: 8,
    kind: "artifact.created",
    payload: {
      artifact_id: "art_1",
      kind: "diff",
      title: "patch main.py",
      path: "main.py",
      data: { diff: "@@ -1 +1 @@\n-old\n+new" },
    },
    timestamp: "",
  }),
  JSON.stringify({
    run_id: "run_demo",
    seq: 9,
    kind: "approval.requested",
    payload: {
      approval_id: "apr_1",
      call_id: "call_pay",
      tool: "payment_confirm",
      reason: "High risk payment action",
      risk: "high",
    },
    timestamp: "",
  }),
].join("\n");

describe("NanoTask V2 Full WebUI (Offline Fixture Replay + Tabs + Settings + AuthGate + Debug Bridge)", () => {
  beforeEach(() => {
    useAppStore.getState().reset();
    window.localStorage.clear();
  });

  it.each(["interrupted", "failed", "cancelled"])("resumes a %s run by ID", async (status) => {
    const wsSend = vi.spyOn(NanoTaskWSClient.prototype, "send").mockImplementation(() => {});
    const connect = vi.spyOn(NanoTaskWSClient.prototype, "connect").mockImplementation(() => {});
    const fetchMock = vi.spyOn(globalThis, "fetch").mockResolvedValue(Response.json({}));
    try {
      render(<App />);
      await waitFor(() => expect(connect).toHaveBeenCalled());
      act(() => useAppStore.getState().applyFixtureJsonl(SAMPLE_FIXTURE_JSONL + "\n" + JSON.stringify({
        run_id: "run_demo", seq: 10, kind: "run.finished", payload: { status }, timestamp: "",
      })));
      expect(screen.getByRole("button", { name: "Retry" })).toBeInTheDocument();
      fireEvent.click(screen.getByRole("button", { name: "Resume Checkpoint" }));
      expect(wsSend).toHaveBeenCalledWith({ type: "cmd.run.resume", payload: { run_id: "run_demo" } });
    } finally {
      wsSend.mockRestore();
      connect.mockRestore();
      fetchMock.mockRestore();
    }
  });

  it("sends shortcuts from the header and composer without saving settings", async () => {
    const wsSend = vi.spyOn(NanoTaskWSClient.prototype, "send").mockImplementation(() => {});
    const connect = vi.spyOn(NanoTaskWSClient.prototype, "connect").mockImplementation(() => {});
    const fetchMock = vi.spyOn(globalThis, "fetch").mockResolvedValue(Response.json({}));
    try {
      const { snapshot } = useAppStore.getState();
      useAppStore.setState({ snapshot: { ...snapshot, settings: { ...snapshot.settings, provider: {
        ...snapshot.settings.provider, available_models: ["example-fast", "example-deep"],
      } } } });
      render(<App />);
      await waitFor(() => expect(connect).toHaveBeenCalled());
      const [model, composerModel] = screen.getAllByRole("button", { name: /^Switch model:/ });
      expect(composerModel).toBeInTheDocument();
      fireEvent.click(model);
      fireEvent.click(screen.getByRole("button", { name: "Refresh models" }));
      expect(wsSend).toHaveBeenCalledWith({ type: "cmd.settings.update", payload: { refresh_models: true } });
      fireEvent.click(screen.getByRole("button", { name: "high" }));
      expect(wsSend).toHaveBeenCalledWith({ type: "cmd.settings.update", payload: { reasoning_effort: "high" } });
      const surfaces = within(screen.getByRole("group", { name: "API Surface" }));
      expect(surfaces.getByRole("button", { name: "responses" })).toHaveAttribute("aria-pressed", "true");
      fireEvent.click(surfaces.getByRole("button", { name: "chat" }));
      expect(wsSend).toHaveBeenCalledWith({ type: "cmd.settings.update", payload: { api_surface: "chat" } });
      fireEvent.change(screen.getByRole("textbox", { name: "Search or enter model" }), { target: { value: "deep" } });
      expect(screen.queryByRole("button", { name: "example-fast" })).not.toBeInTheDocument();
      fireEvent.click(screen.getByRole("button", { name: "example-deep" }));
      expect(wsSend).toHaveBeenCalledWith({ type: "cmd.settings.update", payload: { model: "example-deep" } });
      const [topWindow, composerWindow] = screen.getAllByRole("button", { name: "Context window: 128k" });
      fireEvent.click(topWindow);
      fireEvent.click(screen.getByRole("button", { name: "64k" }));
      expect(wsSend).toHaveBeenCalledWith({ type: "cmd.policy.update", payload: { context_window_tokens: 64000 } });
      fireEvent.click(composerWindow);
      const custom = screen.getByRole("spinbutton", { name: "Custom context tokens" });
      fireEvent.change(custom, { target: { value: "96001" } });
      fireEvent.keyDown(custom, { key: "Enter" });
      expect(wsSend).toHaveBeenCalledWith({ type: "cmd.policy.update", payload: { context_window_tokens: 96001 } });
    } finally {
      wsSend.mockRestore();
      connect.mockRestore();
      fetchMock.mockRestore();
    }
  });

  it("renders cumulative tokens and L2/L3 compactions from the context event", () => {
    useAppStore.getState().applyFixtureJsonl(SAMPLE_FIXTURE_JSONL);
    render(<App />);
    fireEvent.click(screen.getByRole("button", { name: /^context$/i }));
    expect(screen.getByText("Total Tokens: 120")).toBeInTheDocument();
    expect(screen.getByText("10,000 / 128,000")).toBeInTheDocument();
    expect(screen.getByText("L2/L3 Compactions: 2")).toBeInTheDocument();
  });

  it("shows AuthGate only when server responds 401 (opt-in token mode)", async () => {
    const origFetch = globalThis.fetch;
    globalThis.fetch = (async () => new Response("unauthorized", { status: 401 })) as typeof fetch;
    try {
      render(<App />);
      expect(await screen.findByText(/Connect to NanoTask V2/i)).toBeInTheDocument();
      expect(screen.getByPlaceholderText(/Paste token/i)).toBeInTheDocument();
    } finally {
      globalThis.fetch = origFetch;
    }
  });

  it("browses and switches workspace folders from the file tree and host editor", async () => {
    const wsSend = vi.spyOn(NanoTaskWSClient.prototype, "send").mockImplementation(() => {});
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = new URL(String(input), window.location.href);
      if (url.pathname !== "/api/fs/dirs") return Response.json({ entries: [] });
      const path = url.searchParams.get("path");
      const current = path === "." ? "/work" : path;
      const entries = current === "/work" ? [
        { name: "project", path: "/work/project", is_git: true },
        { name: "ordinary", path: "/work/ordinary", is_git: false },
        ...(url.searchParams.get("show_hidden") === "1"
          ? [{ name: ".cache", path: "/work/.cache", is_git: false }]
          : []),
      ] : [];
      return Response.json({ current, roots: ["/"], quick_paths: [{ label: "Home", path: "/home" }], entries });
    });
    try {
      render(<App />);
      fireEvent.click(screen.getByRole("button", { name: "Switch Folder" }));
      const modal = within(screen.getByRole("dialog", { name: "Choose Workspace Folder" }));
      expect(modal.getByRole("region", { name: "Recent Workspaces" })).toBeInTheDocument();
      const shortcuts = within(modal.getByRole("region", { name: "Drives / Quick Access" }));
      expect(await shortcuts.findByRole("button", { name: "/" })).toBeInTheDocument();
      expect(shortcuts.getByRole("button", { name: "Home" })).toBeInTheDocument();
      expect(modal.getByText("git")).toBeInTheDocument();
      fireEvent.change(modal.getByRole("searchbox", { name: "Filter folders" }), { target: { value: "ord" } });
      expect(modal.queryByText("git")).not.toBeInTheDocument();
      fireEvent.change(modal.getByRole("searchbox", { name: "Filter folders" }), { target: { value: "" } });
      expect(modal.queryByRole("button", { name: ".cache" })).not.toBeInTheDocument();
      fireEvent.click(modal.getByRole("checkbox", { name: "Show hidden" }));
      expect(await modal.findByRole("button", { name: ".cache" })).toBeInTheDocument();
      fireEvent.click(modal.getByRole("button", { name: "project git" }));
      const trail = within(modal.getByRole("navigation", { name: "Workspace breadcrumbs" }));
      expect(await trail.findByRole("button", { name: "project" })).toHaveAttribute("aria-current", "location");
      fireEvent.click(trail.getByRole("button", { name: "work" }));
      expect(await modal.findByRole("button", { name: "project git" })).toBeInTheDocument();
      const pathInput = modal.getByRole("textbox", { name: "Folder path" });
      fireEvent.change(pathInput, { target: { value: "/work/project" } });
      fireEvent.submit(pathInput.closest("form")!);
      await trail.findByRole("button", { name: "project" });
      const treeRequests = () => fetchMock.mock.calls.filter(([url]) => String(url).startsWith("/api/workspace/tree?")).length;
      const priorTreeRequests = treeRequests();
      fireEvent.click(modal.getByRole("button", { name: "Open Current Folder" }));
      expect(wsSend).toHaveBeenCalledWith({ type: "cmd.host.configure", payload: { host_id: "local", workspace: "/work/project" } });
      expect(screen.queryByRole("dialog", { name: "Choose Workspace Folder" })).not.toBeInTheDocument();

      const snapshot = useAppStore.getState().snapshot;
      act(() => useAppStore.getState().applyServerMessage({
        type: "state.snapshot", seq: snapshot.seq + 1,
        payload: { ...snapshot, seq: snapshot.seq + 1, hosts: [{ ...snapshot.hosts[0], workspace: "/work/project" }] },
      }));
      await waitFor(() => expect(treeRequests()).toBeGreaterThan(priorTreeRequests));
      fireEvent.click(screen.getByRole("button", { name: "Sessions (0)" }));
      fireEvent.click(screen.getByTitle("Edit workspace path"));
      fireEvent.click(screen.getByRole("button", { name: "Browse" }));
      const reopened = within(screen.getByRole("dialog", { name: "Choose Workspace Folder" }));
      const recent = within(reopened.getByRole("region", { name: "Recent Workspaces" }));
      fireEvent.click(recent.getByRole("button", { name: "/work/project" }));
      expect(await reopened.findByRole("button", { name: "project" })).toHaveAttribute("aria-current", "location");
    } finally {
      wsSend.mockRestore();
      fetchMock.mockRestore();
    }
  });

  it("refreshes the file tree and Git changes when the thread switches workspaces on the same host", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => {
      const workspace = useAppStore.getState().snapshot.hosts[0].workspace;
      const name = workspace === "/repo-b" ? "branch-b" : "branch-a";
      return String(url).startsWith("/api/workspace/changes?")
        ? Response.json({ is_git_repo: true, branch: name, files: [] })
        : Response.json({ entries: [] });
    });
    try {
      render(<App />);
      fireEvent.click(screen.getByRole("button", { name: /^changes$/i }));
      expect(await screen.findByText("branch-a")).toBeInTheDocument();
      const treeRequests = () => fetchMock.mock.calls.filter(([url]) => String(url).startsWith("/api/workspace/tree?")).length;
      const previous = treeRequests();
      const { snapshot } = useAppStore.getState();
      act(() => useAppStore.getState().applyServerMessage({
        type: "state.snapshot", seq: snapshot.seq + 1,
        payload: {
          ...snapshot, seq: snapshot.seq + 1, active_thread_id: "thread-b",
          hosts: [{ ...snapshot.hosts[0], workspace: "/repo-b" }],
        },
      }));
      expect(await screen.findByText("branch-b")).toBeInTheDocument();
      expect(screen.queryByText("branch-a")).not.toBeInTheDocument();
      await waitFor(() => expect(treeRequests()).toBeGreaterThan(previous));
    } finally {
      fetchMock.mockRestore();
    }
  });

  it("replays fixture, renders Markdown, expandable ToolCallCard, working top tabs, and SettingsModal", () => {
    useAppStore.getState().applyFixtureJsonl(SAMPLE_FIXTURE_JSONL);
    render(<App />);

    // User prompt is ALWAYS visible in Timeline, and switching left sidebar to Sessions shows it as title
    expect(screen.getByText("Check pyproject.toml and summarize")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Sessions \(1\)/i }));
    expect(screen.getAllByText("Check pyproject.toml and summarize").length).toBeGreaterThanOrEqual(2);

    // System Prompt & Active Tools disclosure bar is visible and expandable
    fireEvent.click(screen.getByText(/System Prompt & Active Tools \(3\)/i));
    expect(screen.getAllByText(/You are a surgical coding agent\./i).length).toBeGreaterThanOrEqual(1);

    // Markdown bold/code + Shiki CSS-variable syntax highlighting rendered synchronously!
    expect(screen.getByText("project")).toBeInTheDocument();
    expect(screen.getByText("nanotask")).toBeInTheDocument();
    const shikiEl = document.querySelector("pre.shiki");
    expect(shikiEl).not.toBeNull();
    expect(shikiEl?.innerHTML).toContain("--nt-syn-token-keyword");

    // Expandable ToolCallCard shows Shiki-highlighted JSON arguments & output when clicked
    fireEvent.click(screen.getByRole("button", { name: /read.*name = nanotask/i }));
    expect(screen.getByText(/"pyproject\.toml"/)).toBeInTheDocument();
    expect(screen.getByText(/version = "2.0.0a0"/)).toBeInTheDocument();

    // ApprovalBanner rendered
    expect(screen.getByRole("button", { name: /Approve/i })).toBeInTheDocument();

    // Top Tabs actually switch main workspace views!
    fireEvent.click(screen.getByRole("button", { name: /^artifacts$/i }));
    expect(screen.getAllByText("patch main.py").length).toBeGreaterThanOrEqual(1);

    fireEvent.click(screen.getByRole("button", { name: /^subagents$/i }));
    expect(screen.getByText(/Run & Subagent Tree/i)).toBeInTheDocument();

    // Settings modal opens cleanly and switches to extensible Appearance & Theme tab
    fireEvent.click(screen.getByRole("button", { name: /Settings/i }));
    expect(screen.getByText(/Provider & Harness Settings/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Test \/ Models/i })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Appearance & Theme/i }));
    fireEvent.click(screen.getByRole("button", { name: /Warm Parchment \(Light\)/i }));
    expect(document.documentElement.getAttribute("data-theme")).toBe("warm-light");
    expect(document.documentElement.style.getPropertyValue("--nt-bg-canvas")).toBe("#faf9f5");
  });

  it("stays locked to bottom when streaming suddenly grows scrollHeight, yet disengages when user scrolls up", () => {
    useAppStore.getState().applyFixtureJsonl(SAMPLE_FIXTURE_JSONL);
    render(<App />);

    const scroller = screen.getByTestId("timeline-scroll-container");
    let mockScrollHeight = 2000;
    Object.defineProperty(scroller, "scrollHeight", {
      configurable: true,
      get: () => mockScrollHeight,
    });
    Object.defineProperty(scroller, "clientHeight", { configurable: true, value: 500 });

    // Start at bottom
    scroller.scrollTop = 1500;
    fireEvent.scroll(scroller);

    // Simulate a large streaming code block jumping scrollHeight +300px BEFORE scroll event fires:
    // autoFollow MUST remain engaged (must NOT show Jump button!)
    mockScrollHeight = 2300;
    fireEvent.scroll(scroller);
    expect(screen.queryByRole("button", { name: /Jump to latest|Follow live output/i })).not.toBeInTheDocument();

    // Now simulate the user scrolling upward while scrollHeight is unchanged
    scroller.scrollTop = 200;
    fireEvent.scroll(scroller);
    expect(screen.getByRole("button", { name: /Jump to latest|Follow live output/i })).toBeInTheDocument();

    // New streaming token arrives -> must NOT yank scrollTop back down
    const curRun = useAppStore.getState().snapshot.runs.run_demo;
    act(() => {
      useAppStore.getState().applyServerMessage({
        type: "state.patch",
        seq: 99,
        payload: {
          run_id: "run_demo",
          run: { ...curRun, status: "running", streaming_text: "More streaming text..." },
        },
      });
    });
    expect(scroller.scrollTop).toBe(200);

    // Clicking the button jumps cleanly back to bottom and re-engages follow mode
    fireEvent.click(screen.getByRole("button", { name: /Jump to latest|Follow live output/i }));
    expect(scroller.scrollTop).toBe(2300);
    expect(screen.queryByRole("button", { name: /Jump to latest|Follow live output/i })).not.toBeInTheDocument();
  });

  it("supports @mention autocomplete and smart paste collapse into compact context chips", () => {
    useAppStore.getState().applyFixtureJsonl(SAMPLE_FIXTURE_JSONL);
    render(<App />);

    const textarea = screen.getByPlaceholderText(/Type @ to attach files/i);
    // 1. Typing @ opens mention menu with @GitChanges
    fireEvent.change(textarea, { target: { value: "Review @git" } });
    expect(screen.getByText("@GitChanges")).toBeInTheDocument();
    fireEvent.mouseDown(screen.getByText("@GitChanges"));
    expect(useAppStore.getState().composerAttachments.some((a) => a.kind === "changes")).toBe(true);

    // 2. Pasting > 15 lines collapses into a compact Pasted chip
    const longLog = Array.from({ length: 20 }, (_, i) => `log line ${i + 1}`).join("\n");
    fireEvent.paste(textarea, {
      clipboardData: {
        items: [],
        getData: (t: string) => (t === "text/plain" ? longLog : ""),
      },
    });
    expect(screen.getByText("Pasted (20 lines)")).toBeInTheDocument();
  });

  it("exposes MCP, Skills, Policy settings tabs, Read-Only toggle, and Terminal panel", () => {
    useAppStore.getState().applyFixtureJsonl(SAMPLE_FIXTURE_JSONL);
    render(<App />);

    // Read-Only mode toggle in Composer
    const modeBtn = screen.getByRole("button", { name: /^Agent$/i });
    fireEvent.click(modeBtn);
    expect(screen.getByRole("button", { name: /^Read-Only$/i })).toBeInTheDocument();

    // Bottom docked Terminal is open by default with drag resizer, device selector, and Running Tasks rail
    expect(screen.getByRole("separator", { name: /Resize bottom terminal/i })).toBeInTheDocument();
    const deviceSelect = screen.getByLabelText(/Target device for new terminal/i) as HTMLSelectElement;
    expect(deviceSelect).toBeInTheDocument();
    expect(screen.getByText(/Running Tasks \(0\)/i)).toBeInTheDocument();

    // Selecting a remote SSH host in terminal selector must persist (regression guard against snap-back)
    act(() => {
      const snap = useAppStore.getState().snapshot;
      useAppStore.getState().applyServerMessage({
        type: "state.snapshot",
        seq: snap.seq + 1,
        payload: {
          ...snap,
          hosts: [
            ...snap.hosts,
            {
              id: "ssh://mac",
              mode: "ssh_agentless",
              host: "mac",
              workspace: "/Users/devuser",
              port: 22,
              identity_file: "",
              has_password: true,
              connected: true,
              os_info: "Darwin arm64",
              last_error: "",
            },
          ],
        },
      });
    });
    fireEvent.change(deviceSelect, { target: { value: "ssh://mac" } });
    expect(deviceSelect.value).toBe("ssh://mac");

    // Execution Targets panel supports adding SSH remotes directly in UI
    fireEvent.click(screen.getByRole("button", { name: /Sessions \(1\)/i }));
    fireEvent.click(screen.getByTitle(/Add SSH remote host/i));
    expect(screen.getByPlaceholderText(/user@192\.0\.2\.10/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Add & Connect/i })).toBeInTheDocument();

    // SettingsModal 5-tab Control Center: MCP, Skills, Policy
    fireEvent.click(screen.getByRole("button", { name: /MCP 0\/0/i }));
    fireEvent.click(screen.getByRole("button", { name: /^MCP \(0\)$/i }));
    expect(screen.getByRole("button", { name: /Import mcp\.json/i })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /^Skills \(0\)$/i }));
    expect(screen.getByText(/Discovered Skills \(0\)/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /^Policy$/i }));
    expect(screen.getByText(/Shell Execution Policy/i)).toBeInTheDocument();
    // Live Mission Board & Phase Focus compact toggle
    act(() => {
      const cur = useAppStore.getState().snapshot.runs.run_demo;
      useAppStore.getState().applyServerMessage({
        type: "state.patch",
        seq: 120,
        payload: {
          run_id: "run_demo",
          run: {
            ...cur,
            mission: {
              goal: "Audit protocol framing",
              phases: [
                { id: "p1", title: "Locate entry", status: "completed", objective: "", outcome: "Found sub_104A20" },
                { id: "p2", title: "Verify table", status: "in_progress", objective: "Dump 256B S-Box", outcome: "" },
              ],
              discoveries: [{ id: "d1", fact: "Magic 0x00020100", evidence: "cap:0x00", status: "verified" }],
              dead_ends: ["Not PKCS7"],
              open_questions: [],
              replan_log: ["Added dynamic check"],
            },
          },
        },
      });
    });
    expect(screen.getByTestId("mission-board")).toBeInTheDocument();
    expect(screen.getByText(/Phase 2\/2 · Verify table/i)).toBeInTheDocument();
    expect(screen.getByText(/Magic 0x00020100/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /View: Detailed/i }));
    expect(screen.getByRole("button", { name: /View: Phase Focus/i })).toBeInTheDocument();
    expect(screen.getByText(/1 tool step/i)).toBeInTheDocument();

    // Top-level `mission` workbench tab opens dedicated Mission Control & Dynamic Plan view
    fireEvent.click(screen.getByRole("button", { name: /^mission/i }));
    expect(screen.getByText(/Mission Control & Dynamic Plan/i)).toBeInTheDocument();
    expect(screen.getByText(/Phase Progress \(1\/2 completed\)/i)).toBeInTheDocument();
  });

  it("executes semantic Debug Bridge actions deterministically", () => {
    useAppStore.getState().applyFixtureJsonl(SAMPLE_FIXTURE_JSONL);
    const ack = useAppStore.getState().executeDebugAction({
      type: "open_settings",
      open: true,
    });
    expect(ack.settings_open).toBe(true);
    expect(ack.run_count).toBe(1);
    expect(ack.thread_count).toBe(1);
  });
});
