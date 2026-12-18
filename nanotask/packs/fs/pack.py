"""FsPack: ExecutionTarget-backed file tools (works identically on LocalTarget & SSHTarget)."""

from __future__ import annotations

import re

from nanotask.core import Artifact, ExecutionTarget, PackRegistrar, ToolContext, ToolResult, tool
from nanotask.packs.fs.patch import apply_hunks, unified_diff


class FsPack:
    name = "fs"
    version = "2.0.0"
    dependencies: tuple[str, ...] = ()

    def __init__(self, target: ExecutionTarget, *, read_only: bool = False) -> None:
        self.target = target
        self.read_only = read_only

    def register(self, registrar: PackRegistrar) -> None:
        self._register_read_tools(registrar)
        if not self.read_only:
            self._register_write_tools(registrar)

    def _register_read_tools(self, registrar: PackRegistrar) -> None:
        target = self.target

        @tool(name="read", description="Read a text file with optional 1-based line offset and limit.", read_only=True, idempotent=True)
        async def read_file(path: str, offset: int = 1, limit: int = 200) -> str:
            raw = await target.read_bytes(path)
            lines = raw.decode("utf-8", errors="replace").splitlines()
            start = max(0, offset - 1)
            end = start + max(1, limit)
            selected = lines[start:end]
            rendered = "\n".join(f"{start + i + 1:6d}|{line}" for i, line in enumerate(selected))
            if end < len(lines):
                rendered += f"\n... ({len(lines) - end} more lines; total {len(lines)})"
            return rendered

        @tool(name="list_dir", description="List files and subdirectories in a workspace directory.", read_only=True, idempotent=True)
        async def list_dir(path: str = ".") -> str:
            entries = await target.list_dir(path)
            return "\n".join(
                f"{'d' if e.is_dir else 'f'} {e.size:>8d} {e.path}" for e in entries
            ) or "(empty directory)"

        @tool(name="glob", description="Find files matching a glob pattern inside the workspace.", read_only=True, idempotent=True)
        async def glob_files(pattern: str, root: str = ".") -> str:
            matches = await target.glob(pattern, root=root)
            return "\n".join(matches[:500]) or "(no matches)"

        @tool(name="grep", description="Search regex pattern across text files in the workspace.", read_only=True, idempotent=True)
        async def grep_files(pattern: str, glob_pattern: str = "*", max_matches: int = 100) -> str:
            return await _grep_target(target, pattern, glob_pattern, max_matches)

        registrar.add_tool(read_file)
        registrar.add_tool(list_dir)
        registrar.add_tool(glob_files)
        registrar.add_tool(grep_files)

    def _register_write_tools(self, registrar: PackRegistrar) -> None:
        target = self.target

        @tool(name="write", description="Create or overwrite a UTF-8 text file in the workspace.")
        async def write_file(path: str, content: str, ctx: ToolContext) -> ToolResult:
            before = ""
            st = await target.stat(path)
            if st.exists and st.is_file:
                before = (await target.read_bytes(path)).decode("utf-8", errors="replace")
            await target.write_bytes(path, content.encode("utf-8"))
            diff = unified_diff(path, before, content)
            art = Artifact(kind="diff", title=f"write {path}", path=path, data={"diff": diff})
            ctx.emit_artifact(art)
            return ToolResult.ok(f"Wrote {len(content)} chars to {path}", call_id=ctx.call_id, name="write")

        @tool(name="edit", description="Replace an exact unique string in a file.")
        async def edit_file(
            path: str, old_string: str, new_string: str, replace_all: bool = False, ctx: ToolContext | None = None
        ) -> ToolResult:
            before = (await target.read_bytes(path)).decode("utf-8")
            count = before.count(old_string)
            if count == 0:
                return ToolResult.error(f"old_string not found in {path}", name="edit")
            if count > 1 and not replace_all:
                return ToolResult.error(
                    f"old_string matched {count} times in {path}; pass replace_all=True or provide more context",
                    name="edit",
                )
            after = before.replace(old_string, new_string) if replace_all else before.replace(old_string, new_string, 1)
            await target.write_bytes(path, after.encode("utf-8"))
            diff = unified_diff(path, before, after)
            if ctx is not None:
                ctx.emit_artifact(Artifact(kind="diff", title=f"edit {path}", path=path, data={"diff": diff}))
            return ToolResult.ok(f"Edited {path} ({count if replace_all else 1} replacement(s))", name="edit")

        @tool(name="apply_patch", description="Apply a unified diff patch to a file in the workspace.")
        async def patch_file(path: str, patch: str, ctx: ToolContext) -> ToolResult:
            before = ""
            st = await target.stat(path)
            if st.exists and st.is_file:
                before = (await target.read_bytes(path)).decode("utf-8")
            after = apply_hunks(before, patch)
            await target.write_bytes(path, after.encode("utf-8"))
            diff = unified_diff(path, before, after)
            ctx.emit_artifact(Artifact(kind="diff", title=f"patch {path}", path=path, data={"diff": diff}))
            return ToolResult.ok(f"Patched {path} cleanly", call_id=ctx.call_id, name="apply_patch")

        @tool(name="move", description="Move or rename a file within the workspace.")
        async def move_file(src: str, dst: str) -> str:
            await target.move_path(src, dst)
            return f"Moved {src} -> {dst}"

        @tool(name="delete", description="Delete a file or empty directory within the workspace.")
        async def delete_file(path: str) -> str:
            await target.delete_path(path)
            return f"Deleted {path}"

        registrar.add_tool(write_file)
        registrar.add_tool(edit_file)
        registrar.add_tool(patch_file)
        registrar.add_tool(move_file)
        registrar.add_tool(delete_file)


async def _grep_target(
    target: ExecutionTarget, pattern: str, glob_pattern: str, max_matches: int
) -> str:
    rx = re.compile(pattern)
    files = await target.glob(glob_pattern)
    hits: list[str] = []
    for file_path in files:
        st = await target.stat(file_path)
        if not st.is_file or st.size > 2_000_000:
            continue
        try:
            raw = await target.read_bytes(file_path)
        except OSError:
            continue
        if b"\x00" in raw[:1024]:
            continue
        for line_no, line in enumerate(raw.decode("utf-8", errors="replace").splitlines(), start=1):
            if rx.search(line):
                hits.append(f"{file_path}:{line_no}:{line}")
                if len(hits) >= max_matches:
                    return "\n".join(hits) + f"\n... (capped at {max_matches} matches)"
    return "\n".join(hits) or "(no matches)"
