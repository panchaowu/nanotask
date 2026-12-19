"""First-class workspace snapshots & time-machine restore for BOTH Git and Non-Git workspaces.

- Git repos: uses isolated Shadow Index (`GIT_INDEX_FILE`) + `git write-tree` + hidden
  `refs/nanotask/checkpoints/<id>` — captures tracked, untracked, and shell-made changes
  without EVER touching `.git/index`, `HEAD`, `git log`, or `git stash list`.
- Non-Git directories: uses content-addressed deduplicated blobs (`blobs/<sha256>`) +
  JSON manifests — full byte-exact preview, restore, and undo-restore support!
"""

from __future__ import annotations

import asyncio
import difflib
import hashlib
import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from nanotask.core import ExecutionTarget, new_id, utc_now_iso
from nanotask.platform.paths import resolve_app_paths
from nanotask.platform.target import LocalTarget

SnapshotBackend = Literal["git", "cas"]

_EXCLUDED_DIRS = frozenset({
    ".git",
    "node_modules",
    "__pycache__",
    ".venv",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    "dist",
    "build",
    ".nanotask",
})
_MAX_CAS_FILE_BYTES = 10 * 1024 * 1024  # 10 MB per file guard for non-git CAS


@dataclass(frozen=True, slots=True)
class SnapshotRecord:
    snapshot_id: str
    backend: SnapshotBackend
    host_id: str
    workspace: str
    ref_or_path: str
    label: str
    created_at: str


@dataclass(frozen=True, slots=True)
class RestoreFileImpact:
    path: str
    action: Literal["modify", "restore", "delete"]
    added: int = 0
    removed: int = 0


@dataclass(frozen=True, slots=True)
class RestorePreview:
    snapshot_id: str
    backend: SnapshotBackend
    files: tuple[RestoreFileImpact, ...]


@dataclass(frozen=True, slots=True)
class RestoreOutcome:
    restored_snapshot_id: str
    undo_snapshot_id: str
    backend: SnapshotBackend
    modified_count: int
    restored_count: int
    deleted_count: int


class WorkspaceSnapshotManager:
    """Manages workspace snapshots & safe reversible restores across Git and Non-Git workspaces."""

    def __init__(self, storage_root: str | Path | None = None) -> None:
        base = Path(storage_root) if storage_root is not None else (resolve_app_paths().data_dir / "snapshots")
        self.root = base
        self.root.mkdir(parents=True, exist_ok=True)
        self._records: dict[str, SnapshotRecord] = {}
        self._load_index()

    def get_record(self, snapshot_id: str) -> SnapshotRecord | None:
        return self._records.get(snapshot_id)

    async def create_snapshot(
        self,
        target: ExecutionTarget,
        *,
        host_id: str = "local",
        label: str = "",
        snapshot_id: str | None = None,
    ) -> SnapshotRecord:
        snap_id = snapshot_id or new_id("snap")
        is_git = await self._is_git_repo(target)
        if is_git:
            ref = await self._git_create_snapshot(target, snap_id, label)
            rec = SnapshotRecord(
                snapshot_id=snap_id,
                backend="git",
                host_id=host_id,
                workspace=target.workspace,
                ref_or_path=ref,
                label=label,
                created_at=utc_now_iso(),
            )
        else:
            manifest_path = await self._cas_create_snapshot(target, snap_id)
            rec = SnapshotRecord(
                snapshot_id=snap_id,
                backend="cas",
                host_id=host_id,
                workspace=target.workspace,
                ref_or_path=str(manifest_path),
                label=label,
                created_at=utc_now_iso(),
            )
        self._records[snap_id] = rec
        self._save_index()
        return rec

    async def preview_restore(
        self, target: ExecutionTarget, snapshot_id: str
    ) -> RestorePreview:
        rec = self._require_record(snapshot_id)
        if rec.backend == "git":
            if not await self._is_git_repo(target):
                raise RuntimeError(
                    f"Snapshot '{snapshot_id}' belongs to Git workspace '{rec.workspace}', "
                    f"but current workspace '{target.workspace}' is not a Git repository."
                )
            impacts = await self._git_preview_restore(target, rec.ref_or_path)
            return RestorePreview(snapshot_id=snapshot_id, backend="git", files=tuple(impacts))
        impacts = await self._cas_preview_restore(target, Path(rec.ref_or_path))
        return RestorePreview(snapshot_id=snapshot_id, backend="cas", files=tuple(impacts))

    async def restore_snapshot(
        self, target: ExecutionTarget, snapshot_id: str
    ) -> RestoreOutcome:
        rec = self._require_record(snapshot_id)
        if rec.backend == "git" and not await self._is_git_repo(target):
            raise RuntimeError(
                f"Snapshot '{snapshot_id}' belongs to Git workspace '{rec.workspace}', "
                f"but current workspace '{target.workspace}' is not a Git repository."
            )
        # Safety Net: ALWAYS snapshot current state first so the restore itself is 1-click undoable!
        undo_rec = await self.create_snapshot(
            target,
            host_id=rec.host_id,
            label=f"pre-restore before {snapshot_id}",
            snapshot_id=new_id("undo"),
        )
        if rec.backend == "git":
            mod, rest, dele = await self._git_restore(target, rec.ref_or_path)
        else:
            mod, rest, dele = await self._cas_restore(target, Path(rec.ref_or_path))
        return RestoreOutcome(
            restored_snapshot_id=snapshot_id,
            undo_snapshot_id=undo_rec.snapshot_id,
            backend=rec.backend,
            modified_count=mod,
            restored_count=rest,
            deleted_count=dele,
        )

    # -- Git Shadow Index Backend -------------------------------------------

    async def _is_git_repo(self, target: ExecutionTarget) -> bool:
        res = await target.exec_command(["git", "rev-parse", "--is-inside-work-tree"], timeout=8.0)
        return res.exit_code == 0 and res.stdout.strip().lower() == "true"

    async def _git_write_shadow_tree(self, target: ExecutionTarget) -> str:
        """Capture exact working tree (tracked + untracked respecting .gitignore) into a Git tree SHA."""
        if isinstance(target, LocalTarget):
            fd, idx_path = tempfile.mkstemp(prefix="nt_idx_", suffix=".idx")
            os.close(fd)
            Path(idx_path).unlink(missing_ok=True)
            try:
                env = {"GIT_INDEX_FILE": idx_path}
                add_res = await target.exec_command(["git", "add", "-A"], env=env, timeout=20.0)
                if add_res.exit_code != 0:
                    raise RuntimeError(f"git shadow add failed: {add_res.stderr}")
                tree_res = await target.exec_command(["git", "write-tree"], env=env, timeout=15.0)
                if tree_res.exit_code != 0:
                    raise RuntimeError(f"git write-tree failed: {tree_res.stderr}")
                return tree_res.stdout.strip()
            finally:
                Path(idx_path).unlink(missing_ok=True)

        # Remote SSH target: single shell pipeline using remote /tmp index file
        cmd = (
            'TMP_IDX=$(mktemp /tmp/nt_idx_XXXXXX) && rm -f "$TMP_IDX" && '
            'trap \'rm -f "$TMP_IDX"\' EXIT && '
            'GIT_INDEX_FILE="$TMP_IDX" git add -A && '
            'GIT_INDEX_FILE="$TMP_IDX" git write-tree'
        )
        res = await target.exec_command(cmd, timeout=25.0)
        if res.exit_code != 0 or not res.stdout.strip():
            raise RuntimeError(f"remote git shadow tree failed: {res.stderr}")
        return res.stdout.strip().splitlines()[-1].strip()

    async def _git_create_snapshot(
        self, target: ExecutionTarget, snap_id: str, label: str
    ) -> str:
        tree_sha = await self._git_write_shadow_tree(target)
        msg = f"nanotask snapshot {snap_id}: {label[:120]}"
        c_res = await target.exec_command(["git", "commit-tree", tree_sha, "-m", msg], timeout=15.0)
        if c_res.exit_code != 0:
            raise RuntimeError(f"git commit-tree failed: {c_res.stderr}")
        commit_sha = c_res.stdout.strip()
        ref = f"refs/nanotask/checkpoints/{snap_id}"
        u_res = await target.exec_command(["git", "update-ref", ref, commit_sha], timeout=10.0)
        if u_res.exit_code != 0:
            raise RuntimeError(f"git update-ref failed: {u_res.stderr}")
        return ref

    async def _git_preview_restore(
        self, target: ExecutionTarget, target_ref: str
    ) -> list[RestoreFileImpact]:
        cur_tree = await self._git_write_shadow_tree(target)
        ns_res = await target.exec_command(
            ["git", "diff", "--name-status", cur_tree, target_ref], timeout=15.0
        )
        num_res = await target.exec_command(
            ["git", "diff", "--numstat", cur_tree, target_ref], timeout=15.0
        )
        stats: dict[str, tuple[int, int]] = {}
        for line in num_res.stdout.splitlines():
            parts = line.split("\t")
            if len(parts) >= 3:
                a = int(parts[0]) if parts[0].isdigit() else 0
                r = int(parts[1]) if parts[1].isdigit() else 0
                stats[parts[2].strip()] = (a, r)

        impacts: list[RestoreFileImpact] = []
        for line in ns_res.stdout.splitlines():
            parts = line.split("\t")
            if len(parts) < 2:
                continue
            code = parts[0].strip()
            path = parts[-1].strip().replace("\\", "/")
            added, removed = stats.get(path, (0, 0))
            if code.startswith("D"):
                action: Literal["modify", "restore", "delete"] = "delete"
            elif code.startswith("A"):
                action = "restore"
            else:
                action = "modify"
            impacts.append(RestoreFileImpact(path=path, action=action, added=added, removed=removed))
        return impacts

    async def _git_restore(
        self, target: ExecutionTarget, target_ref: str
    ) -> tuple[int, int, int]:
        impacts = await self._git_preview_restore(target, target_ref)
        to_delete = [i.path for i in impacts if i.action == "delete"]
        to_checkout = [i.path for i in impacts if i.action in {"modify", "restore"}]

        for rel in to_delete:
            st = await target.stat(rel)
            if st.exists and st.is_file:
                await target.delete_path(rel)

        if to_checkout:
            if isinstance(target, LocalTarget):
                fd, idx_path = tempfile.mkstemp(prefix="nt_rst_", suffix=".idx")
                os.close(fd)
                Path(idx_path).unlink(missing_ok=True)
                try:
                    env = {"GIT_INDEX_FILE": idx_path}
                    rt = await target.exec_command(["git", "read-tree", target_ref], env=env, timeout=15.0)
                    if rt.exit_code != 0:
                        raise RuntimeError(f"git read-tree failed: {rt.stderr}")
                    co = await target.exec_command(
                        ["git", "checkout-index", "-f", "--", *to_checkout], env=env, timeout=20.0
                    )
                    if co.exit_code != 0:
                        raise RuntimeError(f"git checkout-index failed: {co.stderr}")
                finally:
                    Path(idx_path).unlink(missing_ok=True)
            else:
                # Remote SSH restore without touching remote .git/index
                import shlex

                quoted_paths = " ".join(shlex.quote(p) for p in to_checkout)
                cmd = (
                    'TMP_IDX=$(mktemp /tmp/nt_rst_XXXXXX) && rm -f "$TMP_IDX" && '
                    'trap \'rm -f "$TMP_IDX"\' EXIT && '
                    f'GIT_INDEX_FILE="$TMP_IDX" git read-tree {shlex.quote(target_ref)} && '
                    f'GIT_INDEX_FILE="$TMP_IDX" git checkout-index -f -- {quoted_paths}'
                )
                res = await target.exec_command(cmd, timeout=25.0)
                if res.exit_code != 0:
                    raise RuntimeError(f"remote git restore failed: {res.stderr}")

        mod = sum(1 for i in impacts if i.action == "modify")
        rest = sum(1 for i in impacts if i.action == "restore")
        return mod, rest, len(to_delete)

    # -- Non-Git Content-Addressed Storage (CAS) Backend --------------------

    def _cas_blobs_dir(self) -> Path:
        blobs = self.root / "cas_blobs"
        blobs.mkdir(parents=True, exist_ok=True)
        return blobs

    def _cas_manifests_dir(self) -> Path:
        manifests = self.root / "cas_manifests"
        manifests.mkdir(parents=True, exist_ok=True)
        return manifests

    async def _scan_non_git_workspace(
        self, target: ExecutionTarget, *, store_blobs: bool
    ) -> tuple[dict[str, dict[str, Any]], set[str]]:
        """Walk workspace files safely, skipping excluded build dirs and files > 10MB."""
        blobs_dir = self._cas_blobs_dir()
        if isinstance(target, LocalTarget):
            return await asyncio.to_thread(
                _scan_local_cas, Path(target.workspace), blobs_dir, store_blobs
            )
        return await _scan_remote_cas(target, blobs_dir, store_blobs)

    async def _cas_create_snapshot(self, target: ExecutionTarget, snap_id: str) -> Path:
        files_map, skipped_large = await self._scan_non_git_workspace(target, store_blobs=True)
        manifest = {
            "snapshot_id": snap_id,
            "workspace": target.workspace,
            "created_at": utc_now_iso(),
            "files": files_map,
            "skipped_large": sorted(skipped_large),
        }
        path = self._cas_manifests_dir() / f"{snap_id}.json"
        path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        return path

    async def _cas_preview_restore(
        self, target: ExecutionTarget, manifest_path: Path
    ) -> list[RestoreFileImpact]:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        snap_files: dict[str, dict[str, Any]] = dict(manifest.get("files", {}))
        snap_skipped: set[str] = set(manifest.get("skipped_large", ()))
        cur_files, cur_skipped = await self._scan_non_git_workspace(target, store_blobs=False)
        protected_large = snap_skipped | cur_skipped
        blobs_dir = self._cas_blobs_dir()

        impacts: list[RestoreFileImpact] = []
        for path in sorted(set(cur_files) | set(snap_files)):
            if path in protected_large:
                continue
            in_cur = path in cur_files
            in_snap = path in snap_files
            if in_cur and not in_snap:
                impacts.append(RestoreFileImpact(path=path, action="delete"))
            elif in_snap and not in_cur:
                impacts.append(RestoreFileImpact(path=path, action="restore"))
            elif cur_files[path]["sha256"] != snap_files[path]["sha256"]:
                added, removed = await self._cas_line_diff_counts(
                    target, path, blobs_dir / str(snap_files[path]["sha256"])
                )
                impacts.append(
                    RestoreFileImpact(path=path, action="modify", added=added, removed=removed)
                )
        return impacts

    @staticmethod
    async def _cas_line_diff_counts(
        target: ExecutionTarget, rel_path: str, target_blob: Path
    ) -> tuple[int, int]:
        try:
            cur_raw = await target.read_bytes(rel_path, max_bytes=256_000)
            snap_raw = target_blob.read_bytes()
            if b"\x00" in cur_raw[:2048] or b"\x00" in snap_raw[:2048]:
                return 0, 0
            cur_lines = cur_raw.decode("utf-8", errors="replace").splitlines()
            snap_lines = snap_raw.decode("utf-8", errors="replace").splitlines()
            added = 0
            removed = 0
            for ln in difflib.unified_diff(cur_lines, snap_lines, n=0):
                if ln.startswith("+") and not ln.startswith("+++"):
                    added += 1
                elif ln.startswith("-") and not ln.startswith("---"):
                    removed += 1
            return added, removed
        except OSError:
            return 0, 0

    async def _cas_restore(
        self, target: ExecutionTarget, manifest_path: Path
    ) -> tuple[int, int, int]:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        snap_files: dict[str, dict[str, Any]] = dict(manifest.get("files", {}))
        impacts = await self._cas_preview_restore(target, manifest_path)
        blobs_dir = self._cas_blobs_dir()

        mod = 0
        rest = 0
        dele = 0
        for item in impacts:
            if item.action == "delete":
                await target.delete_path(item.path)
                dele += 1
            else:
                digest = str(snap_files[item.path]["sha256"])
                blob_path = blobs_dir / digest
                if not blob_path.exists():
                    raise FileNotFoundError(f"missing CAS blob {digest} for {item.path}")
                await target.write_bytes(item.path, blob_path.read_bytes())
                if item.action == "modify":
                    mod += 1
                else:
                    rest += 1
        return mod, rest, dele

    # -- Metadata Index Persistence -----------------------------------------

    def _index_path(self) -> Path:
        return self.root / "index.json"

    def _load_index(self) -> None:
        path = self._index_path()
        if not path.exists():
            return
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for sid, item in raw.items():
                    self._records[str(sid)] = SnapshotRecord(
                        snapshot_id=str(item["snapshot_id"]),
                        backend=item["backend"],
                        host_id=str(item["host_id"]),
                        workspace=str(item["workspace"]),
                        ref_or_path=str(item["ref_or_path"]),
                        label=str(item.get("label", "")),
                        created_at=str(item.get("created_at", "")),
                    )
        except (OSError, ValueError, KeyError):
            return

    def _save_index(self) -> None:
        payload = {
            sid: {
                "snapshot_id": r.snapshot_id,
                "backend": r.backend,
                "host_id": r.host_id,
                "workspace": r.workspace,
                "ref_or_path": r.ref_or_path,
                "label": r.label,
                "created_at": r.created_at,
            }
            for sid, r in self._records.items()
        }
        self._index_path().write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    def _require_record(self, snapshot_id: str) -> SnapshotRecord:
        rec = self._records.get(snapshot_id)
        if rec is None:
            raise KeyError(f"unknown snapshot_id: {snapshot_id}")
        return rec


def _scan_local_cas(
    ws_root: Path, blobs_dir: Path, store_blobs: bool
) -> tuple[dict[str, dict[str, Any]], set[str]]:
    files_map: dict[str, dict[str, Any]] = {}
    skipped_large: set[str] = set()
    for dirpath, dirnames, filenames in os.walk(ws_root):
        dirnames[:] = [d for d in dirnames if d not in _EXCLUDED_DIRS and not d.startswith(".")]
        for fname in filenames:
            full = Path(dirpath) / fname
            if full.is_symlink():
                continue
            try:
                st = full.stat()
            except OSError:
                continue
            rel = full.relative_to(ws_root).as_posix()
            if st.st_size > _MAX_CAS_FILE_BYTES:
                skipped_large.add(rel)
                continue
            try:
                data = full.read_bytes()
            except OSError:
                continue
            digest = hashlib.sha256(data).hexdigest()
            if store_blobs:
                blob = blobs_dir / digest
                if not blob.exists():
                    blob.write_bytes(data)
            files_map[rel] = {"sha256": digest, "size": len(data)}
    return files_map, skipped_large


async def _scan_remote_cas(
    target: ExecutionTarget, blobs_dir: Path, store_blobs: bool
) -> tuple[dict[str, dict[str, Any]], set[str]]:
    files_map: dict[str, dict[str, Any]] = {}
    skipped_large: set[str] = set()
    for rel in await target.glob("*"):
        norm = rel.replace("\\", "/").lstrip("./")
        if any(p in _EXCLUDED_DIRS or p.startswith(".") for p in norm.split("/")):
            continue
        st = await target.stat(norm)
        if not st.exists or not st.is_file:
            continue
        if st.size > _MAX_CAS_FILE_BYTES:
            skipped_large.add(norm)
            continue
        data = await target.read_bytes(norm, max_bytes=_MAX_CAS_FILE_BYTES)
        digest = hashlib.sha256(data).hexdigest()
        if store_blobs:
            blob = blobs_dir / digest
            if not blob.exists():
                blob.write_bytes(data)
        files_map[norm] = {"sha256": digest, "size": len(data)}
    return files_map, skipped_large
