# Security policy

Report vulnerabilities privately to the project maintainers. Do not include
live credentials, private prompts, workspace contents, or exploit payloads in a
public issue.

## Security model

- The console defaults to loopback and every `/api/` request requires a bearer
  token. Browser origins are restricted. Do not forward the printed token, URL
  query string, or console port to an untrusted host.
- A cross-process file lock gives one Console exclusive ownership of a data
  directory. Do not bypass `console.lock` or put the live SQLite database on a
  shared/network filesystem.
- Workspace tools resolve paths through a sandbox and record mutations for
  review and undo. `.git` writes and unsafe execution patterns are blocked;
  read/output/change/delete/operation limits and execution timeouts are
  enforced. Plan mode uses a read-only gateway.
- Exec, delete, and external MCP calls have independent `always_allow`,
  `require_approval`, and `deny` policies. Approval stores only non-sensitive
  arguments and uses proposal version plus content hash to prevent stale
  decisions. Treat `always_allow` as an explicit trust grant.
- Skill and MCP capability proposals cannot install/connect directly. Approval
  tests and applies them transactionally, records backups/results, and resumes
  the same waiting run. Review proposed Skill instructions as executable policy.
- MCP servers and model providers are external trust boundaries. Pin and audit
  them; grant the smallest tool allowlist possible. Dynamic tools require
  run-scoped discovery and JSON Schema validation, but those controls do not
  make a malicious server safe.
- Provider API keys and MCP credential values are stored only through
  `SecretStore` (`KeyringSecretStore` in production). SQLite contains opaque
  references. Credential-like MCP env/header values must use `secret://`;
  literals in commands, URLs, args, proposals, and durable approval arguments
  are rejected. If the OS credential backend is unavailable, NanoTask fails
  closed and does not write a plaintext fallback.
- Settings, SQLite databases, blobs, logs, Playwright artifacts, wheelhouses,
  and local `.nanotask` data may reveal project metadata and must not be
  committed. Error strings exposed by capability APIs are redacted, but server
  logs should still be handled as sensitive.
- Resume accepts only a validated durable checkpoint for the same run/branch.
  Capability state is included in the checkpoint; invalid or cross-run state
  fails closed. Committed file changes survive checkpoint reconciliation and
  remain subject to review/Undo.

NanoTask intentionally binds only to `127.0.0.1:8766`; there is no supported
public bind option. If an operator tunnels or proxies it, they assume
responsibility for TLS, access control, origin behavior, token handling, and
network isolation.

## CI and live systems

Required PR CI is secret-free: Python 3.11/3.12 on Windows and Linux, Ruff,
unit/integration tests, `npm ci`, TypeScript, Vitest, production build, mock
Playwright, committed-`web/dist` consistency, wheel resource/smoke tests, and
secret scanning. Generated output is not a substitute for reviewing tool
changes.

The `live-provider-console` workflow is manual and environment-gated. It targets
an explicitly provisioned console and reads its bearer token from the protected
`live-provider` environment; it is never a pull-request requirement. Live MCP
servers are tested explicitly from Settings because CI must not receive private
MCP credentials or network access. Never weaken required checks merely because
a live provider or MCP service is unavailable.
