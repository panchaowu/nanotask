"""Authoritative UIProjection: pure deterministic reducer from RunEvent stream -> UIStateSnapshot."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from nanotask.core import EventKind, RunEvent, utc_now_iso
from nanotask.server.protocol import (
    ApprovalView,
    ArtifactView,
    AttachmentView,
    ContextMeterView,
    HostView,
    MissionView,
    RunView,
    SettingsView,
    ThreadView,
    TimelineEntry,
    ToolCallView,
    UIStateSnapshot,
)


class UIProjection:
    """Single source of truth for UI state; identical whether live-streamed or replayed from JSONL."""

    def __init__(
        self,
        *,
        hosts: list[HostView] | None = None,
        settings: SettingsView | None = None,
    ) -> None:
        self._state = UIStateSnapshot(
            hosts=list(hosts or ()),
            settings=settings or SettingsView(),
        )

    @property
    def snapshot(self) -> UIStateSnapshot:
        return self._state

    def set_hosts(self, hosts: list[HostView]) -> None:
        self._state.hosts = list(hosts)
        self._state.seq += 1

    def set_active_host(self, host_id: str) -> None:
        self._state.active_host_id = host_id
        # Switch to the latest thread belonging to this host (or show clean ready view for this host)
        matching = [t for t in self._state.threads.values() if t.host_id == host_id]
        if matching:
            latest = matching[-1]
            self._state.active_thread_id = latest.thread_id
            self._state.active_run_id = latest.run_ids[-1] if latest.run_ids else ""
        else:
            self._state.active_thread_id = ""
            self._state.active_run_id = ""
        self._state.seq += 1

    def set_settings(self, settings: SettingsView) -> None:
        self._state.settings = settings
        self._state.seq += 1

    def update_context_window(self, tokens: int) -> None:
        for run in self._state.runs.values():
            run.context.context_window_tokens = tokens
            _update_occupancy(run)
        self._state.seq += 1

    def set_last_undo(self, snapshot_id: str, label: str = "") -> None:
        self._state.last_undo_snapshot_id = snapshot_id
        self._state.last_undo_label = label
        self._state.seq += 1

    def truncate_thread_from_run(self, thread_id: str, run_id: str) -> list[str]:
        """Remove `run_id` and all subsequent runs in `thread_id`; returns removed run_ids."""
        thread = self._state.threads.get(thread_id)
        if thread is None or run_id not in thread.run_ids:
            return []
        idx = thread.run_ids.index(run_id)
        removed = list(thread.run_ids[idx:])
        thread.run_ids = list(thread.run_ids[:idx])
        for rid in removed:
            self._state.runs.pop(rid, None)
        thread.updated_at = utc_now_iso()
        self._state.active_thread_id = thread_id
        self._state.active_run_id = thread.run_ids[-1] if thread.run_ids else ""
        self._state.seq += 1
        return removed

    def fork_thread_before_run(self, thread_id: str, run_id: str, *, new_thread_id: str) -> ThreadView:
        """Keep the original thread untouched and create a new thread containing only runs before `run_id`."""
        src = self._state.threads.get(thread_id)
        if src is None:
            raise KeyError(f"unknown thread_id: {thread_id}")
        idx = src.run_ids.index(run_id) if run_id in src.run_ids else len(src.run_ids)
        kept_ids = list(src.run_ids[:idx])
        forked = ThreadView(
            thread_id=new_thread_id,
            host_id=src.host_id,
            workspace=src.workspace,
            title=f"{src.title[:36]} (rewind)",
            run_ids=kept_ids,
            updated_at=utc_now_iso(),
        )
        self._state.threads[new_thread_id] = forked
        self._state.active_thread_id = new_thread_id
        self._state.active_run_id = kept_ids[-1] if kept_ids else ""
        self._state.seq += 1
        return forked

    def upsert_thread(
        self,
        thread_id: str,
        *,
        host_id: str = "local",
        workspace: str = ".",
        title: str = "New Session",
        select: bool = True,
    ) -> ThreadView:
        existing = self._state.threads.get(thread_id)
        if existing is None:
            existing = ThreadView(
                thread_id=thread_id,
                host_id=host_id,
                workspace=workspace,
                title=title,
                updated_at=utc_now_iso(),
            )
            self._state.threads[thread_id] = existing
        else:
            if title and existing.title in {"", "New Session", "Session"}:
                existing.title = title
            existing.updated_at = utc_now_iso()
        if select:
            self._state.active_thread_id = thread_id
        self._state.seq += 1
        return existing

    def select_thread(self, thread_id: str) -> None:
        if thread_id not in self._state.threads:
            raise KeyError(f"unknown thread_id: {thread_id}")
        self._state.active_thread_id = thread_id
        thread = self._state.threads[thread_id]
        self._state.active_host_id = thread.host_id
        self._state.active_run_id = thread.run_ids[-1] if thread.run_ids else ""
        self._state.seq += 1

    def rename_thread(self, thread_id: str, title: str) -> None:
        thread = self._state.threads.get(thread_id)
        if thread is None:
            raise KeyError(f"unknown thread_id: {thread_id}")
        cleaned = title.strip()
        if cleaned:
            thread.title = cleaned[:80]
            thread.updated_at = utc_now_iso()
            self._state.seq += 1

    def delete_thread(self, thread_id: str) -> None:
        thread = self._state.threads.pop(thread_id, None)
        if thread is None:
            return
        for rid in thread.run_ids:
            run = self._state.runs.get(rid)
            if run is not None and run.thread_id == thread_id:
                self._state.runs.pop(rid, None)
        if self._state.active_thread_id == thread_id:
            remaining = list(self._state.threads.keys())
            self._state.active_thread_id = remaining[-1] if remaining else ""
            if self._state.active_thread_id:
                rids = self._state.threads[self._state.active_thread_id].run_ids
                self._state.active_run_id = rids[-1] if rids else ""
            else:
                self._state.active_run_id = ""
        self._state.seq += 1

    def register_run(
        self,
        run_id: str,
        thread_id: str,
        *,
        prompt: str = "",
        host_id: str = "local",
        workspace: str = ".",
        model: str = "",
        system_prompt: str = "",
        tools: list[str] | None = None,
        checkpoint_snapshot_id: str = "",
        checkpoint_backend: str = "",
        parent_run_id: str | None = None,
        role: str = "",
        background: bool = False,
    ) -> RunView:
        title_from_prompt = _summarize_title(prompt)
        thread = self._state.threads.get(thread_id)
        if thread is None:
            thread = self.upsert_thread(
                thread_id,
                host_id=host_id,
                workspace=workspace,
                title=title_from_prompt or "New Session",
                select=parent_run_id is None,
            )
        elif parent_run_id is None and title_from_prompt and thread.title in {"", "New Session", "Session"}:
            thread.title = title_from_prompt
        if parent_run_id is None and run_id not in thread.run_ids:
            thread.run_ids.append(run_id)
        thread.updated_at = utc_now_iso()

        run = self._state.runs.get(run_id)
        if run is None:
            run = RunView(
                run_id=run_id,
                thread_id=thread_id,
                parent_run_id=parent_run_id,
                role=role,
                background=background,
                host_id=host_id,
                workspace=workspace,
                model=model,
                system_prompt=system_prompt,
                tools=list(tools or ()),
                user_prompt=prompt,
                checkpoint_snapshot_id=checkpoint_snapshot_id,
                checkpoint_backend=checkpoint_backend,
                context=ContextMeterView(context_window_tokens=self._state.settings.policy.context_window_tokens),
                status="created",
            )
            self._state.runs[run_id] = run
        if parent_run_id is None:
            self._state.active_thread_id = thread_id
            self._state.active_run_id = run_id
        self._state.seq += 1
        return run

    def apply_events(self, events: Iterable[RunEvent]) -> UIStateSnapshot:
        for ev in events:
            self.apply_event(ev)
        return self._state

    def apply_event(self, event: RunEvent) -> dict[str, Any]:
        run = self._state.runs.get(event.run_id)
        if run is None:
            run = RunView(
                run_id=event.run_id, thread_id=event.run_id, status="running",
                context=ContextMeterView(context_window_tokens=self._state.settings.policy.context_window_tokens),
            )
            self._state.runs[event.run_id] = run
            if not self._state.active_run_id:
                self._state.active_run_id = event.run_id

        self._state.seq += 1
        _reduce_run_event(run, event, self._state.threads)
        return {
            "seq": self._state.seq,
            "run_id": event.run_id,
            "event": event.to_dict(),
            "run": run.model_dump(mode="json"),
        }


def _summarize_title(text: str) -> str:
    line = " ".join(text.strip().splitlines())
    if not line:
        return ""
    return (line[:44] + "...") if len(line) > 44 else line


def _apply_run_started(
    run: RunView, _event: RunEvent, p: dict[str, Any], threads: dict[str, ThreadView]
) -> None:
    run.status = "running"
    run.outcome = None
    run.error = ""
    run.pending_approval = None
    run.human_request_reason = ""
    _apply_pinned_facts(run, p.get("pinned_facts"))
    if p.get("system_prompt"):
        run.system_prompt = str(p["system_prompt"])
    if isinstance(p.get("tools"), list):
        run.tools = [str(t) for t in p["tools"]]
    if p.get("prompt"):
        run.user_prompt = str(p["prompt"])
        _maybe_update_thread_title(threads, run.thread_id, run.user_prompt)


def _apply_user_message(
    run: RunView, event: RunEvent, p: dict[str, Any], threads: dict[str, ThreadView]
) -> None:
    text = str(p.get("text", ""))
    raw_att = p.get("attachments")
    attachments: list[AttachmentView] = []
    if isinstance(raw_att, list):
        for item in raw_att:
            if isinstance(item, dict):
                try:
                    attachments.append(AttachmentView.model_validate(item))
                except Exception:
                    continue
    if not text and not attachments:
        return
    if text:
        run.user_prompt = text
        _maybe_update_thread_title(threads, run.thread_id, text)
    run.timeline.append(
        TimelineEntry(
            seq=event.seq,
            kind=event.kind.value,
            turn=int(p.get("turn", 0)),
            role="user",
            text=text,
            attachments=attachments,
            timestamp=event.timestamp,
        )
    )


def _apply_control_events(run: RunView, event: RunEvent, p: dict[str, Any]) -> None:
    kind = event.kind
    if kind == EventKind.ARTIFACT_CREATED:
        art_kind = str(p.get("kind", "text"))
        art_data = dict(p.get("data", {})) if isinstance(p.get("data"), dict) else {}
        if art_kind == "context.compacted":
            run.context.compactions += 1
            return
        if art_kind == "mission":
            try:
                run.mission = MissionView.model_validate(art_data)
            except Exception:
                pass
            return
        run.artifacts.append(
            ArtifactView(
                id=str(p.get("artifact_id", "")),
                kind=art_kind,
                title=str(p.get("title", "")),
                path=str(p.get("path", "")),
                data=art_data,
            )
        )
    elif kind == EventKind.APPROVAL_REQUESTED:
        run.status = "waiting_approval"
        run.pending_approval = ApprovalView(
            approval_id=str(p.get("approval_id", "")),
            run_id=event.run_id,
            call_id=str(p.get("call_id", "")),
            tool=str(p.get("tool", "")),
            reason=str(p.get("reason", "")),
            risk=str(p.get("risk", "medium")),
        )
    elif kind == EventKind.HUMAN_REQUESTED:
        run.status = "need_human"
        run.human_request_reason = str(p.get("reason", ""))
    elif kind == EventKind.STEER_RECEIVED:
        run.timeline.append(
            TimelineEntry(
                seq=event.seq,
                kind=kind.value,
                turn=int(p.get("turn", run.turn)),
                role="user",
                text=str(p.get("text", "")),
                timestamp=event.timestamp,
            )
        )
    elif kind == EventKind.ERROR_RAISED:
        run.error = str(p.get("message", ""))
    elif kind == EventKind.RUN_FINISHED:
        run.status = str(p.get("status", "completed"))
        outcome = p.get("outcome")
        run.outcome = str(outcome) if outcome is not None else None
        if run.status == "completed" or run.outcome == "success":
            run.error = ""


def _reduce_run_event(
    run: RunView, event: RunEvent, threads: dict[str, ThreadView]
) -> None:
    p = event.payload
    kind = event.kind
    if kind == EventKind.RUN_STARTED:
        _apply_run_started(run, event, p, threads)
    elif kind == EventKind.USER_MESSAGE:
        _apply_user_message(run, event, p, threads)
    elif kind == EventKind.TURN_STARTED:
        run.turn = int(p.get("turn", run.turn))
        run.streaming_text = ""
    elif kind == EventKind.CONTEXT_BUILT:
        _apply_context_built(run, p)
    elif kind == EventKind.MODEL_DELTA:
        run.streaming_text += str(p.get("text", ""))
    elif kind == EventKind.MODEL_COMPLETED:
        _apply_model_completed(run, event, p, threads)
    elif kind == EventKind.TOOL_STARTED:
        _apply_tool_started(run, p, event.timestamp)
    elif kind == EventKind.TOOL_COMPLETED:
        _apply_tool_completed(run, event, p)
    else:
        _apply_control_events(run, event, p)


def _maybe_update_thread_title(
    threads: dict[str, ThreadView], thread_id: str, candidate: str
) -> None:
    thread = threads.get(thread_id)
    summary = _summarize_title(candidate)
    if thread is not None and summary and thread.title in {"", "New Session", "Session"}:
        thread.title = summary


def _apply_context_built(run: RunView, p: dict[str, Any]) -> None:
    ctx = run.context
    ctx.estimated_tokens = int(p.get("estimated_tokens", ctx.estimated_tokens))
    ctx.context_window_tokens = int(p.get("context_window_tokens", ctx.context_window_tokens))
    ctx.last_real_input_tokens = int(p.get("last_real_input_tokens", ctx.last_real_input_tokens))
    ctx.last_cached_tokens = int(p.get("last_cached_tokens", ctx.last_cached_tokens))
    _update_occupancy(run)
    ctx.decayed_images = int(p.get("decayed_images", ctx.decayed_images))
    if p.get("l2_cleared", 0) or p.get("l3_folded", False):
        ctx.compactions += 1
    _apply_pinned_facts(run, p.get("pinned_facts"))
    if ctx.last_real_input_tokens > 0:
        ctx.cache_hit_pct = round((ctx.last_cached_tokens / ctx.last_real_input_tokens) * 100.0, 1)


def _update_occupancy(run: RunView) -> None:
    ctx = run.context
    ctx.occupancy_pct = round(100 * (ctx.last_real_input_tokens or ctx.estimated_tokens) / max(1, ctx.context_window_tokens), 1)


def _apply_pinned_facts(run: RunView, facts: Any) -> None:
    if isinstance(facts, list):
        for raw_fact in facts:
            if isinstance(raw_fact, str):
                fact = raw_fact.strip()
                if fact and fact not in run.context.pinned_facts:
                    run.context.pinned_facts.append(fact)


def _apply_model_completed(
    run: RunView, event: RunEvent, p: dict[str, Any], threads: dict[str, ThreadView]
) -> None:
    final_msg = str(p.get("text") or run.streaming_text)
    reasoning = str(p.get("reasoning_summary", ""))
    if final_msg or reasoning:
        run.timeline.append(
            TimelineEntry(
                seq=event.seq,
                kind=event.kind.value,
                turn=int(p.get("turn", run.turn)),
                role="assistant",
                text=final_msg,
                reasoning_summary=reasoning,
                timestamp=event.timestamp,
            )
        )
        if final_msg:
            run.final_text = final_msg
            _maybe_update_thread_title(threads, run.thread_id, final_msg)
        run.streaming_text = ""
    usage = p.get("usage")
    if isinstance(usage, dict):
        inp = int(usage.get("input", 0))
        cached = int(usage.get("cached", 0))
        run.context.total_tokens += inp + int(usage.get("output", 0))
        if inp > 0:
            run.context.last_real_input_tokens = inp
            run.context.last_cached_tokens = cached
            run.context.cache_hit_pct = round((cached / inp) * 100.0, 1)
            _update_occupancy(run)


def _apply_tool_started(run: RunView, p: dict[str, Any], timestamp: str) -> None:
    call_id = str(p.get("call_id", ""))
    name = str(p.get("tool", ""))
    raw_args = p.get("arguments")
    args = dict(raw_args) if isinstance(raw_args, dict) else {}
    run.tool_calls.append(
        ToolCallView(call_id=call_id, name=name, status="running", arguments=args, started_at=timestamp)
    )


_MAX_UI_TOOL_OUTPUT_CHARS = 32_768
_UI_TRUNCATION_NOTE = "\n... [truncated in live UI state; full output stored in run events]"


def _bound_ui_output(text: str) -> str:
    if len(text) <= _MAX_UI_TOOL_OUTPUT_CHARS:
        return text
    return text[:_MAX_UI_TOOL_OUTPUT_CHARS - len(_UI_TRUNCATION_NOTE)] + _UI_TRUNCATION_NOTE


def _apply_tool_completed(run: RunView, event: RunEvent, p: dict[str, Any]) -> None:
    call_id = str(p.get("call_id", ""))
    is_error = bool(p.get("is_error", False))
    preview = str(p.get("preview", ""))[:500]
    output = _bound_ui_output(str(p.get("output", preview)))
    duration_ms = int(p.get("duration_ms", 0))
    args: dict[str, Any] = {}
    for tc in reversed(run.tool_calls):
        if tc.call_id == call_id:
            tc.status = "error" if is_error else "completed"
            tc.is_error = is_error
            tc.preview = preview
            tc.output = output
            tc.duration_ms = duration_ms
            args = tc.arguments
            break
    run.timeline.append(
        TimelineEntry(
            seq=event.seq,
            kind=event.kind.value,
            turn=run.turn,
            role="tool",
            text=preview,
            tool_name=str(p.get("tool", "")),
            call_id=call_id,
            arguments=args,
            output=output,
            duration_ms=duration_ms,
            is_error=is_error,
            timestamp=event.timestamp,
        )
    )
