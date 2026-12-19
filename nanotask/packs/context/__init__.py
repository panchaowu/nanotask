"""ContextPack: Prompt-Cache-first 3-Block Context Engine."""

from nanotask.packs.context.compaction import (
    DEFAULT_HANDOFF_SLOTS,
    archive_messages_to_disk,
    build_structured_handoff,
    clear_old_tool_observations,
    search_archived_messages,
    semantic_compact_with_provider,
)
from nanotask.packs.context.layout import CacheFirstContextAssembler, estimate_message_tokens
from nanotask.packs.context.mission import (
    MissionDiscovery,
    MissionLedger,
    MissionPhase,
    apply_mission_update,
    render_mission_summary,
)
from nanotask.packs.context.offload import OutputOffloader, decay_old_images
from nanotask.packs.context.pack import ContextPack

__all__ = [
    "CacheFirstContextAssembler",
    "ContextPack",
    "DEFAULT_HANDOFF_SLOTS",
    "MissionDiscovery",
    "MissionLedger",
    "MissionPhase",
    "OutputOffloader",
    "apply_mission_update",
    "archive_messages_to_disk",
    "build_structured_handoff",
    "clear_old_tool_observations",
    "decay_old_images",
    "estimate_message_tokens",
    "render_mission_summary",
    "search_archived_messages",
    "semantic_compact_with_provider",
]
