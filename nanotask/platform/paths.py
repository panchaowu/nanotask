"""Cross-platform application directories (Windows, macOS, Linux) with NANOTASK_HOME override."""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path
from string import ascii_uppercase


@dataclass(frozen=True, slots=True)
class AppPaths:
    home: Path
    data_dir: Path
    config_dir: Path
    cache_dir: Path
    artifacts_dir: Path
    logs_dir: Path

    def ensure_dirs(self) -> None:
        for directory in (
            self.home,
            self.data_dir,
            self.config_dir,
            self.cache_dir,
            self.artifacts_dir,
            self.logs_dir,
        ):
            directory.mkdir(parents=True, exist_ok=True)


def list_filesystem_roots() -> list[str]:
    """Return available drive roots on Windows, or the POSIX root."""
    if sys.platform != "win32":
        return ["/"]
    import ctypes
    from typing import Any

    # Query assigned drive letters without touching removable or network drives.
    kernel32: Any = ctypes.windll.kernel32
    mask = int(kernel32.GetLogicalDrives())
    return [f"{letter}:\\" for index, letter in enumerate(ascii_uppercase) if mask & (1 << index)]


def list_quick_dirs() -> list[dict[str, str]]:
    """Return shortcuts to common directories that exist under the user's home."""
    home = Path.home()
    candidates = [
        ("Home", home),
        ("Desktop", home / "Desktop"),
        ("Documents", home / "Documents"),
        ("Downloads", home / "Downloads"),
    ]
    return [{"label": label, "path": str(path)} for label, path in candidates if _is_directory(path)]


def _is_directory(path: Path) -> bool:
    try:
        return path.is_dir()
    except OSError:
        return False


def resolve_app_paths(override_home: str | Path | None = None) -> AppPaths:
    env_home = os.environ.get("NANOTASK_HOME", "").strip()
    if override_home is not None:
        base = Path(override_home).expanduser().resolve()
        return _from_single_root(base)
    if env_home:
        base = Path(env_home).expanduser().resolve()
        return _from_single_root(base)

    if sys.platform == "win32":
        local_app = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
        root = local_app / "nanotask"
        return _from_single_root(root)
    if sys.platform == "darwin":
        root = Path.home() / "Library" / "Application Support" / "nanotask"
        cache = Path.home() / "Library" / "Caches" / "nanotask"
        return AppPaths(
            home=root,
            data_dir=root / "data",
            config_dir=root / "config",
            cache_dir=cache,
            artifacts_dir=root / "artifacts",
            logs_dir=root / "logs",
        )

    xdg_data = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "nanotask"
    xdg_config = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "nanotask"
    xdg_cache = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "nanotask"
    return AppPaths(
        home=xdg_data,
        data_dir=xdg_data / "data",
        config_dir=xdg_config,
        cache_dir=xdg_cache,
        artifacts_dir=xdg_data / "artifacts",
        logs_dir=xdg_data / "logs",
    )


def _from_single_root(root: Path) -> AppPaths:
    return AppPaths(
        home=root,
        data_dir=root / "data",
        config_dir=root / "config",
        cache_dir=root / "cache",
        artifacts_dir=root / "artifacts",
        logs_dir=root / "logs",
    )
