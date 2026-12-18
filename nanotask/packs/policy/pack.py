"""PolicyPack: rule-based Allow/Deny/Ask governance + bidirectional secret redaction."""

from __future__ import annotations

from collections.abc import Iterable

from nanotask.core import BaseHook, HookDecision, PackRegistrar, RunState, ToolCall
from nanotask.packs.policy.privacy import PrivacyHook
from nanotask.packs.policy.rules import PolicyAction, PolicyEngine, PolicyRule


class _PolicyHook(BaseHook):
    name = "tool_policy"
    priority = 15

    def __init__(self, engine: PolicyEngine) -> None:
        self.engine = engine

    async def before_tool(self, state: RunState, call: ToolCall) -> HookDecision:
        action, reason, risk = self.engine.evaluate(call)
        if action == "allow":
            return HookDecision.allow()
        if action == "deny":
            return HookDecision.deny(reason)
        return HookDecision.pause_for_approval(reason, risk=risk)


class PolicyPack:
    name = "policy"
    version = "2.0.0"
    dependencies: tuple[str, ...] = ()

    def __init__(
        self,
        *,
        rules: Iterable[PolicyRule] = (),
        deny_tools: Iterable[str] = (),
        ask_tools: Iterable[str] = (),
        default_action: PolicyAction = "allow",
        redact_secrets: bool = True,
        known_secrets: tuple[str, ...] = (),
        entropy_scan: bool = True,
    ) -> None:
        combined: list[PolicyRule] = list(rules)
        for pattern in deny_tools:
            combined.append(PolicyRule(tool_pattern=pattern, action="deny", reason=f"tool '{pattern}' is denied"))
        for pattern in ask_tools:
            combined.append(PolicyRule(tool_pattern=pattern, action="ask", risk="high", reason=f"tool '{pattern}' requires approval"))
        self.engine = PolicyEngine(combined, default_action=default_action)
        self.redact_secrets = redact_secrets
        self.known_secrets = known_secrets
        self.entropy_scan = entropy_scan

    def register(self, registrar: PackRegistrar) -> None:
        registrar.add_hook(_PolicyHook(self.engine))
        if self.redact_secrets:
            registrar.add_hook(
                PrivacyHook(known_secrets=self.known_secrets, entropy_scan=self.entropy_scan)
            )
