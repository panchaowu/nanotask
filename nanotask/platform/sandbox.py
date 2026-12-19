"""Cross-platform path sandbox with step-by-step symlink validation and Windows guards."""

from __future__ import annotations

import os
from collections.abc import Sequence
from pathlib import Path

WINDOWS_RESERVED_NAMES = frozenset({
    "con", "prn", "aux", "nul",
    *(f"com{i}" for i in range(1, 10)),
    *(f"lpt{i}" for i in range(1, 10)),
})


class SandboxViolationError(PermissionError):
    """Raised whenever a path attempts to escape or violate workspace rules."""


class PathSandbox:
    """Fail-closed workspace path resolver protecting against symlink escapes and OS quirks."""

    def __init__(
        self,
        root: str | Path,
        *,
        allow_outside_read: bool = False,
        extra_read_roots: Sequence[str | Path] = (),
        protect_git_dir: bool = True,
        scope_prefix: Path | None = None,
    ) -> None:
        self.root = Path(root).resolve(strict=True)
        if not self.root.is_dir():
            raise NotADirectoryError(f"workspace root is not a directory: {self.root}")
        self.allow_outside_read = allow_outside_read
        self.extra_read_roots = tuple(Path(p).resolve(strict=False) for p in extra_read_roots)
        self.protect_git_dir = protect_git_dir
        self.scope_prefix = scope_prefix

    def normalize_path(self, path: str | Path) -> Path:
        raw = Path(path)
        if self.scope_prefix is not None and raw.is_relative_to(self.scope_prefix):
            return raw.relative_to(self.scope_prefix)
        return raw

    def resolve(
        self,
        path: str | Path = ".",
        *,
        write: bool = False,
        must_exist: bool = False,
    ) -> Path:
        raw_str = str(path)
        if "\x00" in raw_str:
            raise SandboxViolationError("path contains NUL byte")
        if os.name == "nt":
            self._check_windows_hazards(raw_str)

        raw = self.normalize_path(raw_str)
        candidate = raw if raw.is_absolute() else self.root / raw

        # Check every existing ancestor and target symlink before allowing writes.
        resolved = self._resolve_checked(candidate, must_exist=must_exist)
        inside = self._is_inside_root(resolved)
        in_extra_read = (not write) and self._is_inside_extra_read(resolved)
        if not inside and not in_extra_read and (write or not self.allow_outside_read):
            raise SandboxViolationError(f"path escapes workspace: {raw_str}")

        if write and self.protect_git_dir and inside:
            rel = resolved.relative_to(self.root)
            if any(part.casefold() == ".git" for part in rel.parts):
                raise SandboxViolationError("writes inside .git are forbidden")

        if write:
            self._check_no_escaping_symlink(candidate)

        return resolved

    def display_path(self, path: str | Path) -> str:
        resolved = Path(path).resolve()
        if self._is_inside_root(resolved):
            return resolved.relative_to(self.root).as_posix()
        return resolved.as_posix()

    def relative(self, path: str | Path) -> str:
        resolved = self.resolve(path)
        return resolved.relative_to(self.root).as_posix()

    def _resolve_checked(self, candidate: Path, *, must_exist: bool) -> Path:
        try:
            return candidate.resolve(strict=must_exist)
        except FileNotFoundError:
            raise
        except OSError as exc:
            raise SandboxViolationError(f"cannot resolve path: {candidate}") from exc

    def _is_inside_root(self, resolved: Path) -> bool:
        return self._is_under(resolved, self.root)

    def _is_inside_extra_read(self, resolved: Path) -> bool:
        return any(self._is_under(resolved, base) for base in self.extra_read_roots)

    @staticmethod
    def _is_under(resolved: Path, base: Path) -> bool:
        root_norm = os.path.normcase(str(base))
        path_norm = os.path.normcase(str(resolved))
        try:
            return os.path.commonpath([root_norm, path_norm]) == root_norm
        except ValueError:
            return False

    def _check_no_escaping_symlink(self, candidate: Path) -> None:
        # Walk parents from root down to candidate; if any existing component is a symlink,
        # its resolved realpath must stay inside root.
        to_check: list[Path] = [candidate]
        for parent in candidate.parents:
            to_check.append(parent)
            if os.path.normcase(str(parent)) == os.path.normcase(str(self.root)):
                break
        for node in to_check:
            if node.is_symlink():
                target = Path(os.path.realpath(node))
                if not self._is_inside_root(target):
                    raise SandboxViolationError(f"symlink escapes workspace: {node}")

    @staticmethod
    def _check_windows_hazards(raw_str: str) -> None:
        if raw_str.startswith("\\\\") or raw_str.startswith("//"):
            raise SandboxViolationError(f"UNC paths are forbidden: {raw_str}")
        for part in Path(raw_str).parts:
            stem = part.split(".")[0].casefold()
            if stem in WINDOWS_RESERVED_NAMES:
                raise SandboxViolationError(f"Windows reserved device name forbidden: {part}")
