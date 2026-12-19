"""Universal isolated Git worktree manager with multi-stack verification, restart recovery, and opt-in NanoTask Canary self-dev gates."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import re
import shutil
import subprocess
import sys
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from nanotask.core import new_id, utc_now_iso
from nanotask.platform import pick_free_loopback_port, run_command, spawn_managed_process

_SLUG_RE = re.compile(r"[^a-zA-Z0-9._-]+")
LAST_KNOWN_GOOD_REF = "refs/nanotask/last-known-good"


@dataclass(slots=True)
class SelfDevWorktree:
    worktree_id: str
    branch: str
    path: Path
    base_ref: str
    created_at: str = field(default_factory=utc_now_iso)
    verified_fingerprint: str = ""
    last_verify_ok: bool = False
    last_verify_summary: list[dict[str, Any]] = field(default_factory=list)

    def snapshot(self) -> dict[str, Any]:
        return {
            "worktree_id": self.worktree_id,
            "branch": self.branch,
            "path": str(self.path),
            "base_ref": self.base_ref,
            "created_at": self.created_at,
            "verified": self.last_verify_ok,
            "checks": self.last_verify_summary,
        }


class SelfDevManager:
    """Universal Git worktree manager (auto-recovers across restarts; supports .nanotask/verify.json & opt-in NanoTask Canary)."""

    def __init__(self, repo_root: str | Path) -> None:
        self.repo_root = Path(repo_root).resolve()
        self.worktrees_root = self.repo_root / ".nanotask" / "worktrees"
        self._worktrees: dict[str, SelfDevWorktree] = {}
        self._recover_existing_worktrees()

    def _recover_existing_worktrees(self) -> None:
        """Scan `git worktree list --porcelain` on startup so unmerged `.nanotask/worktrees/*` survive restarts."""
        if not (self.repo_root / ".git").exists():
            return
        try:
            res = subprocess.run(
                ["git", "worktree", "list", "--porcelain"],
                cwd=self.repo_root,
                capture_output=True,
                text=True,
                timeout=5.0,
                check=False,
            )
        except Exception:
            return
        if res.returncode != 0:
            return
        wt_root_resolved = self.worktrees_root.resolve()
        cur_path: Path | None = None
        cur_branch = ""
        for raw_line in [*res.stdout.splitlines(), ""]:
            line = raw_line.strip()
            if not line:
                if cur_path is not None and cur_path.is_dir():
                    try:
                        cur_path.resolve().relative_to(wt_root_resolved)
                        wid = f"wt_{cur_path.name[-6:]}" if len(cur_path.name) >= 6 else new_id("wt")
                        self._worktrees[wid] = SelfDevWorktree(
                            worktree_id=wid,
                            branch=cur_branch or cur_path.name,
                            path=cur_path,
                            base_ref="HEAD",
                        )
                    except ValueError:
                        pass
                cur_path = None
                cur_branch = ""
                continue
            if line.startswith("worktree "):
                cur_path = Path(line.removeprefix("worktree ").strip())
            elif line.startswith("branch refs/heads/"):
                cur_branch = line.removeprefix("branch refs/heads/").strip()

    async def start(self, name: str, *, base_ref: str = "HEAD") -> SelfDevWorktree:
        """Create a clean isolated Git worktree and branch."""
        check = await run_command(
            ["git", "rev-parse", "--is-inside-work-tree"],
            cwd=self.repo_root,
            timeout=10.0,
        )
        if check.exit_code != 0 or check.stdout.strip().lower() != "true":
            raise RuntimeError(f"Workspace '{self.repo_root}' is not a Git repository")

        wid = new_id("wt")
        slug = _SLUG_RE.sub("-", name.strip()).strip("-")[:32] or "change"
        branch = f"worktree/{slug}-{wid[-6:]}"
        wt_path = self.worktrees_root / f"{slug}-{wid[-6:]}"
        self.worktrees_root.mkdir(parents=True, exist_ok=True)

        res = await run_command(
            ["git", "worktree", "add", "-b", branch, str(wt_path), base_ref],
            cwd=self.repo_root,
            timeout=30.0,
        )
        if res.exit_code != 0:
            raise RuntimeError(f"git worktree add failed: {res.stderr.strip()}")

        entry = SelfDevWorktree(
            worktree_id=wid,
            branch=branch,
            path=wt_path,
            base_ref=base_ref,
        )
        self._worktrees[wid] = entry
        return entry

    def list_worktrees(self) -> list[dict[str, Any]]:
        return [wt.snapshot() for wt in self._worktrees.values() if wt.path.exists()]

    def require_worktree(self, worktree_id: str) -> SelfDevWorktree:
        wt = self._worktrees.get(worktree_id)
        if wt is None or not wt.path.is_dir():
            raise KeyError(f"unknown or missing worktree_id: {worktree_id}")
        return wt

    async def _compute_fingerprint(self, wt: SelfDevWorktree) -> str:
        st = await run_command(["git", "status", "--porcelain"], cwd=wt.path, timeout=10.0)
        head = await run_command(["git", "rev-parse", "HEAD"], cwd=wt.path, timeout=10.0)
        diff = await run_command(["git", "diff"], cwd=wt.path, timeout=15.0)
        h = hashlib.sha256()
        h.update(head.stdout.encode("utf-8", errors="ignore"))
        h.update(st.stdout.encode("utf-8", errors="ignore"))
        h.update(diff.stdout.encode("utf-8", errors="ignore"))
        return h.hexdigest()

    async def diff(self, worktree_id: str) -> dict[str, Any]:
        wt = self.require_worktree(worktree_id)
        st = await run_command(["git", "status", "--short"], cwd=wt.path, timeout=10.0)
        stat = await run_command(["git", "diff", "--stat", wt.base_ref], cwd=wt.path, timeout=15.0)
        patch = await run_command(["git", "diff", wt.base_ref], cwd=wt.path, timeout=20.0)
        return {
            "worktree_id": wt.worktree_id,
            "branch": wt.branch,
            "path": str(wt.path),
            "status": st.stdout.strip(),
            "stat": stat.stdout.strip(),
            "diff": patch.stdout[:24_000],
            "verified": wt.last_verify_ok,
        }

    async def verify(
        self,
        worktree_id: str,
        *,
        verify_cmd: str = "",
        self_dev_mode: bool = False,
        run_canary: bool = True,
        run_ui: bool | None = None,
    ) -> dict[str, Any]:
        """Run project verification gate (custom verify.json / verify_cmd / auto-detected stack + optional NanoTask self-dev Canary)."""
        wt = self.require_worktree(worktree_id)
        checks: list[dict[str, Any]] = []

        custom_checks = _load_custom_verify_checks(wt.path)
        if verify_cmd.strip():
            res = await run_command(verify_cmd.strip(), cwd=wt.path, timeout=180.0)
            checks.append(_check_dict("verify_cmd", res.exit_code, res.stdout, res.stderr))
        elif custom_checks:
            for name, cmd, cwd_rel in custom_checks:
                cwd_path = (wt.path / cwd_rel).resolve() if cwd_rel else wt.path
                res = await run_command(cmd, cwd=cwd_path, timeout=180.0)
                checks.append(_check_dict(name, res.exit_code, res.stdout, res.stderr))
        else:
            checks.extend(await self._run_autodetected_checks(wt.path))

        if self_dev_mode:
            checks.extend(
                await self._run_nanotask_selfdev_checks(wt, run_canary=run_canary, run_ui=run_ui)
            )

        all_ok = all(bool(c["ok"]) for c in checks) if checks else True
        wt.last_verify_ok = all_ok
        wt.last_verify_summary = checks
        wt.verified_fingerprint = await self._compute_fingerprint(wt) if all_ok else ""
        return {
            "worktree_id": wt.worktree_id,
            "ok": all_ok,
            "self_dev_mode": self_dev_mode,
            "checks": checks,
        }

    async def _run_autodetected_checks(self, wt_path: Path) -> list[dict[str, Any]]:
        """Auto-detect common project test suites (Python, Rust, Go, Node)."""
        checks: list[dict[str, Any]] = []
        py = sys.executable
        if (wt_path / "tests").is_dir() or (wt_path / "pyproject.toml").is_file():
            r_test = await run_command([py, "-m", "pytest", "-q"], cwd=wt_path, timeout=180.0)
            checks.append(_check_dict("pytest", r_test.exit_code, r_test.stdout, r_test.stderr))
            has_ruff_cfg = (wt_path / "ruff.toml").is_file() or (
                (wt_path / "pyproject.toml").is_file()
                and "[tool.ruff" in (wt_path / "pyproject.toml").read_text(encoding="utf-8", errors="ignore")
            )
            if has_ruff_cfg:
                ruff_cmd = (
                    [py, "-m", "ruff", "check", "nanotask", "tests"]
                    if (wt_path / "nanotask").is_dir()
                    else [py, "-m", "ruff", "check", "."]
                )
                r_ruff = await run_command(ruff_cmd, cwd=wt_path, timeout=60.0)
                checks.append(_check_dict("ruff", r_ruff.exit_code, r_ruff.stdout, r_ruff.stderr))
        if (wt_path / "Cargo.toml").is_file() and shutil.which("cargo"):
            r_cargo = await run_command(["cargo", "test"], cwd=wt_path, timeout=180.0)
            checks.append(_check_dict("cargo_test", r_cargo.exit_code, r_cargo.stdout, r_cargo.stderr))
        if (wt_path / "go.mod").is_file() and shutil.which("go"):
            r_go = await run_command(["go", "test", "./..."], cwd=wt_path, timeout=180.0)
            checks.append(_check_dict("go_test", r_go.exit_code, r_go.stdout, r_go.stderr))
        if (wt_path / "package.json").is_file() and shutil.which("npm"):
            r_npm = await run_command("npm test -- --run", cwd=wt_path, timeout=180.0)
            checks.append(_check_dict("npm_test", r_npm.exit_code, r_npm.stdout, r_npm.stderr))
        return checks

    async def _run_nanotask_selfdev_checks(
        self, wt: SelfDevWorktree, *, run_canary: bool, run_ui: bool | None
    ) -> list[dict[str, Any]]:
        """NanoTask-specific self-iteration gates: Windows+Linux mypy, codegen, UI build, and Canary boot."""
        checks: list[dict[str, Any]] = []
        py = sys.executable

        mypy_exe = shutil.which("mypy")
        if mypy_exe and (wt.path / "nanotask").is_dir():
            r_mypy = await run_command([mypy_exe, "nanotask"], cwd=wt.path, timeout=90.0)
            checks.append(_check_dict("mypy", r_mypy.exit_code, r_mypy.stdout, r_mypy.stderr))
            r_mypy_lnx = await run_command(
                [mypy_exe, "--platform", "linux", "nanotask"], cwd=wt.path, timeout=90.0
            )
            checks.append(
                _check_dict("mypy_linux", r_mypy_lnx.exit_code, r_mypy_lnx.stdout, r_mypy_lnx.stderr)
            )

        if (wt.path / "ui" / "src" / "generated" / "protocol.ts").is_file():
            r_gen = await run_command(
                [py, "-m", "nanotask", "codegen", "--out", "ui/src/generated/protocol.ts", "--check"],
                cwd=wt.path,
                timeout=30.0,
            )
            checks.append(_check_dict("codegen", r_gen.exit_code, r_gen.stdout, r_gen.stderr))

        should_run_ui = run_ui
        if should_run_ui is None and (wt.path / "ui" / "package.json").is_file():
            changed = await run_command(
                ["git", "status", "--porcelain", "ui/"], cwd=wt.path, timeout=10.0
            )
            committed = await run_command(
                ["git", "diff", "--name-only", wt.base_ref, "--", "ui/"], cwd=wt.path, timeout=10.0
            )
            should_run_ui = bool(changed.stdout.strip() or committed.stdout.strip())
        if should_run_ui and (wt.path / "ui" / "package.json").is_file():
            ui_cwd = wt.path / "ui"
            if not (ui_cwd / "node_modules").exists() and (self.repo_root / "ui" / "node_modules").exists():
                with contextlib.suppress(OSError):
                    (ui_cwd / "node_modules").symlink_to(
                        self.repo_root / "ui" / "node_modules", target_is_directory=True
                    )
            r_ui = await run_command(
                "npm run typecheck && npm test -- --run && npm run build",
                cwd=ui_cwd,
                timeout=180.0,
            )
            checks.append(_check_dict("ui_build", r_ui.exit_code, r_ui.stdout, r_ui.stderr))

        if run_canary and (wt.path / "nanotask" / "server" / "app.py").is_file():
            checks.append(await self._run_canary_boot(wt.path))

        return checks

    async def _run_canary_boot(self, wt_path: Path) -> dict[str, Any]:
        """Launch candidate NanoTask server on an ephemeral loopback port and verify /api/health."""
        port = pick_free_loopback_port()
        canary_db = wt_path / ".nanotask" / f"canary-{port}.db"
        canary_db.parent.mkdir(parents=True, exist_ok=True)
        managed = await spawn_managed_process(
            [
                sys.executable,
                "-m",
                "nanotask",
                "ui",
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
                "--db",
                str(canary_db),
            ],
            cwd=wt_path,
            env={"PYTHONPATH": str(wt_path)},
        )
        try:
            url = f"http://127.0.0.1:{port}/api/health"
            last_err = ""
            for _ in range(30):
                if managed.process.returncode is not None:
                    err_out = ""
                    if managed.process.stderr is not None:
                        with contextlib.suppress(Exception):
                            raw = await asyncio.wait_for(managed.process.stderr.read(2048), timeout=0.5)
                            err_out = raw.decode("utf-8", errors="replace")
                    return {
                        "name": "canary_boot",
                        "ok": False,
                        "exit_code": managed.process.returncode,
                        "output": f"Canary exited early: {err_out.strip()}",
                    }
                try:
                    body = await asyncio.to_thread(_http_get_text, url, 1.5)
                    parsed = json.loads(body)
                    if parsed.get("status") == "ok":
                        state_body = await asyncio.to_thread(
                            _http_get_text, f"http://127.0.0.1:{port}/api/debug/ui-state", 2.0
                        )
                        state_data = json.loads(state_body)
                        if "authoritative" in state_data:
                            return {
                                "name": "canary_boot",
                                "ok": True,
                                "exit_code": 0,
                                "output": f"Canary healthy on 127.0.0.1:{port} (seq={parsed.get('seq')})",
                            }
                except Exception as exc:
                    last_err = str(exc)
                await asyncio.sleep(0.3)
            return {
                "name": "canary_boot",
                "ok": False,
                "exit_code": -1,
                "output": f"Canary did not become healthy within timeout: {last_err}",
            }
        finally:
            await managed.terminate_tree()
            canary_db.unlink(missing_ok=True)

    async def apply(self, worktree_id: str, *, commit_message: str = "") -> dict[str, Any]:
        """Record last-known-good rollback ref, commit worktree, merge into main repo, and clean up."""
        wt = self.require_worktree(worktree_id)
        if not wt.last_verify_ok or not wt.verified_fingerprint:
            raise RuntimeError(
                f"Refusing to apply unverified worktree '{worktree_id}'. Run worktree(action='verify') first."
            )
        cur_fp = await self._compute_fingerprint(wt)
        if cur_fp != wt.verified_fingerprint:
            raise RuntimeError(
                f"Worktree '{worktree_id}' was modified after verify. Re-run worktree(action='verify') before apply."
            )

        st = await run_command(["git", "status", "--porcelain"], cwd=wt.path, timeout=10.0)
        if st.stdout.strip():
            add = await run_command(["git", "add", "-A"], cwd=wt.path, timeout=15.0)
            if add.exit_code != 0:
                raise RuntimeError(f"git add failed in worktree: {add.stderr.strip()}")
            msg = commit_message.strip() or f"feat(worktree): apply verified changes from {wt.branch}"
            cmt = await run_command(["git", "commit", "-m", msg], cwd=wt.path, timeout=15.0)
            if cmt.exit_code != 0:
                raise RuntimeError(f"git commit failed in worktree: {cmt.stderr.strip()}")

        cur_head = await run_command(["git", "rev-parse", "HEAD"], cwd=self.repo_root, timeout=10.0)
        if cur_head.exit_code != 0:
            raise RuntimeError(f"cannot read current HEAD: {cur_head.stderr.strip()}")
        prev_sha = cur_head.stdout.strip()
        await run_command(
            ["git", "update-ref", LAST_KNOWN_GOOD_REF, prev_sha],
            cwd=self.repo_root,
            timeout=10.0,
        )

        merge = await run_command(
            ["git", "merge", "--no-edit", wt.branch],
            cwd=self.repo_root,
            timeout=30.0,
        )
        if merge.exit_code != 0:
            await run_command(["git", "merge", "--abort"], cwd=self.repo_root, timeout=10.0)
            raise RuntimeError(f"git merge failed (aborted safely): {merge.stderr.strip()}")

        new_head = (
            await run_command(["git", "rev-parse", "HEAD"], cwd=self.repo_root, timeout=10.0)
        ).stdout.strip()

        wt_dist = wt.path / "ui" / "dist"
        main_dist = self.repo_root / "ui" / "dist"
        if wt_dist.is_dir() and (wt_dist / "index.html").is_file():
            if main_dist.exists():
                shutil.rmtree(main_dist, ignore_errors=True)
            shutil.copytree(wt_dist, main_dist)

        await self.discard(worktree_id)
        return {
            "ok": True,
            "previous_head": prev_sha,
            "rollback_ref": LAST_KNOWN_GOOD_REF,
            "new_head": new_head,
            "merged_branch": wt.branch,
        }

    async def discard(self, worktree_id: str) -> dict[str, Any]:
        wt = self._worktrees.pop(worktree_id, None)
        if wt is None:
            return {"ok": False, "error": f"unknown worktree_id: {worktree_id}"}
        if wt.path.exists():
            linked_nm = wt.path / "ui" / "node_modules"
            if linked_nm.is_symlink():
                with contextlib.suppress(OSError):
                    linked_nm.unlink()
            await run_command(
                ["git", "worktree", "remove", "--force", str(wt.path)],
                cwd=self.repo_root,
                timeout=20.0,
            )
            if wt.path.exists():
                shutil.rmtree(wt.path, ignore_errors=True)
        await run_command(["git", "branch", "-D", wt.branch], cwd=self.repo_root, timeout=10.0)
        return {"ok": True, "worktree_id": worktree_id, "removed_branch": wt.branch}


def _load_custom_verify_checks(wt_path: Path) -> list[tuple[str, str, str]]:
    """Load optional `.nanotask/verify.json` check commands: `{"checks": [{"name": ..., "cmd": ..., "cwd": ...}]}`."""
    cfg_path = wt_path / ".nanotask" / "verify.json"
    if not cfg_path.is_file():
        return []
    try:
        raw = json.loads(cfg_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    raw_checks = raw.get("checks") if isinstance(raw, dict) else None
    if not isinstance(raw_checks, list):
        return []
    parsed: list[tuple[str, str, str]] = []
    for idx, item in enumerate(raw_checks, start=1):
        if isinstance(item, dict) and isinstance(item.get("cmd"), str) and item["cmd"].strip():
            name = str(item.get("name") or f"check_{idx}")
            cwd_rel = str(item.get("cwd") or "").strip()
            parsed.append((name, item["cmd"].strip(), cwd_rel))
    return parsed


def _check_dict(name: str, exit_code: int, stdout: str, stderr: str) -> dict[str, Any]:
    combined = (stdout + ("\n" + stderr if stderr else "")).strip()
    return {
        "name": name,
        "ok": exit_code == 0,
        "exit_code": exit_code,
        "output": combined[-2500:] if len(combined) > 2500 else combined,
    }


def _http_get_text(url: str, timeout: float) -> str:
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        raw: bytes = resp.read()
        return raw.decode("utf-8", errors="replace")
