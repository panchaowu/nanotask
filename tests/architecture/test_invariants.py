"""Architectural invariants enforced on every commit and CI run.

See docs/REFACTOR-PLAN-V2.md Section 2 (Anti-Rot Invariants).
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / "nanotask"
CORE_DIR = ROOT / "core"

MAX_CORE_FILES = 12
MAX_CORE_CODE_LINES = 1800

ALLOWED_LAYER_IMPORTS: dict[str, set[str]] = {
    "core": {"core"},
    "platform": {"core", "platform"},
    "providers": {"core", "platform", "providers"},
    "storage": {"core", "platform", "storage"},
    "packs": {"core", "platform", "packs"},
    "app": {"core", "platform", "providers", "storage", "packs", "app"},
    "server": {"core", "platform", "providers", "storage", "packs", "app", "server"},
    "cli": {"core", "platform", "providers", "storage", "packs", "app", "server", "cli"},
}

FORBIDDEN_PLATFORM_MODULES = frozenset({"msvcrt", "fcntl", "winreg", "termios", "pty"})
FORBIDDEN_PLATFORM_ATTRS = frozenset({
    ("os", "name"),
    ("sys", "platform"),
    ("ctypes", "windll"),
})

NON_CONCRETE_BASE_NAMES = frozenset({
    "Protocol",
    "Generic",
    "Enum",
    "StrEnum",
    "IntEnum",
    "ABC",
    "Exception",
    "RuntimeError",
    "ValueError",
    "BaseModel",
})


def _python_files(directory: Path = ROOT) -> list[Path]:
    if not directory.exists():
        return []
    return sorted(p for p in directory.rglob("*.py") if "__pycache__" not in p.parts)


def _layer_of(path: Path) -> str | None:
    rel = path.relative_to(ROOT)
    return rel.parts[0] if len(rel.parts) > 1 else None


def _pack_name_of(path: Path) -> str | None:
    rel = path.relative_to(ROOT)
    if len(rel.parts) >= 3 and rel.parts[0] == "packs":
        return rel.parts[1]
    return None


def _imported_modules(tree: ast.AST) -> list[tuple[str, list[str]]]:
    results: list[tuple[str, list[str]]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                results.append((alias.name, []))
        elif isinstance(node, ast.ImportFrom) and node.module:
            results.append((node.module, [a.name for a in node.names]))
    return results


def _non_empty_code_lines(path: Path) -> int:
    count = 0
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith("#"):
            count += 1
    return count


def test_rule_1_zero_mixins() -> None:
    """Forbid Mixin classes and multi-concrete-base inheritance."""
    offenders: list[str] = []
    for path in _python_files():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.ClassDef):
                continue
            if "mixin" in node.name.casefold():
                offenders.append(f"{path.relative_to(ROOT)}: forbidden Mixin class {node.name}")
            concrete_bases: list[str] = []
            for base in node.bases:
                if isinstance(base, ast.Name):
                    base_name = base.id
                elif isinstance(base, ast.Attribute):
                    base_name = base.attr
                elif isinstance(base, ast.Subscript):
                    if isinstance(base.value, ast.Name):
                        base_name = base.value.id
                    elif isinstance(base.value, ast.Attribute):
                        base_name = base.value.attr
                    else:
                        base_name = ""
                else:
                    base_name = ""
                if base_name and base_name not in NON_CONCRETE_BASE_NAMES:
                    concrete_bases.append(base_name)
            if len(concrete_bases) > 1:
                offenders.append(
                    f"{path.relative_to(ROOT)}: class {node.name} inherits multiple concrete bases {concrete_bases}"
                )
    assert not offenders, "\n".join(offenders)


def test_rule_2_microkernel_budget_and_stdlib_only() -> None:
    """Keep nanotask/core/ minimal (<= 12 files, <= 1800 code lines) and stdlib-only."""
    core_files = _python_files(CORE_DIR)
    assert len(core_files) <= MAX_CORE_FILES, (
        f"nanotask/core/ has {len(core_files)} files (limit {MAX_CORE_FILES})"
    )
    total_lines = sum(_non_empty_code_lines(p) for p in core_files)
    assert total_lines <= MAX_CORE_CODE_LINES, (
        f"nanotask/core/ has {total_lines} code lines (limit {MAX_CORE_CODE_LINES})"
    )

    stdlib = sys.stdlib_module_names
    forbidden: list[str] = []
    for path in core_files:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for mod, _ in _imported_modules(tree):
            top = mod.split(".")[0]
            if top == "nanotask":
                parts = mod.split(".")
                if len(parts) < 2 or parts[1] != "core":
                    forbidden.append(f"{path.relative_to(ROOT)} imports non-core {mod}")
            elif top not in stdlib and top != "__future__":
                forbidden.append(f"{path.relative_to(ROOT)} imports third-party {mod}")
    assert not forbidden, "\n".join(forbidden)


def test_rule_3_single_platform_boundary() -> None:
    """OS/platform branching is only allowed inside nanotask/platform/."""
    offenders: list[str] = []
    for path in _python_files():
        if _layer_of(path) == "platform":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for mod, _ in _imported_modules(tree):
            if mod.split(".")[0] in FORBIDDEN_PLATFORM_MODULES:
                offenders.append(f"{path.relative_to(ROOT)} imports OS-specific module {mod}")
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
                if (node.value.id, node.attr) in FORBIDDEN_PLATFORM_ATTRS:
                    offenders.append(
                        f"{path.relative_to(ROOT)} accesses {node.value.id}.{node.attr} outside platform/"
                    )
    assert not offenders, "\n".join(offenders)


def test_rule_4_strict_dag_and_zero_cross_pack_imports() -> None:
    """Enforce top-down DAG dependencies and forbid packs from importing each other."""
    offenders: list[str] = []
    for path in _python_files():
        src_layer = _layer_of(path)
        if src_layer is None:
            continue
        allowed = ALLOWED_LAYER_IMPORTS.get(src_layer, set())
        src_pack = _pack_name_of(path)
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for mod, names in _imported_modules(tree):
            if not mod.startswith("nanotask."):
                continue
            parts = mod.split(".")
            dst_layer = parts[1]
            if dst_layer not in allowed:
                offenders.append(
                    f"{path.relative_to(ROOT)} ({src_layer}) -> forbidden import {mod} ({dst_layer})"
                )
            if src_pack is not None and dst_layer == "packs":
                dst_pack = parts[2] if len(parts) >= 3 else None
                if dst_pack is not None and dst_pack != src_pack:
                    offenders.append(
                        f"{path.relative_to(ROOT)} (pack {src_pack}) -> forbidden cross-pack import {mod}"
                    )
                if dst_pack is None:
                    for imported_name in names:
                        if imported_name != src_pack:
                            offenders.append(
                                f"{path.relative_to(ROOT)} (pack {src_pack}) -> forbidden import nanotask.packs.{imported_name}"
                            )
    assert not offenders, "\n".join(offenders)


def test_rule_5_init_files_declarative_only() -> None:
    """__init__.py files must only contain docstrings, imports, and assignments."""
    offenders: list[str] = []
    for path in _python_files():
        if path.name != "__init__.py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in tree.body:
            is_doc = isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
            allowed = isinstance(node, (ast.Import, ast.ImportFrom, ast.Assign, ast.AnnAssign))
            if not (allowed or is_doc):
                offenders.append(f"{path.relative_to(ROOT)} contains {type(node).__name__}")
                break
    assert not offenders, "\n".join(offenders)


def test_rule_6_no_private_cross_module_imports() -> None:
    """Never import private (_name) symbols across nanotask modules."""
    offenders: list[str] = []
    for path in _python_files():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("nanotask"):
                for alias in node.names:
                    if alias.name.startswith("_") and not alias.name.startswith("__"):
                        offenders.append(
                            f"{path.relative_to(ROOT)} imports private {node.module}.{alias.name}"
                        )
    assert not offenders, "\n".join(offenders)
