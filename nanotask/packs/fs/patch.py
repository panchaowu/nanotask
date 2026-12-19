"""Context-aware unified diff applier for FsPack (inspired by Codex apply_patch)."""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass
from pathlib import PureWindowsPath
from typing import Literal


class PatchApplyError(ValueError):
    """Raised when a patch hunk cannot be uniquely and cleanly applied."""


@dataclass(frozen=True, slots=True)
class PatchHunk:
    old_lines: tuple[str, ...]
    new_lines: tuple[str, ...]
    anchor: str | None = None
    at_eof: bool = False
    old_start: int | None = None


@dataclass(frozen=True, slots=True)
class FilePatch:
    action: Literal["add", "delete", "update"]
    path: str
    destination: str | None = None
    content: str = ""
    hunks: tuple[PatchHunk, ...] = ()


def _workspace_path(value: str) -> str:
    path = value.replace("\\", "/")
    parts = [part for part in path.split("/") if part not in {"", "."}]
    if (
        not parts or path.startswith("/") or PureWindowsPath(path).drive
        or "\x00" in path or ":" in path or ".." in parts or any(p.casefold() == ".git" for p in parts)
    ):
        raise PatchApplyError(f"expected a workspace-relative file path, got {value!r}")
    return "/".join(parts)


def _parse_update(lines: list[str]) -> tuple[PatchHunk, ...]:
    hunks: list[PatchHunk] = []
    i = 0
    while i < len(lines):
        header = lines[i]
        anchor = header[3:] if header.startswith("@@ ") else None
        if header == "@@" or anchor is not None:
            i += 1
        elif hunks:
            raise PatchApplyError(f"expected a hunk header, got {header!r}")
        old: list[str] = []
        new: list[str] = []
        changed = False
        while i < len(lines) and lines[i][:1] in {" ", "-", "+"}:
            line = lines[i]
            if line[0] != "+":
                old.append(line[1:])
            if line[0] != "-":
                new.append(line[1:])
            changed |= line[0] != " "
            i += 1
        if not changed:
            raise PatchApplyError("update hunk must contain an addition or removal")
        at_eof = i < len(lines) and lines[i] == "*** End of File"
        if at_eof:
            i += 1
            if i != len(lines):
                raise PatchApplyError("End of File must follow the final hunk")
        hunks.append(PatchHunk(tuple(old), tuple(new), anchor, at_eof))
    return tuple(hunks)


def parse_codex_patch(patch_text: str) -> list[FilePatch]:
    """Parse a complete Codex patch before any filesystem access."""
    lines = patch_text.strip("\r\n").replace("\r\n", "\n").split("\n")
    if len(lines) < 3 or lines[0] != "*** Begin Patch" or lines[-1] != "*** End Patch":
        raise PatchApplyError("expected *** Begin Patch and *** End Patch around file operations")
    operations: list[FilePatch] = []
    i = 1
    while i < len(lines) - 1:
        header = re.fullmatch(r"\*\*\* (Add|Delete|Update) File: (.+)", lines[i])
        if header is None:
            raise PatchApplyError(f"expected a file operation, got {lines[i]!r}")
        path = _workspace_path(header[2])
        i += 1
        start = i
        while i < len(lines) - 1 and not lines[i].startswith(
            ("*** Add File:", "*** Delete File:", "*** Update File:")
        ):
            i += 1
        body = lines[start:i]
        if header[1] == "Add":
            if any(not line.startswith("+") for line in body):
                raise PatchApplyError(f"{path}: Add File lines must start with '+'")
            operations.append(FilePatch("add", path, content="".join(line[1:] + "\n" for line in body)))
        elif header[1] == "Delete":
            if body:
                raise PatchApplyError(f"{path}: unexpected content after Delete File")
            operations.append(FilePatch("delete", path))
        else:
            destination = None
            if body and body[0].startswith("*** Move to: "):
                destination = _workspace_path(body[0].removeprefix("*** Move to: "))
                body = body[1:]
            if not body and destination is None:
                raise PatchApplyError(f"{path}: Update File needs a hunk or Move to")
            operations.append(FilePatch("update", path, destination, hunks=_parse_update(body)))
    return operations


def parse_simple_hunks(patch_text: str) -> list[PatchHunk]:
    """Parse standard unified diff hunks (@@ ... @@ with ' ', '-', '+' lines)."""
    hunks: list[PatchHunk] = []
    old_buf: list[str] = []
    new_buf: list[str] = []
    in_hunk = False
    old_start: int | None = None

    for line in patch_text.splitlines():
        if line.startswith("@@"):
            if in_hunk and (old_buf or new_buf):
                hunks.append(PatchHunk(tuple(old_buf), tuple(new_buf), old_start=old_start))
                old_buf, new_buf = [], []
            position = re.match(r"@@ -(\d+)(?:,(\d+))? \+\d+(?:,\d+)? @@", line)
            old_start = None
            if position:
                old_start = int(position[1]) - (position[2] != "0")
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
        hunks.append(PatchHunk(tuple(old_buf), tuple(new_buf), old_start=old_start))
    if not hunks:
        raise PatchApplyError("patch contains no valid hunks")
    return hunks


def apply_hunks(original_text: str, patch_text: str) -> str:
    """Apply a legacy single-file unified diff."""
    return apply_file_hunks(original_text, tuple(parse_simple_hunks(patch_text)))


def apply_file_hunks(original_text: str, hunks: tuple[PatchHunk, ...], *, ordered: bool = False) -> str:
    if not hunks:
        return original_text
    trailing_nl = original_text.endswith("\n")
    eol = "\r\n" if "\r\n" in original_text and "\n" not in original_text.replace("\r\n", "") else "\n"
    lines = original_text.removesuffix(eol).split(eol) if original_text else []
    cursor = 0
    shift = 0

    for idx, hunk in enumerate(hunks, start=1):
        old = list(hunk.old_lines)
        new = list(hunk.new_lines)
        if hunk.anchor is not None:
            anchor = _match_position(lines, [hunk.anchor], range(cursor, len(lines)), None, idx)
            # The anchor can itself be the first context/removal line.
            cursor = anchor if old and old[0] == hunk.anchor else anchor + 1
        hint = hunk.old_start + shift if hunk.old_start is not None else None
        last = len(lines) - len(old)
        if hunk.at_eof:
            candidates = range(last, last + 1) if last >= cursor else range(0)
        elif not old:
            insertion = hint if hint is not None else (cursor if hunk.anchor is not None else last)
            candidates = range(insertion, insertion + 1) if cursor <= insertion <= last else range(0)
        else:
            candidates = range(cursor, last + 1)
        pos = _match_position(lines, old, candidates, hint, idx)
        lines[pos : pos + len(old)] = new
        shift += len(new) - len(old)
        if ordered:
            cursor = pos + len(new)

    result = eol.join(lines)
    if lines and (trailing_nl or not original_text):
        result += eol
    return result


def _match_position(lines: list[str], old: list[str], positions: range, hint: int | None, idx: int) -> int:
    if hint is not None and hint in positions and lines[hint : hint + len(old)] == old:
        return hint
    matches = [pos for pos in positions if lines[pos : pos + len(old)] == old]
    if not matches:
        trimmed = [line.rstrip() for line in old]
        matches = [
            pos for pos in positions if [line.rstrip() for line in lines[pos : pos + len(old)]] == trimmed
        ]
    if not matches:
        raise PatchApplyError(f"hunk #{idx} context not found in target file")
    if len(matches) > 1:
        raise PatchApplyError(f"hunk #{idx} matched {len(matches)} locations; provide more context")
    return matches[0]


def unified_diff(path: str, before: str | None, after: str | None, *, destination: str | None = None) -> str:
    old_name = f"a/{path}" if before is not None else "/dev/null"
    new_name = f"b/{destination or path}" if after is not None else "/dev/null"
    diff_lines = difflib.unified_diff(
        (before or "").splitlines(keepends=True),
        (after or "").splitlines(keepends=True),
        fromfile=old_name,
        tofile=new_name,
    )
    result = "".join(
        line if line.endswith("\n") else line + "\n\\ No newline at end of file\n"
        for line in diff_lines
    )
    if destination is not None:
        result = f"rename from {path}\nrename to {destination}\n" + result
    if not result and (before is None or after is None):
        result = f"--- {old_name}\n+++ {new_name}\n"
    return result
