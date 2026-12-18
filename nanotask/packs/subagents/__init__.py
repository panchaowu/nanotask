"""SubagentPack: isolated child runs with roles and non-overlapping write scopes."""

from nanotask.packs.subagents.pack import (
    ChildRunner,
    ChildRunRequest,
    ManagedSubagent,
    SubagentPack,
    SubagentRegistry,
)
from nanotask.packs.subagents.roles import (
    DEFAULT_ROLES,
    SubagentRole,
    WriteScopeRegistry,
    scopes_overlap,
)

__all__ = [
    "ChildRunRequest",
    "ChildRunner",
    "DEFAULT_ROLES",
    "ManagedSubagent",
    "SubagentPack",
    "SubagentRegistry",
    "SubagentRole",
    "WriteScopeRegistry",
    "scopes_overlap",
]
