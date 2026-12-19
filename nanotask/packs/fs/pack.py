"""FsPack: ExecutionTarget-backed file tools (works identically on LocalTarget & SSHTarget)."""

from __future__ import annotations

from base64 import b64encode
from collections.abc import Callable
from pathlib import PurePath

from nanotask.core import (
    Artifact,
    ExecutionTarget,
    ImagePart,
    PackRegistrar,
    ToolContext,
    ToolResult,
    tool,
)
from nanotask.packs.fs.apply import apply_patch
from nanotask.packs.fs.patch import unified_diff
from nanotask.platform.grep import grep_target
from nanotask.platform.target import active_worktree_target, workspace_path


class FsPack:
    name = "fs"
    version = "2.0.0"
    dependencies: tuple[str, ...] = ()

    def __init__(
        self, target: ExecutionTarget, *, read_only: bool = False,
        target_resolver: Callable[[str], ExecutionTarget] | None = None,
    ) -> None:
        self.target = target
        self.read_only = read_only
        self.target_resolver = target_resolver

    def _target(self, host: str, ctx: ToolContext | None) -> ExecutionTarget:
        if not host:
            return active_worktree_target(self.target, ctx)
        if self.target_resolver is None:
            raise ValueError(f"No target resolver configured for host {host!r}")
        return self.target_resolver(host)

    def register(self, registrar: PackRegistrar) -> None:
        self._register_read_tools(registrar)
        if not self.read_only:
            self._register_write_tools(registrar)

    def _register_read_tools(self, registrar: PackRegistrar) -> None:
        @tool(name="read", description="Read a text file with optional 1-based line offset and limit.", read_only=True, idempotent=True)
        async def read_file(path: str, offset: int = 1, limit: int = 200, host: str = "", ctx: ToolContext | None = None) -> str:
            raw = await self._target(host, ctx).read_bytes(path)
            lines = raw.decode("utf-8", errors="replace").splitlines()
            start = max(0, offset - 1)
            end = start + max(1, limit)
            selected = lines[start:end]
            rendered = "\n".join(f"{start + i + 1:6d}|{line}" for i, line in enumerate(selected))
            if end < len(lines):
                rendered += f"\n... ({len(lines) - end} more lines; total {len(lines)})"
            return rendered

        @tool(name="list_dir", description="List files and subdirectories in a workspace directory.", read_only=True, idempotent=True)
        async def list_dir(path: str = ".", host: str = "", ctx: ToolContext | None = None) -> str:
            entries = await self._target(host, ctx).list_dir(path)
            return "\n".join(
                f"{'d' if e.is_dir else 'f'} {e.size:>8d} {e.path}" for e in entries
            ) or "(empty directory)"

        @tool(name="glob", description="Find files matching a glob pattern inside the workspace; path overrides root.", read_only=True, idempotent=True)
        async def glob_files(pattern: str, root: str = ".", host: str = "", path: str = "", ctx: ToolContext | None = None) -> str:
            matches = await self._target(host, ctx).glob(pattern, root=path or root)
            return "\n".join(matches[:500]) or "(no matches)"

        @tool(name="grep", description="Search a regex in a file or directory inside the workspace; path overrides root.", read_only=True, idempotent=True)
        async def grep_files(
            pattern: str, glob_pattern: str = "*", max_matches: int = 100, root: str = ".",
            host: str = "", path: str = "", ctx: ToolContext | None = None,
        ) -> str:
            return await grep_target(self._target(host, ctx), pattern, glob_pattern, max_matches, root=path or root, cancel=ctx.cancel if ctx else None)

        @tool(name="view_image", description="View a PNG, JPEG, GIF, or WebP file up to 10 MiB, optionally on a configured host.", read_only=True)
        async def view_image(path: str, host: str = "", ctx: ToolContext | None = None) -> ToolResult:
            formats = {".png": "png", ".jpg": "jpeg", ".jpeg": "jpeg", ".gif": "gif", ".webp": "webp"}
            fmt = formats.get(PurePath(path).suffix.lower())
            if fmt is None:
                return ToolResult.error("Unsupported image extension", name="view_image")
            limit = 10 * 1024 * 1024
            target = self._target(host, ctx)
            raw = await target.read_bytes(path, max_bytes=limit + 1)
            if len(raw) > limit:
                return ToolResult.error("Image exceeds 10 MiB", name="view_image")
            signatures = {"png": (b"\x89PNG\r\n\x1a\n",), "jpeg": (b"\xff\xd8\xff",), "gif": (b"GIF87a", b"GIF89a"), "webp": (b"RIFF",)}
            if not raw.startswith(signatures[fmt]) or (fmt == "webp" and raw[8:12] != b"WEBP"):
                return ToolResult.error("Image header does not match its extension", name="view_image")
            summary = f"Image {path} on {target.name} ({len(raw)} bytes)"
            image = ImagePart(path=path, mime_type=f"image/{fmt}", summary=summary, data_b64=b64encode(raw).decode("ascii"))
            return ToolResult.ok(summary, name="view_image", parts=(image,))

        registrar.add_tool(view_image)
        registrar.add_tool(read_file)
        registrar.add_tool(list_dir)
        registrar.add_tool(glob_files)
        registrar.add_tool(grep_files)

    def _register_write_tools(self, registrar: PackRegistrar) -> None:
        @tool(name="write", description="Create or overwrite a UTF-8 text file in the workspace.")
        async def write_file(path: str, content: str, host: str = "", *, ctx: ToolContext) -> ToolResult:
            target = self._target(host, ctx)
            before = ""
            st = await target.stat(path)
            if st.exists and st.is_file:
                before = (await target.read_bytes(path)).decode("utf-8", errors="replace")
            await target.write_bytes(path, content.encode("utf-8"))
            path = workspace_path(target, path)
            diff = unified_diff(path, before, content)
            art = Artifact(kind="diff", title=f"write {path}", path=path, data={"diff": diff})
            ctx.emit_artifact(art)
            return ToolResult.ok(f"Wrote {len(content)} chars to {path}", call_id=ctx.call_id, name="write")

        @tool(name="edit", description="Replace an exact unique string in a file.")
        async def edit_file(
            path: str, old_string: str, new_string: str, replace_all: bool = False, host: str = "", ctx: ToolContext | None = None
        ) -> ToolResult:
            target = self._target(host, ctx)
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
            path = workspace_path(target, path)
            diff = unified_diff(path, before, after)
            if ctx is not None:
                ctx.emit_artifact(Artifact(kind="diff", title=f"edit {path}", path=path, data={"diff": diff}))
            return ToolResult.ok(f"Edited {path} ({count if replace_all else 1} replacement(s))", name="edit")

        @tool(
            name="apply_patch",
            description=(
                "Apply a Codex patch (*** Begin Patch / *** End Patch) with Add File, Update File, "
                "optional Move to, and Delete File sections."
            ),
        )
        async def patch_file(patch: str, host: str = "", ctx: ToolContext | None = None) -> ToolResult:
            return await apply_patch(self._target(host, ctx), patch, ctx)


        @tool(name="move", description="Move or rename a file within the workspace.")
        async def move_file(src: str, dst: str, host: str = "", ctx: ToolContext | None = None) -> str:
            await self._target(host, ctx).move_path(src, dst)
            return f"Moved {src} -> {dst}"

        @tool(name="delete", description="Delete a file or empty directory within the workspace.")
        async def delete_file(path: str, host: str = "", ctx: ToolContext | None = None) -> str:
            await self._target(host, ctx).delete_path(path)
            return f"Deleted {path}"

        registrar.add_tool(write_file)
        registrar.add_tool(edit_file)
        registrar.add_tool(patch_file)
        registrar.add_tool(move_file)
        registrar.add_tool(delete_file)
