"""Core domain types: multimodal content, messages, tool calls, run state, and checkpoints."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any
from uuid import uuid4


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex[:16]}"


def utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


class RunStatus(StrEnum):
    CREATED = "created"
    RUNNING = "running"
    WAITING_APPROVAL = "waiting_approval"
    NEED_HUMAN = "need_human"
    CANCELLING = "cancelling"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    INTERRUPTED = "interrupted"

    @property
    def is_terminal(self) -> bool:
        return self in {
            RunStatus.COMPLETED,
            RunStatus.FAILED,
            RunStatus.CANCELLED,
            RunStatus.INTERRUPTED,
        }


class RunOutcome(StrEnum):
    SUCCESS = "success"
    NEED_HUMAN = "need_human"
    FAILURE = "failure"
    CANCELLED = "cancelled"
    INTERRUPTED = "interrupted"


@dataclass(frozen=True, slots=True)
class TextPart:
    text: str
    kind: str = "text"


@dataclass(frozen=True, slots=True)
class ImagePart:
    path: str
    mime_type: str = "image/png"
    summary: str = ""
    data_b64: str | None = None
    kind: str = "image"


@dataclass(frozen=True, slots=True)
class ArtifactRefPart:
    artifact_id: str
    summary: str
    path: str = ""
    kind: str = "artifact_ref"


ContentPart = TextPart | ImagePart | ArtifactRefPart


@dataclass(frozen=True, slots=True)
class Artifact:
    kind: str
    title: str
    id: str = field(default_factory=lambda: new_id("art"))
    path: str = ""
    mime_type: str = ""
    data: dict[str, Any] = field(default_factory=dict)
    created_at: str = field(default_factory=utc_now_iso)


@dataclass(frozen=True, slots=True)
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any]
    read_only: bool = False
    idempotent: bool = False
    tags: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ToolResult:
    call_id: str
    name: str
    parts: tuple[ContentPart, ...] = ()
    artifacts: tuple[Artifact, ...] = ()
    is_error: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def ok(
        cls,
        text: str,
        *,
        call_id: str = "",
        name: str = "",
        parts: tuple[ContentPart, ...] = (),
        artifacts: tuple[Artifact, ...] = (),
        metadata: dict[str, Any] | None = None,
    ) -> ToolResult:
        all_parts: tuple[ContentPart, ...] = (TextPart(text), *parts) if text else parts
        return cls(
            call_id=call_id,
            name=name,
            parts=all_parts,
            artifacts=artifacts,
            is_error=False,
            metadata=dict(metadata or {}),
        )

    @classmethod
    def error(
        cls,
        message: str,
        *,
        call_id: str = "",
        name: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> ToolResult:
        return cls(
            call_id=call_id,
            name=name,
            parts=(TextPart(message),),
            is_error=True,
            metadata=dict(metadata or {}),
        )

    def plain_text(self) -> str:
        chunks: list[str] = []
        for part in self.parts:
            if isinstance(part, TextPart):
                chunks.append(part.text)
            elif isinstance(part, ImagePart):
                label = part.summary or part.path
                chunks.append(f"[Image: {label}]")
            elif isinstance(part, ArtifactRefPart):
                chunks.append(f"[Artifact {part.artifact_id}: {part.summary}]")
        return "\n".join(chunks)


@dataclass(frozen=True, slots=True)
class Message:
    role: str
    parts: tuple[ContentPart, ...] = ()
    id: str = field(default_factory=lambda: new_id("msg"))
    tool_calls: tuple[ToolCall, ...] = ()
    tool_call_id: str | None = None
    tool_name: str | None = None
    turn: int = 0
    pinned: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def user(cls, text: str, *, parts: tuple[ContentPart, ...] = (), turn: int = 0, pinned: bool = False) -> Message:
        all_parts: tuple[ContentPart, ...] = (TextPart(text), *parts) if text else parts
        return cls(role="user", parts=all_parts, turn=turn, pinned=pinned)

    @classmethod
    def assistant(
        cls,
        text: str = "",
        *,
        tool_calls: tuple[ToolCall, ...] = (),
        turn: int = 0,
        metadata: dict[str, Any] | None = None,
    ) -> Message:
        parts: tuple[ContentPart, ...] = (TextPart(text),) if text else ()
        return cls(
            role="assistant",
            parts=parts,
            tool_calls=tool_calls,
            turn=turn,
            metadata=dict(metadata or {}),
        )

    @classmethod
    def tool(cls, result: ToolResult, *, turn: int = 0) -> Message:
        return cls(
            role="tool",
            parts=result.parts,
            tool_call_id=result.call_id,
            tool_name=result.name,
            turn=turn,
            metadata={"is_error": result.is_error, **result.metadata},
        )

    def plain_text(self) -> str:
        return "\n".join(p.text for p in self.parts if isinstance(p, TextPart))


@dataclass(frozen=True, slots=True)
class TokenUsage:
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0
    reasoning_tokens: int = 0

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens

    def add(self, other: TokenUsage) -> TokenUsage:
        return TokenUsage(
            input_tokens=self.input_tokens + other.input_tokens,
            output_tokens=self.output_tokens + other.output_tokens,
            cached_tokens=self.cached_tokens + other.cached_tokens,
            reasoning_tokens=self.reasoning_tokens + other.reasoning_tokens,
        )


@dataclass(frozen=True, slots=True)
class ProviderResponse:
    text: str = ""
    tool_calls: tuple[ToolCall, ...] = ()
    usage: TokenUsage = field(default_factory=TokenUsage)
    finish_reason: str = "stop"
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class PromptContext:
    system_prompt: str
    messages: list[Message]
    tool_specs: list[ToolSpec]
    ephemeral_tail: list[str] = field(default_factory=list)
    manifest: dict[str, Any] = field(default_factory=dict)


class VerifyStatus(StrEnum):
    PASS = "pass"
    FAIL = "fail"
    NEED_HUMAN = "need_human"


@dataclass(frozen=True, slots=True)
class VerifyResult:
    status: VerifyStatus
    message: str = ""
    parts: tuple[ContentPart, ...] = ()
    artifacts: tuple[Artifact, ...] = ()

    @classmethod
    def pass_(cls, message: str = "verified", *, artifacts: tuple[Artifact, ...] = ()) -> VerifyResult:
        return cls(status=VerifyStatus.PASS, message=message, artifacts=artifacts)

    @classmethod
    def fail(
        cls,
        feedback: str,
        *,
        parts: tuple[ContentPart, ...] = (),
        artifacts: tuple[Artifact, ...] = (),
    ) -> VerifyResult:
        return cls(status=VerifyStatus.FAIL, message=feedback, parts=parts, artifacts=artifacts)

    @classmethod
    def need_human(cls, reason: str, *, parts: tuple[ContentPart, ...] = ()) -> VerifyResult:
        return cls(status=VerifyStatus.NEED_HUMAN, message=reason, parts=parts)


@dataclass(frozen=True, slots=True)
class ApprovalRequest:
    id: str
    run_id: str
    tool_call: ToolCall
    reason: str
    risk: str = "medium"
    created_at: str = field(default_factory=utc_now_iso)
    hook_name: str = ""


@dataclass(frozen=True, slots=True)
class Checkpoint:
    run_id: str
    turn: int
    event_seq: int
    status: RunStatus
    state_snapshot: dict[str, Any]
    context_manifest: dict[str, Any] = field(default_factory=dict)
    created_at: str = field(default_factory=utc_now_iso)


@dataclass(slots=True)
class RunState:
    run_id: str = field(default_factory=lambda: new_id("run"))
    thread_id: str = field(default_factory=lambda: new_id("thread"))
    parent_run_id: str | None = None
    system_prompt: str = ""
    status: RunStatus = RunStatus.CREATED
    outcome: RunOutcome | None = None
    turn: int = 0
    resume_generation: int = 0
    last_event_seq: int = 0
    messages: list[Message] = field(default_factory=list)
    artifacts: list[Artifact] = field(default_factory=list)
    pinned_facts: list[str] = field(default_factory=list)
    usage: TokenUsage = field(default_factory=TokenUsage)
    last_input_tokens: int = 0
    last_cached_tokens: int = 0
    pending_approval: ApprovalRequest | None = None
    pending_tool_calls: list[ToolCall] = field(default_factory=list)
    pending_steers: deque[str] = field(default_factory=deque)
    deps: dict[str, Any] = field(default_factory=dict)
    pack_data: dict[str, Any] = field(default_factory=dict)
    final_text: str = ""
    error: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def is_terminal(self) -> bool:
        return self.status.is_terminal

    def enqueue_steer(self, text: str) -> None:
        cleaned = text.strip()
        if cleaned:
            self.pending_steers.append(cleaned)

    def finish(self, outcome: RunOutcome, text: str = "", *, error: str | None = None) -> None:
        self.outcome = outcome
        self.final_text = text
        self.error = error
        if outcome == RunOutcome.SUCCESS:
            self.status = RunStatus.COMPLETED
        elif outcome == RunOutcome.CANCELLED:
            self.status = RunStatus.CANCELLED
        elif outcome == RunOutcome.INTERRUPTED:
            self.status = RunStatus.INTERRUPTED
        elif outcome == RunOutcome.NEED_HUMAN:
            self.status = RunStatus.NEED_HUMAN
        else:
            self.status = RunStatus.FAILED


@dataclass(frozen=True, slots=True)
class RunResult:
    run_id: str
    status: RunStatus
    outcome: RunOutcome | None
    final_text: str
    error: str | None
    turns: int
    usage: TokenUsage
    artifacts: tuple[Artifact, ...] = ()
    pending_approval: ApprovalRequest | None = None
