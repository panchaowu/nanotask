"""Thin aiohttp control plane (127.0.0.1 + random bearer token + WS Hub + AI Debug Bridge + serve_ui)."""

from __future__ import annotations

import hmac
import json
import os
from pathlib import Path, PurePosixPath
from typing import Any

from aiohttp import WSMsgType, web
from aiohttp.typedefs import Handler

from nanotask.app import Harness, HostRegistry, RunSupervisor
from nanotask.core import new_id
from nanotask.platform import list_filesystem_roots, list_quick_dirs
from nanotask.server.hub import ControlPlaneHub
from nanotask.server.protocol import ServerMessage
from nanotask.server.terminal_api import register_terminal_routes
from nanotask.server.workspace_api import register_workspace_routes

HUB_KEY: web.AppKey[ControlPlaneHub] = web.AppKey("hub", ControlPlaneHub)


def create_web_app(
    hub: ControlPlaneHub,
    *,
    token: str | None = None,
    ui_dist_dir: str | Path | None = None,
    enable_debug_actions: bool = True,
) -> tuple[web.Application, str]:
    """Build the aiohttp control plane app (no auth by default; opt-in Bearer token if `token` is set)."""
    session_token = (token or "").strip()

    @web.middleware
    async def auth_middleware(request: web.Request, handler: Handler) -> web.StreamResponse:
        if not session_token:
            return await handler(request)
        if request.path == "/api/health" or not request.path.startswith(("/api/", "/ws")):
            return await handler(request)
        supplied = _extract_token(request)
        if not supplied or not hmac.compare_digest(supplied, session_token):
            return web.json_response({"error": "unauthorized"}, status=401)
        return await handler(request)

    app = web.Application(middlewares=[auth_middleware])
    app[HUB_KEY] = hub

    app.add_routes([
        web.get("/api/health", _make_health_handler(hub)),
        web.post("/api/selfdev/reload", _make_selfdev_reload_handler(hub)),
        web.get("/ws", _make_ws_handler(hub)),
        web.get("/api/fixtures/{run_id}", _make_fixture_handler(hub)),
        web.get("/api/artifacts/{run_id}/{artifact_id}", _make_artifact_handler(hub)),
        web.get("/api/fs/dirs", _make_fs_dirs_handler(hub)),
        web.get("/api/debug/ui-state", _make_debug_state_handler(hub)),
        web.post("/api/debug/ui-action", _make_debug_action_handler(hub, enable_debug_actions)),
    ])
    register_workspace_routes(app, hub)
    register_terminal_routes(app, hub)
    _mount_static_ui(app, Path(ui_dist_dir) if ui_dist_dir is not None else _default_ui_dist())

    async def _on_startup(_: web.Application) -> None:
        await hub.hydrate_from_store()

    async def _on_shutdown(_: web.Application) -> None:
        await hub.close()

    app.on_startup.append(_on_startup)
    app.on_shutdown.append(_on_shutdown)
    return app, session_token


def _make_health_handler(hub: ControlPlaneHub) -> Any:
    async def health(_: web.Request) -> web.Response:
        return web.json_response({
            "status": "ok",
            "active_runs": list(hub.supervisor.active_run_ids()),
            "seq": hub.projection.snapshot.seq,
            "supervised": os.environ.get("NANOTASK_SUPERVISED") == "1",
        })

    return health


def _make_selfdev_reload_handler(hub: ControlPlaneHub) -> Any:
    async def selfdev_reload(request: web.Request) -> web.Response:
        body = await request.json() if request.can_read_body else {}
        reason = str(body.get("reason") or "manual UI reload")
        res = await hub.request_supervised_reload(reason)
        return web.json_response(res, status=200 if res.get("ok") else 409)

    return selfdev_reload


def _make_ws_handler(hub: ControlPlaneHub) -> Any:
    async def ws_handler(request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(heartbeat=20.0, max_msg_size=32 * 1024 * 1024)
        await ws.prepare(request)
        client_id = new_id("ws")
        last_seq_raw = request.query.get("last_seq", "0")
        last_seq = int(last_seq_raw) if last_seq_raw.isdigit() else 0

        async def send_json(payload: dict[str, Any]) -> None:
            if not ws.closed:
                await ws.send_json(payload)

        await hub.attach_client(client_id, send_json, last_seq=last_seq)
        try:
            async for msg in ws:
                if msg.type != WSMsgType.TEXT:
                    continue
                try:
                    await hub.handle_command(json.loads(msg.data))
                except Exception as exc:
                    err = ServerMessage(
                        type="error",
                        seq=hub.projection.snapshot.seq,
                        payload={"message": str(exc)},
                    ).model_dump(mode="json")
                    await send_json(err)
        finally:
            await hub.detach_client(client_id)
        return ws

    return ws_handler


def _make_fixture_handler(hub: ControlPlaneHub) -> Any:
    async def fixture_handler(request: web.Request) -> web.Response:
        run_id = request.match_info["run_id"]
        events = await hub.harness.store.list_events(run_id)
        body = "\n".join(json.dumps(e.to_dict(), ensure_ascii=False) for e in events)
        return web.Response(text=body, content_type="application/x-ndjson")

    return fixture_handler


def _make_artifact_handler(hub: ControlPlaneHub) -> Any:
    async def artifact_handler(request: web.Request) -> web.StreamResponse:
        run_id = request.match_info["run_id"]
        artifact_id = request.match_info["artifact_id"]
        path = hub.resolve_artifact_path(run_id, artifact_id)
        if path is None:
            return web.json_response({"error": "artifact not found"}, status=404)
        return web.FileResponse(path)

    return artifact_handler


def _make_fs_dirs_handler(hub: ControlPlaneHub) -> Any:
    async def fs_dirs(request: web.Request) -> web.Response:
        host_id = request.query.get("host_id", "local").strip() or "local"
        raw = request.query.get("path", "").strip()
        show_hidden = request.query.get("show_hidden") == "1"
        cfg = hub.hosts.get_config(host_id)
        if cfg.mode != "local":
            remote_path = raw if raw.startswith("/") else cfg.workspace
            target = hub.hosts.create_execution_target(host_id, workspace="/")
            try:
                children = await target.list_dir(remote_path)
            except Exception as exc:
                return web.json_response({"error": str(exc)}, status=400)
            entries = []
            for remote_child in children:
                name = PurePosixPath(remote_child.path).name
                if remote_child.is_dir and (show_hidden or not name.startswith(".")):
                    entries.append({"name": name, "path": remote_child.path, "is_git": False})
                    if len(entries) == 200:
                        break
            path = PurePosixPath(remote_path)
            return web.json_response({
                "current": remote_path,
                "parent": str(path.parent) if path.parent != path else "",
                "dirs": [entry["path"] for entry in entries],
                "roots": ["/"],
                "quick_paths": [
                    {"label": "Workspace", "path": cfg.workspace},
                    {"label": "Root", "path": "/"},
                ],
                "entries": entries,
            })

        target_local = Path(raw).expanduser().resolve() if raw else Path(cfg.workspace).resolve()
        if not target_local.is_dir():
            return web.json_response({"error": f"not a directory: {target_local}"}, status=400)
        entries_local = []
        try:
            for child in sorted(target_local.iterdir(), key=lambda p: p.name.casefold()):
                if not show_hidden and child.name.startswith("."):
                    continue
                try:
                    if not child.is_dir():
                        continue
                except OSError:
                    continue
                try:
                    is_git = (child / ".git").exists()
                except OSError:
                    is_git = False
                entries_local.append({"name": child.name, "path": str(child), "is_git": is_git})
                if len(entries_local) == 200:
                    break
        except PermissionError:
            pass
        parent_local = str(target_local.parent) if target_local.parent != target_local else ""
        return web.json_response({
            "current": str(target_local),
            "parent": parent_local,
            "dirs": [entry["path"] for entry in entries_local],
            "roots": list_filesystem_roots(),
            "quick_paths": list_quick_dirs(),
            "entries": entries_local,
        })

    return fs_dirs


def _make_debug_state_handler(hub: ControlPlaneHub) -> Any:
    async def debug_ui_state(request: web.Request) -> web.Response:
        include_diff = request.query.get("diff", "0") in {"1", "true", "yes"}
        report = hub.debug_bridge.build_report(hub.projection.snapshot, include_diff=include_diff)
        return web.json_response(report)

    return debug_ui_state


def _make_debug_action_handler(hub: ControlPlaneHub, enabled: bool) -> Any:
    async def debug_ui_action(request: web.Request) -> web.Response:
        if not enabled:
            return web.json_response({"error": "debug ui-action is disabled"}, status=403)
        action = await request.json()
        if not isinstance(action, dict):
            return web.json_response({"error": "action payload must be a JSON object"}, status=400)
        try:
            ack = await hub.debug_bridge.dispatch_action(action, hub.send_debug_action)
            return web.json_response({"ok": True, "ack": ack})
        except Exception as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=503)

    return debug_ui_action


def _mount_static_ui(app: web.Application, dist: Path | None) -> None:
    if dist is None or not dist.is_dir():
        return
    index_html = dist / "index.html"
    assets_dir = dist / "assets"
    if assets_dir.is_dir():
        app.router.add_static("/assets", assets_dir)

    async def spa_index(_: web.Request) -> web.StreamResponse:
        return web.FileResponse(index_html, headers={"Cache-Control": "no-cache"})

    app.router.add_get("/", spa_index)
    app.router.add_get("/{tail:.*}", spa_index)


def serve_ui(
    harness: Harness,
    *,
    host: str = "0.0.0.0",
    port: int = 8787,
    token: str | None = None,
    supervisor: RunSupervisor | None = None,
    hosts: HostRegistry | None = None,
    ui_dist_dir: str | Path | None = None,
    enable_debug_actions: bool = True,
    daemon_handshake: bool = False,
) -> None:
    """One-line entry point for external projects to attach NanoTask's modern UI & AI Debug Bridge."""
    hub = ControlPlaneHub(harness=harness, supervisor=supervisor, hosts=hosts)
    app, active_token = create_web_app(
        hub,
        token=token,
        ui_dist_dir=ui_dist_dir,
        enable_debug_actions=enable_debug_actions,
    )
    if daemon_handshake:
        print(f"READY {active_token}".strip(), flush=True)
    else:
        suffix = f"/?token={active_token}" if active_token else "/"
        print(f"NanoTask UI listening at http://{host}:{port}{suffix}", flush=True)
    web.run_app(app, host=host, port=port, print=None)


def _extract_token(request: web.Request) -> str:
    auth = request.headers.get("Authorization", "")
    if auth.startswith("Bearer "):
        return auth.removeprefix("Bearer ").strip()
    return request.query.get("token", "").strip()


def _default_ui_dist() -> Path | None:
    candidates = (
        Path(__file__).resolve().parents[2] / "ui" / "dist",
        Path(__file__).resolve().parents[1] / "ui_dist",
    )
    for candidate in candidates:
        if (candidate / "index.html").is_file():
            return candidate
    return None
