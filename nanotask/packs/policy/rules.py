"""Declarative Allow / Deny / Ask tool policy rules."""

from __future__ import annotations

import fnmatch
import json
import re
from dataclasses import dataclass
from typing import Literal

from nanotask.core import ToolCall

PolicyAction = Literal["allow", "deny", "ask"]


@dataclass(frozen=True, slots=True)
class PolicyRule:
    tool_pattern: str
    action: PolicyAction
    arg_regex: str = ""
    risk: str = "medium"
    reason: str = ""

    def matches(self, call: ToolCall) -> bool:
        if not fnmatch.fnmatch(call.name, self.tool_pattern):
            return False
        if not self.arg_regex:
            return True
        serialized = json.dumps(call.arguments, ensure_ascii=False, sort_keys=True)
        return re.search(self.arg_regex, serialized) is not None


class PolicyEngine:
    """Evaluates ordered rules (first match wins); falls back to explicit default action."""

    def __init__(
        self,
        rules: list[PolicyRule] | None = None,
        *,
        default_action: PolicyAction = "allow",
    ) -> None:
        self.rules = list(rules or ())
        self.default_action: PolicyAction = default_action

    def evaluate(self, call: ToolCall) -> tuple[PolicyAction, str, str]:
        for rule in self.rules:
            if rule.matches(call):
                reason = rule.reason or f"matched policy rule '{rule.tool_pattern}'"
                return rule.action, reason, rule.risk
        return self.default_action, f"default policy ({self.default_action})", "low"
