"""Layer 2: Composable, zero-cross-coupling capability packs."""

from nanotask.packs.context import ContextPack
from nanotask.packs.fs import FsPack
from nanotask.packs.git_iso import GitIsoPack, PreWriteBackupHook
from nanotask.packs.guardrails import AntiThrashHook, GuardrailPack
from nanotask.packs.hosts import HostDirectory, RemoteHostsPack
from nanotask.packs.mcp import MCPGateway, MCPPack, MCPServerSpec
from nanotask.packs.policy import PolicyEngine, PolicyPack, PolicyRule, PrivacyHook
from nanotask.packs.selfdev import (
    LAST_KNOWN_GOOD_REF,
    ReloadCallback,
    SelfDevManager,
    SelfDevPack,
    SelfDevWorktree,
    run_diagnostics,
)
from nanotask.packs.shell import BackgroundProcessManager, ShellPack
from nanotask.packs.skills import SkillLibrary, SkillsPack
from nanotask.packs.subagents import (
    ChildRunRequest,
    ManagedSubagent,
    SubagentPack,
    SubagentRegistry,
    SubagentRole,
)

__all__ = [
    "AntiThrashHook",
    "BackgroundProcessManager",
    "ChildRunRequest",
    "ContextPack",
    "FsPack",
    "GitIsoPack",
    "GuardrailPack",
    "HostDirectory",
    "LAST_KNOWN_GOOD_REF",
    "MCPGateway",
    "MCPPack",
    "MCPServerSpec",
    "ManagedSubagent",
    "PolicyEngine",
    "PolicyPack",
    "PolicyRule",
    "PreWriteBackupHook",
    "PrivacyHook",
    "ReloadCallback",
    "RemoteHostsPack",
    "SelfDevManager",
    "SelfDevPack",
    "SelfDevWorktree",
    "ShellPack",
    "SkillLibrary",
    "SkillsPack",
    "SubagentPack",
    "SubagentRegistry",
    "SubagentRole",
    "run_diagnostics",
]
