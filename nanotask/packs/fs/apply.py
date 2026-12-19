"""Preflight and execute filesystem patch operations."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import PurePosixPath

from nanotask.core import Artifact, ExecutionTarget, TextPart, ToolContext, ToolResult
from nanotask.packs.fs.patch import (
    FilePatch,
    PatchApplyError,
    apply_file_hunks,
    apply_hunks,
    parse_codex_patch,
    unified_diff,
)


@dataclass(frozen=True, slots=True)
class _Change:
    path: str
    before: str | None
    after: str | None
    destination: str | None = None

    def artifact(self) -> Artifact:
        path = self.destination or self.path
        action = "move" if self.destination else "add" if self.before is None else "delete" if self.after is None else "update"
        diff = unified_diff(self.path, self.before, self.after, destination=self.destination)
        data = {"diff": diff, "operation": action}
        if self.destination is not None:
            data["old_path"] = self.path
        return Artifact(kind="diff", title=f"{action} {path}", path=path, data=data)

    async def apply(self, target: ExecutionTarget) -> None:
        if self.after is None:
            await target.delete_path(self.path)
        elif self.destination and self.before == self.after:
            await target.move_path(self.path, self.destination)
        else:
            await target.write_bytes(self.destination or self.path, self.after.encode("utf-8"))
            if self.destination:
                await target.delete_path(self.path)


async def _check_path(target: ExecutionTarget, path: str, seen: set[PurePosixPath]) -> None:
    canonical = PurePosixPath(await target.validate_write_path(path))
    if canonical in seen or any(p in seen for p in canonical.parents) or any(
        canonical in p.parents for p in seen
    ):
        raise PatchApplyError(f"conflicting patch paths at {path}")
    seen.add(canonical)


async def _read_file(target: ExecutionTarget, path: str) -> str | None:
    stat = await target.stat(path)
    if not stat.exists:
        return None
    if not stat.is_file:
        raise PatchApplyError(f"not a regular file: {path}")
    return (await target.read_bytes(path)).decode("utf-8")


async def _preflight(target: ExecutionTarget, operations: list[FilePatch]) -> list[_Change]:
    changes: list[_Change] = []
    seen: set[PurePosixPath] = set()
    for op in operations:
        await _check_path(target, op.path, seen)
        if op.action == "add":
            if (await target.stat(op.path)).exists:
                raise PatchApplyError(f"file already exists: {op.path}")
            changes.append(_Change(op.path, None, op.content))
            continue
        before = await _read_file(target, op.path)
        if before is None:
            raise PatchApplyError(f"file does not exist: {op.path}")
        if op.action == "delete":
            changes.append(_Change(op.path, before, None))
            continue
        if op.destination is not None:
            await _check_path(target, op.destination, seen)
            if (await target.stat(op.destination)).exists:
                raise PatchApplyError(f"move destination already exists: {op.destination}")
        try:
            after = apply_file_hunks(before, op.hunks, ordered=True)
        except PatchApplyError as exc:
            raise PatchApplyError(f"{op.path}: {exc}") from exc
        changes.append(_Change(op.path, before, after, op.destination))
    return changes


async def apply_patch(target: ExecutionTarget, path: str, patch: str, ctx: ToolContext | None) -> ToolResult:
    """Apply a Codex envelope or a legacy (path, unified diff) without preflight writes."""
    name = "apply_patch"
    call_id = ctx.call_id if ctx else ""
    if not isinstance(patch, str) or not isinstance(path, str):
        return ToolResult.error("path and patch must be strings", call_id=call_id, name=name)
    codex = patch.lstrip().startswith("*** Begin Patch")
    try:
        if codex:
            if path:
                raise PatchApplyError("omit path for a Codex patch; file paths are in the patch")
            changes = await _preflight(target, parse_codex_patch(patch))
        else:
            if not path:
                raise PatchApplyError("pass a Codex patch, or supply path with a legacy unified diff")
            await target.validate_write_path(path)
            before = await _read_file(target, path)
            changes = [_Change(path, before, apply_hunks(before or "", patch))]
        # Validate UTF-8 encodability and prepare diffs before the first write.
        artifacts = []
        for change in changes:
            if change.after is not None:
                change.after.encode("utf-8")
            artifacts.append(change.artifact())
    except (ValueError, OSError) as exc:
        return ToolResult.error(f"Patch preflight failed: {exc}", call_id=call_id, name=name)

    applied: list[Artifact] = []
    for change, artifact in zip(changes, artifacts, strict=True):
        if ctx is not None:
            ctx.cancel.raise_if_cancelled()
        try:
            await change.apply(target)
        except OSError as exc:
            return ToolResult(
                call_id=call_id, name=name, is_error=True, artifacts=tuple(applied),
                parts=(TextPart(f"Patch write failed at {change.path}: {exc}. The patch may be partially applied."),),
            )
        applied.append(artifact)
    summary = f"Patched {path} cleanly" if not codex else f"Applied patch to {len(changes)} file(s):\n" + "\n".join(
        artifact.title for artifact in applied
    )
    return ToolResult.ok(summary, call_id=call_id, name=name, artifacts=tuple(applied))
