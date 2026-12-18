"""Generic lazy SKILL.md catalog: frontmatter parsing, search, and budgeted SHA-256 loading."""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class SkillEntry:
    name: str
    path: Path
    description: str = ""
    tags: tuple[str, ...] = ()


def parse_skill_frontmatter(path: Path) -> SkillEntry:
    text = path.read_text(encoding="utf-8", errors="replace")
    meta: dict[str, str] = {}
    if text.startswith("---"):
        parts = text.split("---", 2)
        if len(parts) >= 3:
            for line in parts[1].splitlines():
                if ":" not in line:
                    continue
                k, v = line.split(":", 1)
                meta[k.strip().casefold()] = v.strip().strip("\"'")
    name = meta.get("name") or path.parent.name
    desc = meta.get("description", "")
    raw_tags = meta.get("tags", "")
    tags = tuple(t.strip() for t in raw_tags.strip("[]").split(",") if t.strip())
    return SkillEntry(name=name, path=path.resolve(), description=desc, tags=tags)


class SkillLibrary:
    """Indexes SKILL.md metadata without eagerly reading instruction bodies."""

    def __init__(self, paths: Sequence[str | Path] | None = None) -> None:
        self._entries: dict[str, SkillEntry] = {}
        for item in paths or ():
            self.add_path(item)

    def add_path(self, path: str | Path) -> list[SkillEntry]:
        p = Path(path).expanduser().resolve()
        added: list[SkillEntry] = []
        if p.is_file() and p.name.casefold() == "skill.md":
            entry = parse_skill_frontmatter(p)
            self._entries[entry.name] = entry
            added.append(entry)
        elif p.is_dir():
            for skill_file in sorted(p.rglob("SKILL.md")):
                entry = parse_skill_frontmatter(skill_file)
                self._entries[entry.name] = entry
                added.append(entry)
        return added

    def list_all(self) -> list[SkillEntry]:
        return list(self._entries.values())

    def get(self, name: str) -> SkillEntry | None:
        return self._entries.get(name)

    def search(self, query: str) -> list[SkillEntry]:
        q = query.strip().casefold()
        if not q:
            return self.list_all()
        hits: list[SkillEntry] = []
        for entry in self._entries.values():
            haystack = " ".join((entry.name, entry.description, " ".join(entry.tags))).casefold()
            if q in haystack:
                hits.append(entry)
        return hits

    def load_body(self, name: str, *, max_chars: int) -> tuple[str, str]:
        entry = self._entries.get(name)
        if entry is None:
            raise KeyError(f"unknown skill: {name}")
        text = entry.path.read_text(encoding="utf-8")
        if len(text) > max_chars:
            raise ValueError(f"skill '{name}' exceeds per-load char budget ({len(text)} > {max_chars})")
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        return text, digest
