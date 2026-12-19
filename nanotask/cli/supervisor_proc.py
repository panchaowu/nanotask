"""Immutable external watchdog supervisor for safe NanoTask self-iteration hot-reload & auto-rollback."""

from __future__ import annotations

import contextlib
import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from nanotask.packs.selfdev import LAST_KNOWN_GOOD_REF

RELOAD_EXIT_CODE = 75


def _git_rev(repo_root: Path, ref: str) -> str:
    res = subprocess.run(
        ["git", "rev-parse", "--verify", ref],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=False,
    )
    return res.stdout.strip() if res.returncode == 0 else ""


def _record_last_known_good(repo_root: Path) -> str:
    sha = _git_rev(repo_root, "HEAD")
    if sha:
        subprocess.run(
            ["git", "update-ref", LAST_KNOWN_GOOD_REF, sha],
            cwd=repo_root,
            capture_output=True,
            check=False,
        )
    return sha


def _rollback_to_last_known_good(repo_root: Path) -> bool:
    sha = _git_rev(repo_root, LAST_KNOWN_GOOD_REF)
    if not sha:
        return False
    res = subprocess.run(
        ["git", "reset", "--hard", sha],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=False,
    )
    return res.returncode == 0


def _wait_healthy(port: int, proc: subprocess.Popen[bytes], *, timeout: float = 15.0) -> bool:
    url = f"http://127.0.0.1:{port}/api/health"
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            return False
        try:
            with urllib.request.urlopen(url, timeout=1.5) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
                if data.get("status") == "ok":
                    return True
        except Exception:
            pass
        time.sleep(0.35)
    return False


def run_supervised_ui(
    child_args: list[str],
    *,
    port: int,
    repo_root: Path,
    health_timeout: float = 15.0,
) -> int:
    """Supervise `nanotask ui`, hot-reloading on exit code 75 and rolling back automatically on failed boot."""
    resolved_root = repo_root.resolve()
    env = {**os.environ, "NANOTASK_SUPERVISED": "1"}
    is_reload_boot = False

    while True:
        cmd = [sys.executable, "-m", "nanotask", "ui", *child_args]
        proc = subprocess.Popen(cmd, cwd=str(resolved_root), env=env)
        healthy = _wait_healthy(port, proc, timeout=health_timeout)

        if healthy:
            _record_last_known_good(resolved_root)
            is_reload_boot = False
        elif is_reload_boot:
            # Candidate version failed to boot after hot-reload -> auto-rollback immediately!
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=3.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
            print(
                f"[nanotask-supervisor] New build failed health check on port {port}; "
                f"rolling back to {LAST_KNOWN_GOOD_REF}...",
                flush=True,
            )
            if _rollback_to_last_known_good(resolved_root):
                is_reload_boot = False
                continue
            return 1

        try:
            rc = proc.wait()
        except KeyboardInterrupt:
            proc.terminate()
            with contextlib.suppress(Exception):
                proc.wait(timeout=3.0)
            return 0

        if rc == RELOAD_EXIT_CODE:
            print(
                f"[nanotask-supervisor] Graceful reload requested (exit {RELOAD_EXIT_CODE}); "
                "restarting NanoTask...",
                flush=True,
            )
            is_reload_boot = True
            time.sleep(0.4)
            continue

        return rc
