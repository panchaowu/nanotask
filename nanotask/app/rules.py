"""Workspace auto-discovery for AGENTS.md, .nanotask/rules/*.md, and .nanotask/skills/."""

from __future__ import annotations

from pathlib import Path

_MAX_RULE_CHARS = 16_000


def discover_workspace_rules(workspace: str | Path) -> list[tuple[str, str]]:
    """Return ordered (label, markdown_content) pairs from AGENTS.md and .nanotask/rules/*.md."""
    root = Path(workspace)
    if not root.is_dir():
        return []

    found: list[tuple[str, str]] = []
    budget = _MAX_RULE_CHARS

    candidates: list[tuple[str, Path]] = []
    agents_md = root / "AGENTS.md"
    if agents_md.is_file():
        candidates.append(("AGENTS.md", agents_md))

    rules_dir = root / ".nanotask" / "rules"
    if rules_dir.is_dir():
        for path in sorted(rules_dir.glob("*.md"), key=lambda p: p.name.casefold()):
            if path.is_file():
                candidates.append((f".nanotask/rules/{path.name}", path))

    for label, path in candidates:
        if budget <= 0:
            break
        try:
            text = path.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            continue
        if not text:
            continue
        if len(text) > budget:
            text = text[:budget] + "\n... (truncated)"
        found.append((label, text))
        budget -= len(text)

    return found


def discover_workspace_skill_dirs(workspace: str | Path) -> list[Path]:
    """Return workspace-local skill directories (e.g. .nanotask/skills) if present."""
    root = Path(workspace)
    if not root.is_dir():
        return []
    dirs: list[Path] = []
    local_skills = root / ".nanotask" / "skills"
    if local_skills.is_dir():
        dirs.append(local_skills)
    return dirs
