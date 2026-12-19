"""Language-aware lint & type diagnostics runner (ruff, mypy, tsc) for self-iteration."""

from __future__ import annotations

import shutil
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from nanotask.core import ExecutionTarget
from nanotask.platform.target import LocalTarget


def _find_tool(name: str) -> list[str] | None:
    """Resolve a Python CLI tool via current interpreter first, falling back to PATH."""
    py = sys.executable
    if name in {"ruff", "mypy"}:
        found = shutil.which(name)
        if found:
            return [found]
        return [py, "-m", name]
    found = shutil.which(name)
    return [found] if found else None


async def run_diagnostics(
    target: ExecutionTarget,
    paths: Sequence[str] = (),
) -> dict[str, Any]:
    """Run fast static diagnostics (ruff/mypy for Python, tsc for TypeScript) on target paths."""
    py_paths: list[str] = []
    ts_paths: list[str] = []
    for raw in paths:
        clean = raw.strip()
        if not clean:
            continue
        if isinstance(target, LocalTarget):
            clean = str(target.sandbox.resolve(clean))
        suffix = Path(clean).suffix.casefold()
        if suffix in {".py", ".pyi"}:
            py_paths.append(clean)
        elif suffix in {".ts", ".tsx", ".js", ".jsx"}:
            ts_paths.append(clean)

    checks: list[dict[str, Any]] = []
    if py_paths or not paths:
        targets = py_paths or ["."]
        ruff_cmd = _find_tool("ruff")
        if ruff_cmd is not None:
            res = await target.exec_command([*ruff_cmd, "check", *targets], timeout=30.0)
            checks.append({
                "tool": "ruff",
                "ok": res.exit_code == 0,
                "exit_code": res.exit_code,
                "output": (res.stdout + ("\n" + res.stderr if res.stderr else "")).strip()[:4000],
            })
        if py_paths:
            mypy_cmd = _find_tool("mypy")
            if mypy_cmd is not None:
                res = await target.exec_command(
                    [*mypy_cmd, "--follow-imports=silent", *py_paths],
                    timeout=45.0,
                )
                checks.append({
                    "tool": "mypy",
                    "ok": res.exit_code == 0,
                    "exit_code": res.exit_code,
                    "output": (res.stdout + ("\n" + res.stderr if res.stderr else "")).strip()[:4000],
                })

    if ts_paths:
        # Check if a ui/tsconfig.json or root tsconfig.json exists
        ui_dir = Path(target.workspace) / "ui"
        tsc_cwd = "ui" if (ui_dir / "tsconfig.json").is_file() else "."
        res = await target.exec_command("npx tsc --noEmit", cwd=tsc_cwd, timeout=60.0)
        checks.append({
            "tool": "tsc",
            "ok": res.exit_code == 0,
            "exit_code": res.exit_code,
            "output": (res.stdout + ("\n" + res.stderr if res.stderr else "")).strip()[:4000],
        })

    all_ok = all(bool(c["ok"]) for c in checks) if checks else True
    return {"ok": all_ok, "paths": list(paths), "checks": checks}
