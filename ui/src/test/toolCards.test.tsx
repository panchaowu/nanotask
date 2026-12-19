import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { RunView, ToolCallView } from "../generated/protocol";
import { SubagentPanel } from "../panels/SubagentPanel";
import { TimelinePanel } from "../panels/TimelinePanel";
import { ToolCallCard } from "../panels/ToolCallCard";
import { useAppStore } from "../store/useAppStore";

const defaults = { preview: "", durationMs: 16, isError: false, turn: 1, seq: 2 };

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("semantic tool cards", () => {
  it("counts and colors changed lines for edits without counting shared context", () => {
    render(<ToolCallCard {...defaults} toolName="edit" argumentsObj={{ path: "src/app.py", old_string: "keep\nold\n", new_string: "keep\nnew\nextra\n" }} output="Edited src/app.py" />);
    const toggle = screen.getByRole("button", { name: /Edit app\.py/ });
    expect(within(toggle).getByText("+2")).toHaveClass("text-ok");
    expect(within(toggle).getByText("-1")).toHaveClass("text-bad");
    fireEvent.click(toggle);
    expect(screen.getByText("-old")).toHaveClass("bg-bad/10", "text-bad");
    expect(screen.getByText("+new")).toHaveClass("bg-ok/10", "text-ok");
    expect(screen.getByText("keep")).not.toHaveClass("text-ok");
    expect(screen.getByText("Raw Arguments / Output")).toBeInTheDocument();
  });

  it("highlights Codex patch hunks and excludes file headers from totals", () => {
    render(<ToolCallCard {...defaults} toolName="apply_patch" argumentsObj={{ patch: "*** Begin Patch\n*** Update File: app.py\n@@ def f():\n--- old\n+++ new\n*** End Patch" }} output="Applied patch to 1 file(s):\napp.py" />);
    const toggle = screen.getByRole("button", { name: /Patch app\.py/ });
    expect(within(toggle).getByText("+1")).toBeInTheDocument();
    expect(within(toggle).getByText("-1")).toBeInTheDocument();
    fireEvent.click(toggle);
    expect(screen.getByText("@@ def f():")).toHaveClass("text-accent");
    expect(screen.getByText("*** Update File: app.py")).not.toHaveClass("text-ok");
    expect(screen.getByText("+++ new")).toHaveClass("text-ok");
  });

  it("counts patch files and opens the first file", () => {
    const onOpenFile = vi.fn();
    render(<ToolCallCard {...defaults} toolName="apply_patch" onOpenFile={onOpenFile} output="Applied" argumentsObj={{
      patch: "*** Begin Patch\r\n*** Add File: src/new.ts\r\n+text\r\n*** Delete File: src/old.ts\r\n*** End Patch",
    }} />);
    const toggle = screen.getByRole("button", { name: /Patch new\.ts \(\+1 files\)/ });
    expect(within(toggle).getByText("2 files")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /^new\.ts$/ }));
    expect(onOpenFile).toHaveBeenCalledWith("src/new.ts", "");
  });

  it("renders command, cwd, exit status and separate output with copy actions", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    const clipboard = Object.getOwnPropertyDescriptor(navigator, "clipboard");
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText } });
    render(<ToolCallCard {...defaults} toolName="exec" argumentsObj={{ command: "pytest -q", cwd: "ui" }} output={"exit_code=0 timed_out=False duration=0.12s\n[stdout]\n3 passed\n\n[stderr]\nwarning from runner"} />);
    const toggle = screen.getByRole("button", { name: /\$ pytest -q/ });
    expect(within(toggle).getByText("exit 0")).toHaveClass("text-ok");
    fireEvent.click(toggle);
    expect(screen.getAllByText("$ pytest -q")).toHaveLength(2);
    expect(screen.getByText("cwd: ui")).toBeInTheDocument();
    expect(screen.getByText("[stdout]")).toHaveClass("text-ok");
    expect(screen.getByText("[stderr]")).toHaveClass("text-bad");
    expect(screen.getByText("3 passed")).toBeInTheDocument();
    expect(screen.getByText("warning from runner")).toBeInTheDocument();
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Copy command" }));
      fireEvent.click(screen.getByRole("button", { name: "Copy output" }));
    });
    expect(writeText).toHaveBeenNthCalledWith(1, "pytest -q");
    expect(writeText).toHaveBeenNthCalledWith(2, "3 passed\n\nwarning from runner");
    if (clipboard) Object.defineProperty(navigator, "clipboard", clipboard);
    else Reflect.deleteProperty(navigator, "clipboard");
  });

  it("distinguishes timeouts and combined process logs", () => {
    const { rerender } = render(<ToolCallCard {...defaults} isError toolName="exec" argumentsObj={{ command: "ls -la", host: "mac" }} output="host=ssh://mac exit_code=-1 timed_out=True duration=2.00s" />);
    expect(screen.getByText("timeout")).toHaveClass("text-warn");
    expect(screen.getByText("exit -1")).toHaveClass("text-bad");
    rerender(<ToolCallCard {...defaults} toolName="process" argumentsObj={{ action: "output", process_id: "job_1" }} output='{"status":"exited","exit_code":0,"output":"merged log"}' />);
    expect(screen.getByRole("button", { name: /Read process output job_1/ })).toBeInTheDocument();
    expect(screen.getByText("[combined output]")).toBeInTheDocument();
    expect(screen.getByText("merged log")).toBeInTheDocument();
  });

  it("renders semantic write and remote read titles with syntax highlighted code", () => {
    const onOpenFile = vi.fn();
    const { container } = render(<>
      <ToolCallCard {...defaults} toolName="write" argumentsObj={{ path: "src/app.py", content: "return 'é'\n" }} output="Wrote app.py" />
      <ToolCallCard {...defaults} toolName="read" argumentsObj={{ host: "mac", path: "C:\\src\\util.py", offset: 7, limit: 2 }} output={"     7|def util():\n     8|    return 1"} onOpenFile={onOpenFile} />
    </>);
    const write = screen.getByRole("button", { name: /Write app\.py/ });
    expect(within(write).getByText("1 lines")).toBeInTheDocument();
    expect(within(write).getByText("12 B")).toBeInTheDocument();
    fireEvent.click(write);
    const read = screen.getByRole("button", { name: /Read util\.py.*ssh:\/\/mac.*L7-8/ });
    fireEvent.click(screen.getByRole("button", { name: /^util\.py$/ }));
    expect(onOpenFile).toHaveBeenCalledWith("C:\\src\\util.py", "ssh://mac");
    expect(read).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(read);
    const code = container.querySelectorAll("pre.shiki:not(details pre)");
    expect(code).toHaveLength(2);
    expect(code[0]).toHaveTextContent("return 'é'");
    expect(code[1]).toHaveTextContent("def util(): return 1");
    expect(code[1]).not.toHaveTextContent("7|");
    expect(code[1].innerHTML).toContain("--nt-syn-token-keyword");
  });

  it("labels subagent actions and the new everyday tools", () => {
    render(<>
      <ToolCallCard {...defaults} output="" toolName="subagent" argumentsObj={{ action: "wait", child_run_id: "child-1" }} />
      <ToolCallCard {...defaults} output="" toolName="view_image" argumentsObj={{ path: "shot.png", host: "ios" }} />
      <ToolCallCard {...defaults} output="" toolName="ask_human" argumentsObj={{ question: "Which one?" }} />
      <ToolCallCard {...defaults} output="" toolName="web_fetch" argumentsObj={{ url: "https://example.org" }} />
    </>);
    expect(screen.getByRole("button", { name: /Wait for subagents.*child-1/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /View image shot\.png.*ios/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Ask user: Which one/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Fetch https:\/\/example\.org/ })).toBeInTheDocument();
  });

  it("lists remote directory entries and capped grep matches without counting the marker", () => {
    render(<>
      <ToolCallCard {...defaults} toolName="list_dir" argumentsObj={{ path: "src", host: "mac" }} output="f       42 app.py" />
      <ToolCallCard {...defaults} toolName="grep" argumentsObj={{ pattern: "hello" }} output={"app.py:2:print('hello')\n... (capped at 1 matches)"} />
    </>);
    fireEvent.click(screen.getByRole("button", { name: /List dir src.*1 items/ }));
    fireEvent.click(screen.getByRole("button", { name: /Grep "hello".*1\+ matches/ }));
    expect(screen.getByText("app.py")).toBeInTheDocument();
    expect(screen.getByText("42 B")).toBeInTheDocument();
    expect(screen.getByText("app.py:2")).toBeInTheDocument();
    expect(screen.getByText("... (capped at 1 matches)")).toBeInTheDocument();
  });
});

function runningRun(calls: ToolCallView[]): RunView {
  const store = useAppStore.getState();
  store.applyFixtureJsonl(JSON.stringify({ run_id: "rich_tool_test", seq: 1, kind: "run.started", payload: {} }));
  return { ...useAppStore.getState().snapshot.runs.rich_tool_test, status: "running", tool_calls: calls };
}

function live(name: string, args: Record<string, unknown>, startedAt: string): ToolCallView {
  return { call_id: name, name, status: "running", arguments: args, preview: "", output: "", duration_ms: 0, is_error: false, started_at: startedAt };
}

it("shows readable per-call live activity and elapsed time in the timeline", () => {
  vi.useFakeTimers();
  vi.setSystemTime(new Date("2026-12-19T12:00:10Z"));
  const run = runningRun([
    live("read", { path: "src/app.py", limit: 120 }, "2026-12-19T12:00:05Z"),
    live("exec", { host: "mac", command: "ls -la", cwd: "src" }, "2026-12-19T12:00:09Z"),
  ]);
  render(<TimelinePanel runs={[run]} activeRun={run} modelName="model" activeHostId="local" selectedFilePath="" token="" readOnlyMode={false} onToggleReadOnly={vi.fn()} onStartRun={vi.fn()} onSteer={vi.fn()} onCancel={vi.fn()} />);
  expect(screen.getByText("Reading app.py (L1-120)…")).toBeInTheDocument();
  expect(screen.getByText("Running [ssh://mac] $ ls -la (in src)…")).toBeInTheDocument();
  expect(within(screen.getByTestId("live-thinking-indicator")).getByText("Executing · Reading app.py (L1-120)… (+1 more)")).toBeInTheDocument();
  expect(screen.getByLabelText("5 seconds elapsed")).toHaveTextContent("5s");
  expect(screen.getByLabelText("1 seconds elapsed")).toHaveTextContent("1s");
  act(() => vi.advanceTimersByTime(2000));
  expect(screen.getByLabelText("7 seconds elapsed")).toBeInTheDocument();
  expect(screen.getByLabelText("3 seconds elapsed")).toBeInTheDocument();
});

it("reuses completed and live semantic cards in the subagent inspector", () => {
  const run = runningRun([
    live("exec", { command: "pytest -q" }, ""),
    { ...live("edit", { path: "app.py", old_string: "a", new_string: "b" }, ""), status: "completed", output: "Edited app.py" },
  ]);
  render(<SubagentPanel runs={{ [run.run_id]: run }} activeRunId={run.run_id} onSelectRun={vi.fn()} onCancelRun={vi.fn()} />);
  expect(screen.getByText("Running $ pytest -q (in .)…")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: /Edit app\.py/ }));
  expect(screen.getByText("+b")).toHaveClass("text-ok");
});
