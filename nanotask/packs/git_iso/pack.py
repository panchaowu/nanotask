"""GitIsoPack: lightweight git checkpoint/rollback replacing legacy blob store + optional non-git backup."""

from __future__ import annotations

from pathlib import Path

from nanotask.core import (
    Artifact,
    BaseHook,
    ExecutionTarget,
    HookDecision,
    PackRegistrar,
    RunState,
    ToolCall,
    ToolContext,
    ToolResult,
    tool,
)

_WRITE_TOOL_NAMES = frozenset({"write", "edit", "apply_patch", "delete", "move"})


class PreWriteBackupHook(BaseHook):
    """Lightweight fallback for non-git workspaces: saves a copy of target file before mutating tools."""

    name = "pre_write_backup"
    priority = 35

    def __init__(self, target: ExecutionTarget, backup_dir: str | Path) -> None:
        self.target = target
        self.backup_dir = Path(backup_dir)
        self.backup_dir.mkdir(parents=True, exist_ok=True)

    async def before_tool(self, state: RunState, call: ToolCall) -> HookDecision:
        if call.name not in _WRITE_TOOL_NAMES:
            return HookDecision.allow()
        raw_path = call.arguments.get("path") or call.arguments.get("src")
        if not isinstance(raw_path, str) or not raw_path:
            return HookDecision.allow()
        st = await self.target.stat(raw_path)
        if st.exists and st.is_file:
            data = await self.target.read_bytes(raw_path)
            safe_name = raw_path.replace("/", "__").replace("\\", "__")
            dest = self.backup_dir / state.run_id / f"t{state.turn}_{call.id}_{safe_name}"
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
        return HookDecision.allow()


class GitIsoPack:
    name = "git_iso"
    version = "2.0.0"
    dependencies: tuple[str, ...] = ()

    def __init__(
        self,
        target: ExecutionTarget,
        *,
        non_git_backup_dir: str | Path | None = None,
    ) -> None:
        self.target = target
        self.non_git_backup_dir = non_git_backup_dir

    def register(self, registrar: PackRegistrar) -> None:
        target = self.target

        @tool(name="git_status", description="Show concise git status of the workspace.", read_only=True, idempotent=True)
        async def git_status() -> ToolResult:
            res = await target.exec_command(["git", "status", "--short", "--branch"], timeout=15.0)
            if res.exit_code != 0:
                return ToolResult.error(res.stderr or "not a git repository", name="git_status")
            return ToolResult.ok(res.stdout or "(clean)", name="git_status")

        @tool(name="git_diff", description="Show unstaged or staged git diff.", read_only=True, idempotent=True)
        async def git_diff(staged: bool = False, path: str = "", ctx: ToolContext | None = None) -> ToolResult:
            argv = ["git", "diff", *(["--cached"] if staged else []), *(["--", path] if path else [])]
            res = await target.exec_command(argv, timeout=20.0)
            if res.exit_code != 0:
                return ToolResult.error(res.stderr or "git diff failed", name="git_diff")
            diff_text = res.stdout or "(no changes)"
            if ctx is not None and res.stdout:
                ctx.emit_artifact(Artifact(kind="diff", title=f"git diff {path or 'workspace'}", data={"diff": diff_text}))
            return ToolResult.ok(diff_text, name="git_diff")

        @tool(
            name="git_checkpoint",
            description="Create a non-intrusive git snapshot ref (git stash create) covering tracked changes.",
        )
        async def git_checkpoint(label: str = "checkpoint") -> ToolResult:
            res = await target.exec_command(["git", "stash", "create", label], timeout=20.0)
            if res.exit_code != 0:
                return ToolResult.error(res.stderr or "git checkpoint failed", name="git_checkpoint")
            ref = res.stdout.strip()
            if not ref:
                head = await target.exec_command(["git", "rev-parse", "HEAD"], timeout=10.0)
                return ToolResult.ok(f"clean_head:{head.stdout.strip()}", name="git_checkpoint")
            return ToolResult.ok(ref, name="git_checkpoint")

        @tool(
            name="git_rollback",
            description="Restore tracked files to a previously created git checkpoint commit or HEAD.",
        )
        async def git_rollback(ref: str = "HEAD") -> ToolResult:
            clean_ref = ref.removeprefix("clean_head:").strip() or "HEAD"
            res = await target.exec_command(["git", "checkout", clean_ref, "--", "."], timeout=20.0)
            if res.exit_code != 0:
                return ToolResult.error(res.stderr or "git rollback failed", name="git_rollback")
            return ToolResult.ok(f"Rolled back tracked files to {clean_ref}", name="git_rollback")

        registrar.add_tool(git_status)
        registrar.add_tool(git_diff)
        registrar.add_tool(git_checkpoint)
        registrar.add_tool(git_rollback)

        if self.non_git_backup_dir is not None:
            registrar.add_hook(PreWriteBackupHook(target, self.non_git_backup_dir))
