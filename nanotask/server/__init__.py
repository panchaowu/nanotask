"""Layer 4: Thin control plane, authoritative UI projection, and AI Debug Bridge."""

from nanotask.server.app import create_web_app, serve_ui
from nanotask.server.debug_bridge import DebugBridge
from nanotask.server.hub import ControlPlaneHub
from nanotask.server.projection import UIProjection
from nanotask.server.protocol import (
    ApprovalView,
    ArtifactView,
    AttachmentView,
    ClientCommand,
    ContextMeterView,
    DebugTelemetry,
    HostView,
    ProviderSettingsView,
    RunView,
    ServerMessage,
    SettingsView,
    ThreadView,
    TimelineEntry,
    ToolCallView,
    UIStateSnapshot,
    generate_typescript_protocol,
)

__all__ = [
    "ApprovalView",
    "ArtifactView",
    "AttachmentView",
    "ClientCommand",
    "ContextMeterView",
    "ControlPlaneHub",
    "DebugBridge",
    "DebugTelemetry",
    "HostView",
    "ProviderSettingsView",
    "RunView",
    "ServerMessage",
    "SettingsView",
    "ThreadView",
    "TimelineEntry",
    "ToolCallView",
    "UIProjection",
    "UIStateSnapshot",
    "create_web_app",
    "generate_typescript_protocol",
    "serve_ui",
]
