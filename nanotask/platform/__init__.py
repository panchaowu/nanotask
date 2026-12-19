"""Layer 1: Cross-platform OS & SSH boundary."""

from nanotask.platform.encoding import console_encoding, decode_output, decode_stream_chunk
from nanotask.platform.lock import DirectoryLock, DirectoryLockedError
from nanotask.platform.paths import (
    AppPaths,
    list_filesystem_roots,
    list_quick_dirs,
    resolve_app_paths,
)
from nanotask.platform.process import (
    ManagedProcess,
    format_command,
    local_shell_info,
    run_command,
    spawn_managed_process,
)
from nanotask.platform.pty import (
    PTYSession,
    build_ssh_pty_argv,
    default_local_shell,
    spawn_pty,
)
from nanotask.platform.sandbox import PathSandbox, SandboxViolationError
from nanotask.platform.secrets import (
    EncryptedFileSecretStore,
    EnvSecretStore,
    KeyringSecretStore,
    SecretBackendKind,
    SecretRedactor,
    SecretStore,
    SecretStoreError,
    create_secret_store,
)
from nanotask.platform.snapshots import (
    RestoreFileImpact,
    RestoreOutcome,
    RestorePreview,
    SnapshotBackend,
    SnapshotRecord,
    WorkspaceSnapshotManager,
)
from nanotask.platform.ssh import (
    RemoteDaemonTunnel,
    SSHHostConfig,
    build_ssh_auth_env,
    build_ssh_base_args,
    parse_ssh_config,
    pick_free_loopback_port,
)
from nanotask.platform.target import LocalTarget, SSHTarget

__all__ = [
    "AppPaths",
    "DirectoryLock",
    "DirectoryLockedError",
    "EncryptedFileSecretStore",
    "EnvSecretStore",
    "KeyringSecretStore",
    "LocalTarget",
    "ManagedProcess",
    "PTYSession",
    "PathSandbox",
    "RemoteDaemonTunnel",
    "RestoreFileImpact",
    "RestoreOutcome",
    "RestorePreview",
    "SSHHostConfig",
    "SSHTarget",
    "SandboxViolationError",
    "SecretBackendKind",
    "SecretRedactor",
    "SecretStore",
    "SecretStoreError",
    "SnapshotBackend",
    "SnapshotRecord",
    "WorkspaceSnapshotManager",
    "build_ssh_auth_env",
    "build_ssh_base_args",
    "build_ssh_pty_argv",
    "console_encoding",
    "create_secret_store",
    "decode_output",
    "decode_stream_chunk",
    "default_local_shell",
    "format_command",
    "list_filesystem_roots",
    "list_quick_dirs",
    "local_shell_info",
    "parse_ssh_config",
    "pick_free_loopback_port",
    "resolve_app_paths",
    "run_command",
    "spawn_managed_process",
    "spawn_pty",
]
