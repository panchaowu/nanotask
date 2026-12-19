# NanoTask V2 — Self-Development & Engineering Guide (`AGENTS.md`)

This repository is **NanoTask V2**, a cross-platform microkernel AI Agent harness & React IDE WebUI.

## Architecture Anti-Rot Invariants (CI-Enforced in `tests/architecture/test_invariants.py`)
1. **Zero Mixins**: No `*Mixin` classes and no multiple-concrete-base inheritance anywhere in `nanotask/`.
2. **Pure-Stdlib Microkernel (`nanotask/core/`)**: <= 12 `.py` files, <= 1,800 code lines, stdlib imports ONLY.
3. **Single Platform Boundary (`nanotask/platform/`)**: Only `nanotask/platform/` may import `msvcrt`, `fcntl`, `winreg`, `termios`, `pty` or access `os.name`, `sys.platform`, `ctypes.windll`.
4. **Strict Top-Down DAG & Zero Cross-Pack Imports**:
   `cli / server -> app -> packs -> providers / storage -> platform -> core`.
   Packs under `nanotask/packs/<pack>/` must NEVER import another pack.
5. **Declarative `__init__.py` & No Private Cross-Module Imports**: Only docstrings/imports/assignments in `__init__.py`; never import `_private` symbols across modules.
6. **UI = `render(ServerState)` + Semantic Themes**:
   - Whenever `nanotask/server/protocol.py` changes, regenerate `ui/src/generated/protocol.ts` via `python -m nanotask codegen --out ui/src/generated/protocol.ts`.
   - Zero hardcoded Tailwind palette classes (`bg-zinc-*`, `text-indigo-*`, etc.) in `ui/src/`; use semantic tokens (`bg-canvas`, `bg-sidebar`, `bg-surface`, `text-ink`, `bg-accent`, etc.).

**Zero Legacy / No Backward-Compatibility Shims**: When evolving architecture, protocols, tools, or UI, delete superseded code, compatibility flags, deprecated aliases and fields, parallel data models, and dead branches. Migrate every caller, fixture, and test in the same change; regenerate protocol bindings when the schema changes.

## Verification Gate (Run Before Finishing Any Change)
```bash
# Python
pytest -q
ruff check nanotask tests examples
mypy --python-version 3.12 nanotask
python -m nanotask codegen --out ui/src/generated/protocol.ts --check

# React UI (required whenever ui/ changes)
cd ui && npm run typecheck && npm test -- --run && npm run build
```

## Safe Self-Iteration & Universal Worktree Workflow
- **Any Git repository**: use unified `worktree(action="start|list|diff|verify|apply|discard|activate|deactivate", ...)` to develop and verify changes in isolation. Start/activate set the default local tool root; use worktree-relative paths.
- **Auditable source edits**: prefer `edit` or multi-file Codex `apply_patch` to generate per-file Diff cards. Do not write one-off scripts that bulk overwrite source files.
- **Editing NanoTask itself** (turn on **Settings → Policy → Enable NanoTask Self-Dev Tools**):
  1. Create an isolated worktree via `worktree(action="start", name=...)` so the running server is never broken in-place.
  2. Implement changes inside the returned worktree path and run `read_lints(paths=[...])` after edits.
  3. Run `worktree(action="verify", worktree_id=..., run_canary=True)` to pass full tests, architecture gates, Windows+Linux mypy, codegen check, UI build, and an ephemeral Canary server health check.
  4. Review changes with `worktree(action="diff", worktree_id=...)`, merge via `worktree(action="apply", worktree_id=...)`, and hot-reload with `selfdev_reload()` (under `nanotask ui --supervised`, failed boots automatically roll back to `refs/nanotask/last-known-good`).
