"""L2 Block Observation Clearing & L3 Structured Anti-Amnesia Handoff (never mutates tool_calls!)."""

from __future__ import annotations

from collections.abc import Sequence

from nanotask.core import Message, TextPart

DEFAULT_HANDOFF_SLOTS: tuple[str, ...] = (
    "原始目标 (Verbatim)",
    "已验证事实与锚点 (Pinned Evidence)",
    "已排除的死胡同 (Dead Ends)",
    "当前进度与下一步 (Active State)",
)


def clear_old_tool_observations(
    messages: list[Message],
    *,
    keep_recent_turns: int = 3,
    min_chars: int = 1_000,
    target_release_chars: int = 24_000,
) -> tuple[list[Message], int, int]:
    """L2: Clear large older tool_result bodies in one block while NEVER mutating assistant tool_calls."""
    max_turn = max((m.turn for m in messages), default=0)
    cutoff = max_turn - keep_recent_turns
    released = 0
    cleared_count = 0
    out: list[Message] = []

    for msg in messages:
        if (
            msg.role == "tool"
            and not msg.pinned
            and msg.turn <= cutoff
            and not msg.metadata.get("observation_cleared")
            and released < target_release_chars
        ):
            text = msg.plain_text()
            if len(text) >= min_chars:
                stub = (
                    f"[Cleared observation: tool={msg.tool_name or 'tool'} "
                    f"turn={msg.turn} ({len(text)} chars); full record preserved in event log]"
                )
                released += max(0, len(text) - len(stub))
                cleared_count += 1
                out.append(
                    Message(
                        role="tool",
                        parts=(TextPart(stub),),
                        id=msg.id,
                        tool_call_id=msg.tool_call_id,
                        tool_name=msg.tool_name,
                        turn=msg.turn,
                        pinned=False,
                        metadata={**msg.metadata, "observation_cleared": True},
                    )
                )
                continue
        out.append(msg)
    return out, cleared_count, released


def build_structured_handoff(
    messages: Sequence[Message],
    *,
    pinned_facts: Sequence[str] = (),
    extra_slots: Sequence[str] = (),
    custom_summary: str = "",
    tail_turns: int = 3,
) -> list[Message]:
    """L3: Fold old transcript into a structured anti-amnesia handoff while keeping verbatim tail & pins."""
    if not messages:
        return []
    first_user = next((m.plain_text() for m in messages if m.role == "user"), "")
    max_turn = max(m.turn for m in messages)
    tail_cutoff = max(0, max_turn - tail_turns + 1)

    pinned_msgs = [m for m in messages if m.pinned and m.turn < tail_cutoff]
    older_msgs = [m for m in messages if not m.pinned and m.turn < tail_cutoff]
    tail_msgs = [m for m in messages if m.turn >= tail_cutoff]

    if not older_msgs and not custom_summary:
        return list(messages)

    dead_ends: list[str] = []
    recent_actions: list[str] = []
    for msg in older_msgs:
        if msg.role == "tool" and msg.metadata.get("is_error"):
            dead_ends.append(f"- Turn {msg.turn} ({msg.tool_name}): {msg.plain_text()[:160]}")
        elif msg.role == "assistant" and msg.tool_calls:
            names = ", ".join(c.name for c in msg.tool_calls)
            recent_actions.append(f"- Turn {msg.turn}: called {names}")

    sections: list[str] = [
        "[Structured Context Handoff — full history remains preserved in event store]",
        f"## {DEFAULT_HANDOFF_SLOTS[0]}\n{first_user or '(none)'}",
        f"## {DEFAULT_HANDOFF_SLOTS[1]}\n"
        + ("\n".join(f"- {f}" for f in pinned_facts) if pinned_facts else "- (none pinned yet)"),
        f"## {DEFAULT_HANDOFF_SLOTS[2]}\n"
        + ("\n".join(dead_ends[-8:]) if dead_ends else "- (none recorded)"),
        f"## {DEFAULT_HANDOFF_SLOTS[3]}\n"
        + (custom_summary if custom_summary else ("\n".join(recent_actions[-10:]) or "- Continuing task")),
    ]
    for slot in extra_slots:
        sections.append(f"## {slot}\n- (preserve domain facts here via pin_fact)")

    handoff_msg = Message(
        role="user",
        parts=(TextPart("\n\n".join(sections)),),
        turn=tail_cutoff,
        pinned=False,
        metadata={"structured_handoff": True, "folded_messages": len(older_msgs)},
    )
    return [handoff_msg, *pinned_msgs, *tail_msgs]
