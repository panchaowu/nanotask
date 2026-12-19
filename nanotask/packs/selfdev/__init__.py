"""SelfDevPack: live diagnostics, structured todo progress, worktree isolation, Canary verification & supervised reload."""

from nanotask.packs.selfdev.diagnostics import run_diagnostics
from nanotask.packs.selfdev.pack import ReloadCallback, SelfDevPack
from nanotask.packs.selfdev.worktree import LAST_KNOWN_GOOD_REF, SelfDevManager, SelfDevWorktree

__all__ = [
    "LAST_KNOWN_GOOD_REF",
    "ReloadCallback",
    "SelfDevManager",
    "SelfDevPack",
    "SelfDevWorktree",
    "run_diagnostics",
]
