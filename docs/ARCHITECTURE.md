# NanoTask V2 Architecture

NanoTask V2 is a cross-platform, microkernel, SDK-first AI agent harness built around strict anti-rot invariants enforced by `tests/architecture/test_invariants.py`.

## Layered DAG

Dependencies point strictly downward:

```text
ui/ (React 19 + Tailwind v4 + Zustand)
  └── generated/protocol.ts  <── `nanotask codegen`
server/ & cli/ (Layer 4: thin WS Hub, Projection, AI Debug Bridge, CLI)
  └── app/ (Layer 3: HarnessBuilder, HarnessProfile, RunHandle, RunSupervisor, HostRegistry)
        └── packs/ (Layer 2: 9 zero-cross-coupling capability packs)
              ├── providers/ & storage/ (Layer 1: LLM clients, Memory/JSONL/6-table SQLite)
              └── platform/ (Layer 1: ONLY package allowed OS/SSH branches)
                    └── core/ (Layer 0: pure-stdlib microkernel, <= 12 files, <= 1800 lines)
```

## Anti-Rot Invariants (CI-Enforced)

1. **Zero Mixins**: No `Mixin` classes and no multi-concrete-base inheritance anywhere in `nanotask/`.
2. **Microkernel Budget**: `nanotask/core/` is pure Python stdlib, ≤ 12 files, ≤ 1,800 non-empty code lines.
3. **Single Platform Boundary**: `os.name`, `sys.platform`, `msvcrt`, `fcntl`, `ctypes.windll` are restricted strictly to `nanotask/platform/`.
4. **Zero Cross-Pack Imports**: `nanotask/packs/<A>` may never import `nanotask/packs/<B>` or upper layers.
5. **UI = render(ServerState)**: `server/projection.py` computes the authoritative `UIStateSnapshot`; `ui/` holds one Zustand store and zero scattered CSS files.
6. **Zero-Friction Remote Access + Opt-In Auth**: Binds `0.0.0.0` by default with zero mandatory token friction for LAN/remote use (`--token` remains opt-in), explicit secret backends (`keyring` / `env` / `encrypted_file`) with zero plaintext fallback, and redacted Debug Bridge telemetry.

## Key Subsystems

- **Core (`nanotask/core/`)**: Single readable `RunEngine`, 5-point priority `HookPipeline`, `EventBus`, hierarchical `CancellationToken`, real-token `BudgetTracker`, `@tool` with multimodal `ContentPart` (`TextPart`, `ImagePart`, `ArtifactRefPart`), `ExitVerifier`, and offline `ReplayProvider`.
- **Platform & Dual-Mode SSH (`nanotask/platform/`)**:
  - Windows Win32 JobObject process-tree kill & POSIX `setsid`+`killpg`
  - Step-by-step symlink & Windows-hazard `PathSandbox`
  - Mode A: `RemoteDaemonTunnel` over encrypted OpenSSH loopback forwarding (`~/.ssh/config` & `ProxyJump`)
  - Mode B: Agentless `SSHTarget` implementing `ExecutionTarget` for constrained remote machines
- **V2 Context Engine (`nanotask/packs/context/`)**:
  - Prompt-Cache-first 3-Block layout (Immutable Static Prefix / Append-Only Transcript / Ephemeral Tail)
  - L1 immediate large-output offloading + `media_retention_turns` screenshot pixel decay
  - L2 block observation clearing (never mutates assistant `tool_calls` arguments)
  - L3 structured 5-slot anti-amnesia handoff + domain `extra_slots` + `mission_update` / `search_run_archive`
- **External SDK (`nanotask/app/`)**:
  - `HarnessBuilder` + `HarnessProfile` (`on_bootstrap`, `tools`, `verifiers`, `context_extra_slots`) + `with_deps(...)`
  - `RunHandle` (`steer`, `approve_and_resume`, `reject_and_resume`, `provide_human_input_and_resume`, `fork_state`)
  - One-line `serve_ui(harness)` for external projects to reuse the full Web UI & AI Debug Bridge with zero frontend code.
