"""AI Debug Bridge: redacted UI telemetry storage, projection diffing, and semantic UI action dispatch."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

from nanotask.core import new_id, utc_now_iso
from nanotask.platform import SecretRedactor
from nanotask.server.protocol import DebugTelemetry, UIStateSnapshot

ActionSender = Callable[[str, dict[str, Any]], Awaitable[bool]]


class DebugBridge:
    """Allows CLI / AI assistants to inspect live frontend state & dispatch semantic actions without Playwright."""

    def __init__(self, *, known_secrets: tuple[str, ...] = ()) -> None:
        self._redactor = SecretRedactor(known_secrets=known_secrets)
        self._latest: DebugTelemetry | None = None
        self._pending_acks: dict[str, asyncio.Future[dict[str, Any]]] = {}

    @property
    def latest_telemetry(self) -> DebugTelemetry | None:
        return self._latest

    def record_telemetry(self, raw: dict[str, Any]) -> DebugTelemetry:
        scrubbed = self._redactor.redact_value(raw)
        if not isinstance(scrubbed, dict):
            scrubbed = {}
        scrubbed.setdefault("timestamp", utc_now_iso())
        telemetry = DebugTelemetry.model_validate(scrubbed)
        self._latest = telemetry
        return telemetry

    def resolve_action_ack(self, request_id: str, payload: dict[str, Any]) -> None:
        fut = self._pending_acks.pop(request_id, None)
        if fut is not None and not fut.done():
            scrubbed = self._redactor.redact_value(payload)
            fut.set_result(scrubbed if isinstance(scrubbed, dict) else {})

    async def dispatch_action(
        self,
        action: dict[str, Any],
        sender: ActionSender,
        *,
        timeout: float = 5.0,
    ) -> dict[str, Any]:
        req_id = new_id("dbg")
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[dict[str, Any]] = loop.create_future()
        self._pending_acks[req_id] = fut
        try:
            sent = await sender(req_id, action)
            if not sent:
                raise RuntimeError("no live UI client connected to Debug Bridge")
            return await asyncio.wait_for(fut, timeout=timeout)
        finally:
            self._pending_acks.pop(req_id, None)

    def build_report(
        self, authoritative: UIStateSnapshot, *, include_diff: bool = False
    ) -> dict[str, Any]:
        report: dict[str, Any] = {
            "authoritative": self._redactor.redact_value(authoritative.model_dump(mode="json")),
            "client_connected": self._latest is not None,
            "telemetry": self._latest.model_dump(mode="json") if self._latest is not None else None,
        }
        if include_diff:
            report["diff"] = self._compute_diff(authoritative)
        return report

    def _compute_diff(self, auth: UIStateSnapshot) -> dict[str, Any]:
        if self._latest is None:
            return {"in_sync": False, "reason": "no client telemetry received"}
        mismatches: list[dict[str, Any]] = []
        if self._latest.client_seq != auth.seq:
            mismatches.append(
                {"field": "seq", "server": auth.seq, "client": self._latest.client_seq}
            )
        if self._latest.active_run_id != auth.active_run_id:
            mismatches.append(
                {
                    "field": "active_run_id",
                    "server": auth.active_run_id,
                    "client": self._latest.active_run_id,
                }
            )
        client_run_count = self._latest.store_summary.get("run_count")
        if client_run_count is not None and int(client_run_count) != len(auth.runs):
            mismatches.append(
                {"field": "run_count", "server": len(auth.runs), "client": int(client_run_count)}
            )
        return {
            "in_sync": not mismatches and not self._latest.window_errors,
            "mismatches": mismatches,
            "window_error_count": len(self._latest.window_errors),
            "console_error_count": len(self._latest.console_errors),
        }
