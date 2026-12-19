"""Living Mission Ledger: phase-level progress, verified discoveries, dead ends, and dynamic replanning."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass(slots=True)
class MissionPhase:
    id: str
    title: str
    status: str = "planned"  # planned | in_progress | completed | skipped
    objective: str = ""
    outcome: str = ""

    def to_dict(self) -> dict[str, str]:
        return {
            "id": self.id,
            "title": self.title,
            "status": self.status,
            "objective": self.objective,
            "outcome": self.outcome,
        }


@dataclass(slots=True)
class MissionDiscovery:
    id: str
    fact: str
    evidence: str = ""
    status: str = "verified"  # verified | hypothesis

    def to_dict(self) -> dict[str, str]:
        return {
            "id": self.id,
            "fact": self.fact,
            "evidence": self.evidence,
            "status": self.status,
        }


@dataclass(slots=True)
class MissionLedger:
    goal: str = ""
    phases: list[MissionPhase] = field(default_factory=list)
    discoveries: list[MissionDiscovery] = field(default_factory=list)
    dead_ends: list[str] = field(default_factory=list)
    open_questions: list[str] = field(default_factory=list)
    replan_log: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "goal": self.goal,
            "phases": [p.to_dict() for p in self.phases],
            "discoveries": [d.to_dict() for d in self.discoveries],
            "dead_ends": list(self.dead_ends),
            "open_questions": list(self.open_questions),
            "replan_log": list(self.replan_log),
        }

    @classmethod
    def from_dict(cls, raw: Any) -> MissionLedger:
        if not isinstance(raw, dict):
            return cls()
        phases = [
            MissionPhase(
                id=str(p.get("id") or f"p{i}"),
                title=str(p.get("title") or "").strip(),
                status=_norm_phase_status(p.get("status")),
                objective=str(p.get("objective") or "").strip(),
                outcome=str(p.get("outcome") or "").strip(),
            )
            for i, p in enumerate(raw.get("phases") or [], start=1)
            if isinstance(p, dict) and str(p.get("title") or "").strip()
        ]
        discoveries = [
            MissionDiscovery(
                id=str(d.get("id") or f"d{i}"),
                fact=str(d.get("fact") or "").strip(),
                evidence=str(d.get("evidence") or "").strip(),
                status="hypothesis" if str(d.get("status") or "").lower() == "hypothesis" else "verified",
            )
            for i, d in enumerate(raw.get("discoveries") or [], start=1)
            if isinstance(d, dict) and str(d.get("fact") or "").strip()
        ]
        return cls(
            goal=str(raw.get("goal") or "").strip(),
            phases=phases,
            discoveries=discoveries,
            dead_ends=[str(x).strip() for x in (raw.get("dead_ends") or []) if str(x).strip()],
            open_questions=[str(x).strip() for x in (raw.get("open_questions") or []) if str(x).strip()],
            replan_log=[str(x).strip() for x in (raw.get("replan_log") or []) if str(x).strip()],
        )

    def is_empty(self) -> bool:
        return not (
            self.goal
            or self.phases
            or self.discoveries
            or self.dead_ends
            or self.open_questions
        )


def _norm_phase_status(val: Any) -> str:
    s = str(val or "planned").strip().lower().replace(" ", "_")
    if s in {"planned", "in_progress", "completed", "skipped"}:
        return s
    if s in {"pending", "todo"}:
        return "planned"
    if s in {"done", "finished"}:
        return "completed"
    if s == "active":
        return "in_progress"
    return "planned"


def _parse_json_or_list(raw: Any) -> list[Any]:
    if isinstance(raw, list):
        return raw
    if isinstance(raw, str) and raw.strip():
        stripped = raw.strip()
        if stripped.startswith("["):
            try:
                loaded = json.loads(stripped)
                if isinstance(loaded, list):
                    return loaded
            except ValueError:
                pass
        return [ln.strip() for ln in stripped.splitlines() if ln.strip()]
    return []


_PHASE_TAG = re.compile(
    r"\[\s*(done|completed|in[ _]progress|active|skipped|planned)\s*\]", re.IGNORECASE,
)


def _parse_phases(phases: Any) -> list[MissionPhase]:
    parsed: list[MissionPhase] = []
    for idx, item in enumerate(_parse_json_or_list(phases)[:30], start=1):
        if isinstance(item, dict) and str(item.get("title") or "").strip():
            parsed.append(
                MissionPhase(
                    id=str(item.get("id") or f"p{idx}"),
                    title=str(item.get("title")).strip(),
                    status=_norm_phase_status(item.get("status")),
                    objective=str(item.get("objective") or "").strip(),
                    outcome=str(item.get("outcome") or "").strip(),
                )
            )
        elif isinstance(item, str) and item.strip():
            tag = _PHASE_TAG.search(item)
            title = " ".join(_PHASE_TAG.sub("", item).split())
            if title:
                parsed.append(MissionPhase(
                    id=f"p{idx}", title=title, status=_norm_phase_status(tag.group(1) if tag else None),
                ))
    return parsed


def _fill_outcomes(phases: list[MissionPhase], previous: dict[str, MissionPhase], summary: str) -> None:
    if len(summary) > 300:
        summary = summary[:299].rstrip() + "…"
    for phase in phases:
        if phase.status != "completed" or phase.outcome:
            continue
        before = previous.get(phase.id)
        phase.outcome = before.outcome if before is not None and before.status == "completed" else summary


def apply_mission_update(
    ledger: MissionLedger,
    *,
    goal: str | None = None,
    phases: Any = None,
    add_discoveries: Any = None,
    add_dead_ends: Any = None,
    open_questions: Any = None,
    replan_reason: str = "",
    fold_summary: str = "",
) -> MissionLedger:
    """Apply an incremental or full dynamic replan update to a MissionLedger in-place."""
    if goal is not None and goal.strip():
        ledger.goal = goal.strip()

    previous = {phase.id: phase for phase in ledger.phases}
    discovery_count = len(ledger.discoveries)
    if phases is not None:
        parsed_phases = _parse_phases(phases)
        if parsed_phases:
            ledger.phases = parsed_phases

    if add_discoveries is not None:
        existing_facts = {d.fact.casefold() for d in ledger.discoveries}
        for item in _parse_json_or_list(add_discoveries):
            if isinstance(item, dict):
                fact = str(item.get("fact") or "").strip()
                evidence = str(item.get("evidence") or "").strip()
                status = "hypothesis" if str(item.get("status") or "").lower() == "hypothesis" else "verified"
            else:
                fact = str(item).strip()
                evidence = ""
                status = "verified"
            if fact and fact.casefold() not in existing_facts:
                existing_facts.add(fact.casefold())
                ledger.discoveries.append(
                    MissionDiscovery(
                        id=f"d{len(ledger.discoveries) + 1}",
                        fact=fact,
                        evidence=evidence,
                        status=status,
                    )
                )

    summary = " ".join(fold_summary.split()) or "; ".join(
        d.fact for d in ledger.discoveries[discovery_count:] if d.status == "verified"
    )
    _fill_outcomes(ledger.phases, previous, summary)

    if add_dead_ends is not None:
        existing_dead = {x.casefold() for x in ledger.dead_ends}
        for item in _parse_json_or_list(add_dead_ends):
            text = str(item).strip()
            if text and text.casefold() not in existing_dead:
                existing_dead.add(text.casefold())
                ledger.dead_ends.append(text)

    if open_questions is not None:
        ledger.open_questions = [
            str(q).strip() for q in _parse_json_or_list(open_questions) if str(q).strip()
        ][:20]

    if replan_reason.strip():
        ledger.replan_log.append(replan_reason.strip())
        ledger.replan_log = ledger.replan_log[-12:]

    return ledger


def render_mission_summary(ledger: MissionLedger) -> str:
    """Render a compact, high-signal Markdown block for Block 2 ephemeral tail & handoffs."""
    if ledger.is_empty():
        return ""
    lines = ["[Living Mission Ledger]"]
    if ledger.goal:
        lines.append(f"Goal: {ledger.goal}")
    if ledger.phases:
        lines.append("Phases:")
        for p in ledger.phases:
            tag = {"completed": "DONE", "in_progress": "ACTIVE", "skipped": "SKIP"}.get(
                p.status, "NEXT"
            )
            detail = p.outcome if p.status == "completed" and p.outcome else p.objective
            suffix = f" — {detail}" if detail else ""
            lines.append(f"  - [{tag}] ({p.id}) {p.title}{suffix}")
    if ledger.discoveries:
        lines.append("Verified Discoveries & Hypotheses:")
        for d in ledger.discoveries[-20:]:
            ev = f" [evidence: {d.evidence}]" if d.evidence else ""
            lines.append(f"  - ({d.status}) {d.fact}{ev}")
    if ledger.dead_ends:
        lines.append("Ruled-Out Dead Ends (DO NOT REPEAT):")
        for de in ledger.dead_ends[-12:]:
            lines.append(f"  - {de}")
    if ledger.open_questions:
        lines.append("Open Questions:")
        for q in ledger.open_questions[-8:]:
            lines.append(f"  - {q}")
    return "\n".join(lines)


def save_mission_ledger(artifacts_dir: Path | None, run_id: str, ledger: MissionLedger) -> Path | None:
    if artifacts_dir is None:
        return None
    artifacts_dir.mkdir(parents=True, exist_ok=True)
    path = artifacts_dir / f"{run_id}_mission.json"
    path.write_text(json.dumps(ledger.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    return path
