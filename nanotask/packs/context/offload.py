"""L1 Context Governance: Immediate tool-output offloading and multimodal image decay."""

from __future__ import annotations

from pathlib import Path

from nanotask.core import (
    Artifact,
    ArtifactRefPart,
    ContentPart,
    ImagePart,
    Message,
    TextPart,
    ToolResult,
)


class OutputOffloader:
    """Spills oversized text tool outputs to disk immediately at after_tool time (zero cache breakage)."""

    def __init__(
        self,
        artifacts_dir: str | Path,
        *,
        threshold_chars: int = 12_000,
        head_chars: int = 1_500,
        tail_chars: int = 1_000,
    ) -> None:
        self.artifacts_dir = Path(artifacts_dir)
        self.artifacts_dir.mkdir(parents=True, exist_ok=True)
        self.threshold_chars = threshold_chars
        self.head_chars = head_chars
        self.tail_chars = tail_chars

    def offload_if_needed(self, run_id: str, result: ToolResult) -> ToolResult:
        changed = False
        new_parts: list[ContentPart] = []
        new_artifacts = list(result.artifacts)

        for idx, part in enumerate(result.parts):
            if not isinstance(part, TextPart) or len(part.text) <= self.threshold_chars:
                new_parts.append(part)
                continue
            changed = True
            run_dir = self.artifacts_dir / run_id
            run_dir.mkdir(parents=True, exist_ok=True)
            out_path = run_dir / f"{result.call_id or 'out'}_{idx}.txt"
            out_path.write_text(part.text, encoding="utf-8")

            lines = part.text.count("\n") + 1
            head = part.text[: self.head_chars].rstrip()
            tail = part.text[-self.tail_chars :].lstrip()
            omitted = len(part.text) - len(head) - len(tail)
            preview = (
                f"{head}\n\n"
                f"... [{omitted} chars omitted; full output ({len(part.text)} chars, {lines} lines) "
                f"saved at: {out_path.as_posix()} — inspect with read/grep] ...\n\n"
                f"{tail}"
            )
            art = Artifact(
                kind="text",
                title=f"{result.name} output ({lines} lines)",
                path=out_path.as_posix(),
                data={"chars": len(part.text), "lines": lines},
            )
            new_artifacts.append(art)
            new_parts.append(TextPart(preview))
            new_parts.append(
                ArtifactRefPart(
                    artifact_id=art.id,
                    summary=f"Full output of {result.name} ({len(part.text)} chars)",
                    path=out_path.as_posix(),
                )
            )

        if not changed:
            return result
        return ToolResult(
            call_id=result.call_id,
            name=result.name,
            parts=tuple(new_parts),
            artifacts=tuple(new_artifacts),
            is_error=result.is_error,
            metadata={**result.metadata, "offloaded": True},
        )


def decay_old_images(messages: list[Message], *, current_turn: int, retention_turns: int) -> tuple[list[Message], int]:
    """Replace pixels of images older than `retention_turns` with compact text anchors."""
    if retention_turns < 0:
        return messages, 0
    cutoff_turn = current_turn - retention_turns
    decayed_count = 0
    out: list[Message] = []

    for msg in messages:
        if msg.pinned or msg.turn >= cutoff_turn or not any(isinstance(p, ImagePart) for p in msg.parts):
            out.append(msg)
            continue
        new_parts: list[ContentPart] = []
        for part in msg.parts:
            if isinstance(part, ImagePart):
                decayed_count += 1
                summary = f" | {part.summary}" if part.summary else ""
                new_parts.append(TextPart(f"[Archived image (turn {msg.turn}): {part.path}{summary}]"))
            else:
                new_parts.append(part)
        out.append(
            Message(
                role=msg.role,
                parts=tuple(new_parts),
                id=msg.id,
                tool_calls=msg.tool_calls,
                tool_call_id=msg.tool_call_id,
                tool_name=msg.tool_name,
                turn=msg.turn,
                pinned=msg.pinned,
                metadata={**msg.metadata, "images_decayed": True},
            )
        )
    return out, decayed_count
