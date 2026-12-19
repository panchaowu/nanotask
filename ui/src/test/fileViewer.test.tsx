import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { FileViewerPanel } from "../panels/FileViewerPanel";

function openFile(path: string, content: string, flags = {}) {
  const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async () =>
    Response.json({ path, content, size: content.length, truncated: false, is_binary: false, ...flags }),
  );
  const onAttachRange = vi.fn();
  const view = () => render(
    <FileViewerPanel
      hostId="local"
      filePath={path}
      token=""
      onAttachRange={onAttachRange}
      onFileSaved={vi.fn()}
      onOpenChanges={vi.fn()}
    />,
  );
  return { ...view(), reopen: view, fetchMock, onAttachRange };
}

const switchTo = (name: "Source" | "Preview") => fireEvent.click(screen.getByRole("button", { name }));

describe("Markdown file preview", () => {
  beforeEach(() => localStorage.clear());
  afterEach(() => vi.restoreAllMocks());

  it("defaults to source, quotes only the file in preview, and remembers an explicit switch", async () => {
    const { fetchMock, onAttachRange, unmount, reopen } = openFile("docs/README.MD", "# Header\nBody");
    expect(await screen.findByRole("button", { name: "Source", pressed: true })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "1" }));
    fireEvent.click(screen.getByRole("button", { name: "Ask AI (@L1)" }));
    expect(onAttachRange).toHaveBeenLastCalledWith(expect.objectContaining({ kind: "range", start_line: 1 }));

    switchTo("Preview");
    expect(screen.getByRole("heading", { name: "Header" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "1" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Quote to AI" }));
    fireEvent.keyDown(window, { key: "l", ctrlKey: true });
    const fileQuote = { kind: "file", path: "docs/README.MD", label: "README.MD", line_count: 2 };
    expect(onAttachRange).toHaveBeenNthCalledWith(2, fileQuote);
    expect(onAttachRange).toHaveBeenNthCalledWith(3, fileQuote);
    switchTo("Source");
    expect(screen.getByText("# Header")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Quote to AI" })).toBeInTheDocument();
    switchTo("Preview");
    expect(fetchMock).toHaveBeenCalledTimes(1);

    unmount();
    reopen();
    expect(await screen.findByRole("button", { name: "Preview", pressed: true })).toBeInTheDocument();
  });

  it("renders the unsaved draft and returns it to the editor without writing", async () => {
    const { fetchMock } = openFile("notes.markdown", "# On disk");
    fireEvent.click(await screen.findByRole("button", { name: "Edit" }));
    fireEvent.change(screen.getByRole("textbox", { name: "File contents" }), { target: { value: "# Draft" } });
    switchTo("Preview");
    expect(screen.getByRole("heading", { name: "Draft" })).toBeInTheDocument();
    expect(screen.getByText("Unsaved")).toBeInTheDocument();
    switchTo("Source");
    expect(screen.getByRole("textbox", { name: "File contents" })).toHaveValue("# Draft");
    switchTo("Preview");
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.getByRole("heading", { name: "On disk" })).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("keeps the truncation warning in both views and renders repository content safely", async () => {
    const { container } = openFile("README.md", [
      "| Name |\n| --- |\n| NanoTask |",
      "- [x] Ready",
      "![Diagram](https://example.com/image.png)",
      '<iframe src="https://example.com/embed"></iframe>',
      "[Relative](./other.md) [External](https://example.com/docs) [Protocol relative](//example.com)",
    ].join("\n\n"), { truncated: true });
    const notice = /only part of this file was loaded/i;
    expect(await screen.findByText(notice)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Edit" })).not.toBeInTheDocument();
    switchTo("Preview");
    expect(screen.getByText(notice)).toBeInTheDocument();
    expect(screen.getByRole("table")).toBeInTheDocument();
    expect(screen.getByRole("checkbox")).toBeChecked();
    expect(screen.getByText("Diagram")).toBeInTheDocument();
    expect(container.querySelector("img, iframe")).toBeNull();
    expect(screen.getByText("Relative").closest("a")).toBeNull();
    expect(screen.getByText("Protocol relative").closest("a")).toBeNull();
    expect(screen.getByRole("link", { name: "External" })).toHaveAttribute("href", "https://example.com/docs");
  });

  it.each([
    { path: "plain.txt", is_binary: false, visible: "No preview" },
    { path: "binary.md", is_binary: true, visible: /Binary file/ },
  ])("does not offer preview for $path", async ({ path, is_binary, visible }) => {
    openFile(path, "No preview", { is_binary });
    expect(await screen.findByText(visible)).toBeInTheDocument();
    expect(screen.queryByRole("group", { name: "Markdown view" })).not.toBeInTheDocument();
  });
});
