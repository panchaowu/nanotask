"""Sandboxed workspace tree, file read/write, live Git diff audit, and per-file revert endpoints.

Works identically on LocalTarget and Agentless SSHTarget via ExecutionTarget.
"""

from __future__ import annotations

import asyncio
import base64
import re
from pathlib import Path, PurePosixPath
from typing import Any

from aiohttp import web

from nanotask.core import ExecutionTarget, new_id
from nanotask.platform import LocalTarget, SandboxViolationError, resolve_app_paths
from nanotask.server.hub import ControlPlaneHub
from nanotask.storage import SQLiteStore

_IGNORED_DIRS = frozenset({
    ".git",
    "node_modules",
    "__pycache__",
    ".venv",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
})

_EXT_TO_LANG: dict[str, str] = {
    ".py": "python",
    ".ts": "typescript",
    ".tsx": "tsx",
    ".js": "javascript",
    ".jsx": "jsx",
    ".json": "json",
    ".sh": "bash",
    ".bash": "bash",
    ".zsh": "bash",
    ".ps1": "powershell",
    ".c": "c",
    ".h": "c",
    ".cpp": "cpp",
    ".cc": "cpp",
    ".hpp": "cpp",
    ".rs": "rust",
    ".go": "go",
    ".java": "java",
    ".kt": "kotlin",
    ".swift": "swift",
    ".m": "objective-c",
    ".mm": "objective-c",
    ".s": "asm",
    ".asm": "asm",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".toml": "toml",
    ".sql": "sql",
    ".html": "html",
    ".xml": "xml",
    ".css": "css",
    ".md": "markdown",
    ".ini": "ini",
    ".diff": "diff",
    ".patch": "diff",
}

_MAX_FILE_BYTES = 512_000


def register_workspace_routes(app: web.Application, hub: ControlPlaneHub) -> None:
    app.add_routes([
        web.get("/api/workspace/tree", _make_tree_handler(hub)),
        web.get("/api/workspace/search", _make_search_handler(hub)),
        web.get("/api/workspace/file", _make_read_file_handler(hub)),
        web.post("/api/workspace/file", _make_write_file_handler(hub)),
        web.post("/api/workspace/upload", _make_upload_handler(hub)),
        web.get("/api/workspace/uploads/{upload_id}", _make_get_upload_handler(hub)),
        web.get("/api/workspace/changes", _make_changes_handler(hub)),
        web.post("/api/workspace/revert", _make_revert_handler(hub)),
        web.get("/api/workspace/snapshots/preview", _make_snapshot_preview_handler(hub)),
        web.post("/api/workspace/snapshots/restore", _make_snapshot_restore_handler(hub)),
        web.post("/api/workspace/snapshots/undo", _make_snapshot_undo_handler(hub)),
        web.get("/api/workspace/processes", _make_processes_list_handler(hub)),
        web.get("/api/workspace/processes/{process_id}/output", _make_process_output_handler(hub)),
        web.post("/api/workspace/processes/{process_id}/kill", _make_process_kill_handler(hub)),
        web.post("/api/workspace/exec", _make_adhoc_exec_handler(hub)),
    ])


def _get_target(hub: ControlPlaneHub, host_id: str) -> ExecutionTarget:
    return hub.hosts.create_execution_target(host_id or "local")


def _infer_language(path: str) -> str:
    name = PurePosixPath(path.replace("\\", "/")).name
    if name.lower() == "dockerfile":
        return "dockerfile"
    suffix = Path(name).suffix.lower()
    return _EXT_TO_LANG.get(suffix, "")


async def _git_status_map(target: ExecutionTarget) -> tuple[bool, str, dict[str, str]]:
    res = await target.exec_command(["git", "status", "--porcelain", "-b"], timeout=10.0)
    if res.exit_code != 0:
        return False, "", {}
    branch = ""
    status_map: dict[str, str] = {}
    for line in res.stdout.splitlines():
        if line.startswith("## "):
            branch = line[3:].split("...", 1)[0].strip()
            continue
        if len(line) < 4:
            continue
        code = line[:2]
        raw_path = line[3:].strip()
        if " -> " in raw_path:
            raw_path = raw_path.split(" -> ", 1)[1].strip()
        rel = raw_path.strip('"').replace("\\", "/")
        if code == "??":
            status_map[rel] = "?"
        elif "D" in code:
            status_map[rel] = "D"
        elif "A" in code:
            status_map[rel] = "A"
        else:
            status_map[rel] = "M"
    return True, branch, status_map


def _dir_git_badge(rel_dir: str, status_map: dict[str, str]) -> str:
    prefix = f"{rel_dir.rstrip('/')}/"
    for path, badge in status_map.items():
        if path.startswith(prefix):
            return badge
    return ""


def _make_tree_handler(hub: ControlPlaneHub) -> Any:
    async def tree_handler(request: web.Request) -> web.Response:
        host_id = request.query.get("host_id", "").strip() or hub.projection.snapshot.active_host_id or "local"
        rel_path = request.query.get("path", ".").strip() or "."
        show_hidden = request.query.get("show_hidden", "0") in {"1", "true"}
        try:
            target = _get_target(hub, host_id)
            entries, (_, _, status_map) = await asyncio.gather(
                target.list_dir(rel_path),
                _git_status_map(target),
            )
        except (SandboxViolationError, KeyError, FileNotFoundError, OSError) as exc:
            return web.json_response({"error": str(exc)}, status=400)

        items: list[dict[str, Any]] = []
        ws_prefix = target.workspace.rstrip("/") + "/"
        for entry in entries:
            norm = entry.path.replace("\\", "/")
            if norm.startswith(ws_prefix):
                norm = norm.removeprefix(ws_prefix)
            name = PurePosixPath(norm).name
            if not show_hidden and (name in _IGNORED_DIRS or name.startswith(".")):
                continue
            badge = _dir_git_badge(norm, status_map) if entry.is_dir else status_map.get(norm, "")
            items.append({
                "name": name,
                "path": norm,
                "is_dir": entry.is_dir,
                "size": entry.size,
                "git_status": badge,
            })
        items.sort(key=lambda x: (not bool(x["is_dir"]), str(x["name"]).casefold()))
        return web.json_response({
            "host_id": host_id,
            "workspace": target.workspace,
            "path": rel_path,
            "entries": items,
        })

    return tree_handler


_WORKTREE_PATH_RE = re.compile(r"^(?:.*/)?\.nanotask/worktrees/[^/]+/(.+)$")


def _strip_worktree_prefix(path: str) -> str | None:
    """Map a cleaned-up `.nanotask/worktrees/<id>/<rel>` path back to `<rel>` in the main workspace."""
    norm = path.replace("\\", "/")
    m = _WORKTREE_PATH_RE.match(norm)
    return m.group(1) if m else None


async def _resolve_existing_file(
    target: ExecutionTarget, path: str
) -> tuple[str, Any]:
    """Return (resolved_path, FileStat), falling back to main workspace if a temp self-dev worktree was removed."""
    first_err: Exception | None = None
    try:
        st = await target.stat(path)
        if st.exists and st.is_file:
            return path, st
    except (SandboxViolationError, FileNotFoundError, OSError) as exc:
        st = None
        first_err = exc

    fallback = _strip_worktree_prefix(path)
    if fallback:
        fb_st = await target.stat(fallback)
        if fb_st.exists and fb_st.is_file:
            return fallback, fb_st

    if first_err is not None:
        raise first_err
    if st is not None:
        return path, st
    raise FileNotFoundError(f"file not found: {path}")


def _make_read_file_handler(hub: ControlPlaneHub) -> Any:
    async def read_file(request: web.Request) -> web.Response:
        host_id = request.query.get("host_id", "").strip() or hub.projection.snapshot.active_host_id or "local"
        path = request.query.get("path", "").strip()
        if not path:
            return web.json_response({"error": "path is required"}, status=400)
        try:
            target = _get_target(hub, host_id)
            resolved_path, st = await _resolve_existing_file(target, path)
            if not st.exists or not st.is_file:
                return web.json_response({"error": f"file not found: {path}"}, status=404)
            raw = await target.read_bytes(resolved_path, max_bytes=_MAX_FILE_BYTES + 1)
        except SandboxViolationError as exc:
            return web.json_response({"error": str(exc)}, status=403)
        except (KeyError, FileNotFoundError, OSError) as exc:
            return web.json_response({"error": str(exc)}, status=404)

        truncated = len(raw) > _MAX_FILE_BYTES
        data = raw[:_MAX_FILE_BYTES]
        is_binary = b"\x00" in data[:4096]
        content = "" if is_binary else data.decode("utf-8", errors="replace").replace("\r\n", "\n")
        return web.json_response({
            "host_id": host_id,
            "path": resolved_path.replace("\\", "/"),
            "size": st.size,
            "truncated": truncated,
            "is_binary": is_binary,
            "language": _infer_language(resolved_path),
            "content": content,
        })

    return read_file


def _make_write_file_handler(hub: ControlPlaneHub) -> Any:
    async def write_file(request: web.Request) -> web.Response:
        body = await request.json()
        if not isinstance(body, dict):
            return web.json_response({"error": "JSON object required"}, status=400)
        host_id = str(body.get("host_id") or hub.projection.snapshot.active_host_id or "local")
        path = str(body.get("path", "")).strip()
        content = body.get("content")
        if not path or not isinstance(content, str):
            return web.json_response({"error": "path and string content are required"}, status=400)
        try:
            target = _get_target(hub, host_id)
            write_path = path
            fallback = _strip_worktree_prefix(path)
            if fallback:
                cur_st = await target.stat(path)
                if not cur_st.exists:
                    write_path = fallback
            await target.write_bytes(write_path, content.encode("utf-8"))
        except SandboxViolationError as exc:
            return web.json_response({"error": str(exc)}, status=403)
        except (KeyError, OSError) as exc:
            return web.json_response({"error": str(exc)}, status=400)
        return web.json_response({"ok": True, "path": write_path, "bytes": len(content.encode("utf-8"))})

    return write_file


async def _build_file_diff(target: ExecutionTarget, path: str, status: str) -> dict[str, Any]:
    if status == "?":
        try:
            raw = await target.read_bytes(path, max_bytes=128_000)
            if b"\x00" in raw[:4096]:
                return {"path": path, "status": status, "language": _infer_language(path), "added": 0, "removed": 0, "diff": "(binary untracked file)"}
            lines = raw.decode("utf-8", errors="replace").replace("\r\n", "\n").splitlines()
            diff_lines = [f"@@ -0,0 +1,{len(lines)} @@", *(f"+{ln}" for ln in lines)]
            return {
                "path": path,
                "status": status,
                "language": _infer_language(path),
                "added": len(lines),
                "removed": 0,
                "diff": "\n".join(diff_lines),
            }
        except OSError:
            return {"path": path, "status": status, "language": _infer_language(path), "added": 0, "removed": 0, "diff": ""}

    res = await target.exec_command(["git", "diff", "HEAD", "--unified=3", "--", path], timeout=15.0)
    diff_text = res.stdout
    if not diff_text.strip():
        res2 = await target.exec_command(["git", "diff", "--unified=3", "--", path], timeout=15.0)
        diff_text = res2.stdout
    added = sum(1 for ln in diff_text.splitlines() if ln.startswith("+") and not ln.startswith("+++"))
    removed = sum(1 for ln in diff_text.splitlines() if ln.startswith("-") and not ln.startswith("---"))
    return {
        "path": path,
        "status": status,
        "language": _infer_language(path),
        "added": added,
        "removed": removed,
        "diff": diff_text,
    }


def _make_changes_handler(hub: ControlPlaneHub) -> Any:
    async def changes_handler(request: web.Request) -> web.Response:
        host_id = request.query.get("host_id", "").strip() or hub.projection.snapshot.active_host_id or "local"
        try:
            target = _get_target(hub, host_id)
            is_git, branch, status_map = await _git_status_map(target)
        except (KeyError, OSError) as exc:
            return web.json_response({"error": str(exc)}, status=400)

        if not is_git:
            return web.json_response({
                "host_id": host_id,
                "workspace": target.workspace,
                "is_git_repo": False,
                "branch": "",
                "files": [],
            })

        paths = sorted(status_map.keys())[:100]
        files = await asyncio.gather(*(_build_file_diff(target, p, status_map[p]) for p in paths))
        return web.json_response({
            "host_id": host_id,
            "workspace": target.workspace,
            "is_git_repo": True,
            "branch": branch,
            "files": list(files),
        })

    return changes_handler


def _make_revert_handler(hub: ControlPlaneHub) -> Any:
    async def revert_handler(request: web.Request) -> web.Response:
        body = await request.json()
        if not isinstance(body, dict):
            return web.json_response({"error": "JSON object required"}, status=400)
        host_id = str(body.get("host_id") or hub.projection.snapshot.active_host_id or "local")
        path = str(body.get("path", "")).strip()
        status = str(body.get("status", "M")).strip()
        if not path:
            return web.json_response({"error": "path is required"}, status=400)
        try:
            target = _get_target(hub, host_id)
            if status == "?":
                await target.delete_path(path)
                return web.json_response({"ok": True, "path": path, "action": "deleted_untracked"})
            res = await target.exec_command(["git", "checkout", "HEAD", "--", path], timeout=15.0)
            if res.exit_code != 0:
                return web.json_response({"error": res.stderr or "git checkout failed"}, status=400)
            return web.json_response({"ok": True, "path": path, "action": "reverted"})
        except SandboxViolationError as exc:
            return web.json_response({"error": str(exc)}, status=403)
        except (KeyError, OSError) as exc:
            return web.json_response({"error": str(exc)}, status=400)

    return revert_handler


def _target_for_snapshot(hub: ControlPlaneHub, host_id: str, snapshot_id: str) -> ExecutionTarget:
    """Resolve snapshot target using the snapshot's original workspace if still present."""
    rec = hub.snapshots.get_record(snapshot_id)
    if rec is not None and rec.workspace:
        if rec.host_id == "local":
            orig = Path(rec.workspace)
            if orig.is_dir():
                return hub.hosts.create_execution_target("local", workspace=str(orig))
        else:
            try:
                return hub.hosts.create_execution_target(rec.host_id, workspace=rec.workspace)
            except KeyError:
                pass
    return _get_target(hub, host_id)


def _make_snapshot_preview_handler(hub: ControlPlaneHub) -> Any:
    async def preview_handler(request: web.Request) -> web.Response:
        snapshot_id = request.query.get("snapshot_id", "").strip()
        host_id = request.query.get("host_id", "").strip() or hub.projection.snapshot.active_host_id or "local"
        if not snapshot_id:
            return web.json_response({"error": "snapshot_id is required"}, status=400)
        try:
            target = _target_for_snapshot(hub, host_id, snapshot_id)
            preview = await hub.snapshots.preview_restore(target, snapshot_id)
            return web.json_response({
                "snapshot_id": preview.snapshot_id,
                "backend": preview.backend,
                "files": [
                    {
                        "path": f.path,
                        "action": f.action,
                        "added": f.added,
                        "removed": f.removed,
                    }
                    for f in preview.files
                ],
            })
        except (KeyError, OSError, RuntimeError) as exc:
            return web.json_response({"error": str(exc)}, status=400)

    return preview_handler


def _make_snapshot_restore_handler(hub: ControlPlaneHub) -> Any:
    async def restore_handler(request: web.Request) -> web.Response:
        body = await request.json()
        if not isinstance(body, dict):
            return web.json_response({"error": "JSON object required"}, status=400)
        snapshot_id = str(body.get("snapshot_id", "")).strip()
        run_id = str(body.get("run_id", "")).strip()
        mode = str(body.get("mode", "files_and_chat")).strip()
        host_id = str(body.get("host_id") or hub.projection.snapshot.active_host_id or "local")
        if not snapshot_id:
            return web.json_response({"error": "snapshot_id is required"}, status=400)

        run_view = hub.projection.snapshot.runs.get(run_id) if run_id else None
        prompt_to_refill = run_view.user_prompt if run_view is not None else ""
        thread_id = run_view.thread_id if run_view is not None else ""

        try:
            target = _target_for_snapshot(hub, host_id, snapshot_id)
            outcome = await hub.snapshots.restore_snapshot(target, snapshot_id)
            if run_view is not None and thread_id:
                if mode == "files_and_chat":
                    removed_ids = hub.projection.truncate_thread_from_run(thread_id, run_id)
                    if removed_ids and isinstance(hub.harness.store, SQLiteStore):
                        await hub.harness.store.delete_runs(removed_ids)
                elif mode == "fork_and_files":
                    hub.projection.fork_thread_before_run(
                        thread_id, run_id, new_thread_id=new_id("thread")
                    )

            label = prompt_to_refill[:48] if prompt_to_refill else snapshot_id
            hub.projection.set_last_undo(outcome.undo_snapshot_id, f"Restored before: {label}")
            await hub.broadcast_snapshot()
            return web.json_response({
                "ok": True,
                "backend": outcome.backend,
                "undo_snapshot_id": outcome.undo_snapshot_id,
                "prompt_to_refill": prompt_to_refill if mode in {"files_and_chat", "fork_and_files"} else "",
                "modified": outcome.modified_count,
                "restored": outcome.restored_count,
                "deleted": outcome.deleted_count,
            })
        except (KeyError, OSError, RuntimeError) as exc:
            return web.json_response({"error": str(exc)}, status=400)

    return restore_handler


def _make_snapshot_undo_handler(hub: ControlPlaneHub) -> Any:
    async def undo_handler(request: web.Request) -> web.Response:
        body = await request.json()
        if not isinstance(body, dict):
            return web.json_response({"error": "JSON object required"}, status=400)
        snapshot_id = str(body.get("snapshot_id") or hub.projection.snapshot.last_undo_snapshot_id).strip()
        host_id = str(body.get("host_id") or hub.projection.snapshot.active_host_id or "local")
        if not snapshot_id:
            return web.json_response({"error": "no undo snapshot available"}, status=400)
        try:
            target = _target_for_snapshot(hub, host_id, snapshot_id)
            outcome = await hub.snapshots.restore_snapshot(target, snapshot_id)
            hub.projection.set_last_undo("", "")
            await hub.broadcast_snapshot()
            return web.json_response({
                "ok": True,
                "backend": outcome.backend,
                "modified": outcome.modified_count,
                "restored": outcome.restored_count,
                "deleted": outcome.deleted_count,
            })
        except (KeyError, OSError, RuntimeError) as exc:
            return web.json_response({"error": str(exc)}, status=400)

    return undo_handler


def _make_search_handler(hub: ControlPlaneHub) -> Any:
    async def search_handler(request: web.Request) -> web.Response:
        host_id = request.query.get("host_id", "").strip() or hub.projection.snapshot.active_host_id or "local"
        query = request.query.get("q", "").strip().casefold()
        limit = min(80, max(5, int(request.query.get("limit", "30") or "30")))
        try:
            target = _get_target(hub, host_id)
            if isinstance(target, LocalTarget):
                paths = await asyncio.to_thread(_walk_local_paths, Path(target.workspace), query, limit)
            else:
                raw = await target.glob("*")
                paths = _filter_paths(raw, query, limit)
            return web.json_response({"host_id": host_id, "paths": paths})
        except (KeyError, OSError) as exc:
            return web.json_response({"error": str(exc)}, status=400)

    return search_handler


def _walk_local_paths(root: Path, query: str, limit: int) -> list[str]:
    import os

    hits: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(
            d for d in dirnames if d not in _IGNORED_DIRS and not d.startswith(".")
        )
        for fname in sorted(filenames):
            if fname.startswith("."):
                continue
            rel = (Path(dirpath) / fname).relative_to(root).as_posix()
            if not query or query in rel.casefold():
                hits.append(rel)
                if len(hits) >= limit:
                    return hits
    return hits


def _filter_paths(raw_paths: list[str], query: str, limit: int) -> list[str]:
    hits: list[str] = []
    for raw in raw_paths:
        rel = raw.replace("\\", "/").lstrip("./")
        parts = rel.split("/")
        if any(p in _IGNORED_DIRS or p.startswith(".") for p in parts):
            continue
        if not query or query in rel.casefold():
            hits.append(rel)
            if len(hits) >= limit:
                break
    return hits


def _make_upload_handler(hub: ControlPlaneHub) -> Any:
    async def upload_handler(request: web.Request) -> web.Response:
        body = await request.json()
        if not isinstance(body, dict):
            return web.json_response({"error": "JSON object required"}, status=400)
        filename = str(body.get("filename", "upload.bin")).strip() or "upload.bin"
        mime_type = str(body.get("mime_type", "application/octet-stream")).strip()
        data_b64 = str(body.get("data_b64", "")).strip()
        if not data_b64:
            return web.json_response({"error": "data_b64 is required"}, status=400)
        if "," in data_b64 and data_b64.startswith("data:"):
            data_b64 = data_b64.split(",", 1)[1]
        try:
            raw = base64.b64decode(data_b64)
        except ValueError:
            return web.json_response({"error": "invalid base64 data"}, status=400)
        if len(raw) > 15 * 1024 * 1024:
            return web.json_response({"error": "upload exceeds 15MB limit"}, status=413)

        upload_id = new_id("upl")
        safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(filename).name)[:80] or "file.bin"
        uploads_dir = resolve_app_paths().artifacts_dir / "uploads"
        uploads_dir.mkdir(parents=True, exist_ok=True)
        dest = uploads_dir / f"{upload_id}_{safe_name}"
        dest.write_bytes(raw)
        hub.register_upload(upload_id, dest, mime_type=mime_type)

        is_image = mime_type.startswith("image/")
        text_preview = ""
        if not is_image and b"\x00" not in raw[:4096]:
            text_preview = raw[:16_000].decode("utf-8", errors="replace").replace("\r\n", "\n")

        return web.json_response({
            "upload_id": upload_id,
            "filename": safe_name,
            "mime_type": mime_type,
            "path": dest.as_posix(),
            "size": len(raw),
            "is_image": is_image,
            "url": f"/api/workspace/uploads/{upload_id}",
            "text_preview": text_preview,
        })

    return upload_handler


def _make_get_upload_handler(hub: ControlPlaneHub) -> Any:
    async def get_upload(request: web.Request) -> web.StreamResponse:
        upload_id = request.match_info["upload_id"]
        path = hub.resolve_upload_path(upload_id)
        if path is None or not path.is_file():
            return web.json_response({"error": "upload not found"}, status=404)
        return web.FileResponse(path)

    return get_upload


def _make_processes_list_handler(hub: ControlPlaneHub) -> Any:
    async def list_procs(_: web.Request) -> web.Response:
        return web.json_response({"processes": hub.processes.list_jobs()})

    return list_procs


def _make_process_output_handler(hub: ControlPlaneHub) -> Any:
    async def proc_output(request: web.Request) -> web.Response:
        pid = request.match_info["process_id"]
        reset = request.query.get("reset", "0") in {"1", "true"}
        try:
            data = hub.processes.read_output(pid, reset=reset)
            return web.json_response(data)
        except KeyError as exc:
            return web.json_response({"error": str(exc)}, status=404)

    return proc_output


def _make_process_kill_handler(hub: ControlPlaneHub) -> Any:
    async def proc_kill(request: web.Request) -> web.Response:
        pid = request.match_info["process_id"]
        try:
            snap = await hub.processes.kill(pid)
            return web.json_response({"ok": True, "process": snap})
        except KeyError as exc:
            return web.json_response({"error": str(exc)}, status=404)

    return proc_kill


def _make_adhoc_exec_handler(hub: ControlPlaneHub) -> Any:
    async def adhoc_exec(request: web.Request) -> web.Response:
        body = await request.json()
        if not isinstance(body, dict):
            return web.json_response({"error": "JSON object required"}, status=400)
        command = str(body.get("command", "")).strip()
        host_id = str(body.get("host_id") or hub.projection.snapshot.active_host_id or "local")
        timeout = min(120.0, max(1.0, float(body.get("timeout", 30.0))))
        if not command:
            return web.json_response({"error": "command is required"}, status=400)
        try:
            target = _get_target(hub, host_id)
            res = await target.exec_command(command, timeout=timeout)
            return web.json_response({
                "ok": res.exit_code == 0 and not res.timed_out,
                "exit_code": res.exit_code,
                "stdout": res.stdout,
                "stderr": res.stderr,
                "timed_out": res.timed_out,
                "duration_seconds": res.duration_seconds,
            })
        except (KeyError, OSError) as exc:
            return web.json_response({"error": str(exc)}, status=400)

    return adhoc_exec
