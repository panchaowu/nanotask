"""SkillsPack: constant-size lazy search_skills & load_skill meta-tools with run char budget."""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path

from nanotask.core import PackRegistrar, ToolContext, ToolResult, tool
from nanotask.packs.skills.library import SkillLibrary


class SkillsPack:
    name = "skills"
    version = "2.0.0"
    dependencies: tuple[str, ...] = ()

    def __init__(
        self,
        paths: Sequence[str | Path] = (),
        *,
        per_load_max_chars: int = 32_000,
        run_budget_chars: int = 64_000,
    ) -> None:
        self.library = SkillLibrary(list(paths))
        self.per_load_max_chars = per_load_max_chars
        self.run_budget_chars = run_budget_chars

    def register(self, registrar: PackRegistrar) -> None:
        library = self.library
        per_load = self.per_load_max_chars
        run_budget = self.run_budget_chars

        @tool(
            name="search_skills",
            description="Search available skills by keyword (metadata only; does not load bodies).",
            read_only=True,
            idempotent=True,
        )
        async def search_skills(query: str = "") -> str:
            hits = library.search(query)
            return json.dumps(
                [{"name": e.name, "description": e.description, "tags": list(e.tags)} for e in hits],
                ensure_ascii=False,
            )

        @tool(
            name="load_skill",
            description="Load a skill's SKILL.md instructions within the run skill character budget.",
            read_only=True,
        )
        async def load_skill(name: str, ctx: ToolContext) -> ToolResult:
            bucket = ctx.state.pack_data.setdefault("skills_loaded", {"chars": 0, "items": {}})
            try:
                body, digest = library.load_body(name, max_chars=per_load)
            except (KeyError, ValueError) as exc:
                return ToolResult.error(str(exc), call_id=ctx.call_id, name="load_skill")

            if name not in bucket["items"]:
                if int(bucket["chars"]) + len(body) > run_budget:
                    return ToolResult.error(
                        f"skill budget exceeded ({bucket['chars'] + len(body)} > {run_budget})",
                        call_id=ctx.call_id,
                        name="load_skill",
                    )
                bucket["chars"] = int(bucket["chars"]) + len(body)
                bucket["items"][name] = digest

            return ToolResult.ok(
                body,
                call_id=ctx.call_id,
                name="load_skill",
                metadata={"skill": name, "sha256": digest},
            )

        registrar.add_tool(search_skills)
        registrar.add_tool(load_skill)
