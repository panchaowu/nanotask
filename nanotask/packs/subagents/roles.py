"""Subagent role capability definitions and non-overlapping write-scope locking."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import PurePosixPath


@dataclass(frozen=True, slots=True)
class SubagentRole:
    name: str
    description: str
    can_write: bool
    allowed_tool_tags: frozenset[str] = frozenset()


DEFAULT_ROLES: dict[str, SubagentRole] = {
    "worker": SubagentRole(
        name="worker",
        description="Reads, edits files, and runs commands inside its assigned write scope.",
        can_write=True,
    ),
    "explore": SubagentRole(
        name="explore",
        description="Read-only codebase exploration and information gathering.",
        can_write=False,
    ),
    "reviewer": SubagentRole(
        name="reviewer",
        description="Read-only code review, audit, and defect finding.",
        can_write=False,
    ),
    "test_runner": SubagentRole(
        name="test_runner",
        description="Read-only inspection and test execution without mutating source files.",
        can_write=False,
    ),
}


def normalize_write_scope(scope: str) -> str:
    """Validate and normalize a subagent write scope to a clean relative path (rejecting prose)."""
    cleaned = scope.strip().replace("\\", "/")
    if not cleaned:
        return "."
    if any(ch in cleaned for ch in (";", ",", "\n", "\r", "\x00")) or len(cleaned.split()) > 2:
        raise RuntimeError(
            f"Invalid write scope '{scope}': pass a single relative directory or file path "
            "(e.g. 'ui/src' or 'nanotask/server'), not a prose description."
        )
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    cleaned = cleaned.strip("/") or "."
    parts = PurePosixPath(cleaned).parts
    if ".." in parts:
        raise RuntimeError(f"Invalid write scope '{scope}': '..' traversal is not allowed.")
    return str(PurePosixPath(cleaned))


def scopes_overlap(scope_a: str, scope_b: str) -> bool:
    a = PurePosixPath(normalize_write_scope(scope_a))
    b = PurePosixPath(normalize_write_scope(scope_b))
    if str(a) == "." or str(b) == ".":
        return True
    return a == b or a in b.parents or b in a.parents


class WriteScopeRegistry:
    """Prevents concurrent worker subagents under the same root run from holding overlapping scopes."""

    def __init__(self) -> None:
        self._held: dict[str, dict[str, str]] = {}

    def acquire(self, root_run_id: str, child_run_id: str, scope: str) -> None:
        norm = normalize_write_scope(scope)
        active = self._held.setdefault(root_run_id, {})
        for other_id, other_scope in active.items():
            if scopes_overlap(norm, other_scope):
                raise RuntimeError(
                    f"write scope '{norm}' overlaps active worker {other_id} holding '{other_scope}'"
                )
        active[child_run_id] = norm

    def release(self, root_run_id: str, child_run_id: str) -> None:
        active = self._held.get(root_run_id)
        if active is not None:
            active.pop(child_run_id, None)
            if not active:
                self._held.pop(root_run_id, None)
