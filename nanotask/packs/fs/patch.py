"""Context-aware unified diff applier for FsPack (inspired by Codex apply_patch)."""

from __future__ import annotations

import difflib
from dataclasses import dataclass


class PatchApplyError(ValueError):
    """Raised when a patch hunk cannot be uniquely and cleanly applied."""


@dataclass(frozen=True, slots=True)
class PatchHunk:
    old_lines: tuple[str, ...]
    new_lines: tuple[str, ...]


def parse_simple_hunks(patch_text: str) -> list[PatchHunk]:
    """Parse standard unified diff hunks (@@ ... @@ with ' ', '-', '+' lines)."""
    hunks: list[PatchHunk] = []
    old_buf: list[str] = []
    new_buf: list[str] = []
    in_hunk = False

    for line in patch_text.splitlines():
        if line.startswith("@@"):
            if in_hunk and (old_buf or new_buf):
                hunks.append(PatchHunk(tuple(old_buf), tuple(new_buf)))
                old_buf, new_buf = [], []
            in_hunk = True
            continue
        if not in_hunk:
            if line.startswith(("--- ", "+++ ", "diff ", "index ")):
                continue
            if line.startswith((" ", "-", "+")):
                in_hunk = True
            else:
                continue
        if line.startswith("-"):
            old_buf.append(line[1:])
        elif line.startswith("+"):
            new_buf.append(line[1:])
        elif line.startswith(" "):
            old_buf.append(line[1:])
            new_buf.append(line[1:])
        elif line.startswith("\\"):
            continue

    if in_hunk and (old_buf or new_buf):
        hunks.append(PatchHunk(tuple(old_buf), tuple(new_buf)))
    if not hunks:
        raise PatchApplyError("patch contains no valid hunks")
    return hunks


def apply_hunks(original_text: str, patch_text: str) -> str:
    """Apply parsed hunks sequentially with exact context matching; fail-closed on ambiguity."""
    hunks = parse_simple_hunks(patch_text)
    trailing_nl = original_text.endswith("\n")
    lines = original_text.splitlines()

    for idx, hunk in enumerate(hunks, start=1):
        old = list(hunk.old_lines)
        new = list(hunk.new_lines)
        if not old:
            lines.extend(new)
            continue
        matches = [
            pos
            for pos in range(0, len(lines) - len(old) + 1)
            if lines[pos : pos + len(old)] == old
        ]
        if not matches:
            # Retry with stripped trailing whitespace tolerance (common in LLM-generated patches)
            matches = [
                pos
                for pos in range(0, len(lines) - len(old) + 1)
                if [x.rstrip() for x in lines[pos : pos + len(old)]] == [y.rstrip() for y in old]
            ]
        if not matches:
            raise PatchApplyError(f"hunk #{idx} context not found in target file")
        if len(matches) > 1:
            raise PatchApplyError(f"hunk #{idx} matched {len(matches)} locations; provide more context")
        pos = matches[0]
        lines[pos : pos + len(old)] = new

    result = "\n".join(lines)
    if trailing_nl or (original_text == "" and lines):
        result += "\n"
    return result


def unified_diff(path: str, before: str, after: str) -> str:
    diff_lines = difflib.unified_diff(
        before.splitlines(keepends=True),
        after.splitlines(keepends=True),
        fromfile=f"a/{path}",
        tofile=f"b/{path}",
    )
    return "".join(diff_lines)
