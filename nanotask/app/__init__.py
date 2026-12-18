"""Layer 3: SDK-first composition, profiles, and multi-host supervision."""

from nanotask.app.builder import Harness, HarnessBuilder
from nanotask.app.config import (
    AppConfig,
    BudgetConfig,
    ContextConfig,
    HostConfig,
    ProviderConfig,
    load_config,
)
from nanotask.app.handle import RunHandle
from nanotask.app.hosts import HostRegistry, HostStatus
from nanotask.app.presets import coding_harness, minimal_harness
from nanotask.app.profile import BootstrapCallback, BootstrapResult, HarnessProfile
from nanotask.app.supervisor import RunSupervisor, WorkspaceBusyError, WorkspaceGuard

__all__ = [
    "AppConfig",
    "BootstrapCallback",
    "BootstrapResult",
    "BudgetConfig",
    "ContextConfig",
    "Harness",
    "HarnessBuilder",
    "HarnessProfile",
    "HostConfig",
    "HostRegistry",
    "HostStatus",
    "ProviderConfig",
    "RunHandle",
    "RunSupervisor",
    "WorkspaceBusyError",
    "WorkspaceGuard",
    "coding_harness",
    "load_config",
    "minimal_harness",
]
