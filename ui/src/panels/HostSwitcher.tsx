import { useState } from "react";
import {
  Check,
  FolderOpen,
  KeyRound,
  Laptop,
  Pencil,
  Plug,
  Plus,
  Server,
  Trash2,
  Wifi,
  WifiOff,
  X,
} from "lucide-react";
import type { HostView } from "../generated/protocol";

export interface UpsertSSHHostPayload {
  id?: string;
  host: string;
  workspace?: string;
  port?: number | null;
  identity_file?: string;
  password?: string;
  clear_password?: boolean;
  auto_test?: boolean;
  select?: boolean;
}

interface Props {
  hosts: HostView[];
  activeHostId: string;
  token: string;
  onSelectHost: (hostId: string) => void;
  onTestHost: (hostId: string) => void;
  onConfigureWorkspace: (hostId: string, workspace: string) => void;
  onUpsertSSHHost: (payload: UpsertSSHHostPayload) => void;
  onDeleteHost: (hostId: string) => void;
}

export function HostSwitcher({
  hosts,
  activeHostId,
  token,
  onSelectHost,
  onTestHost,
  onConfigureWorkspace,
  onUpsertSSHHost,
  onDeleteHost,
}: Props) {
  const [addingSSH, setAddingSSH] = useState(false);
  const [newId, setNewId] = useState("");
  const [newHost, setNewHost] = useState("");
  const [newPort, setNewPort] = useState("");
  const [newWorkspace, setNewWorkspace] = useState("/");
  const [newPassword, setNewPassword] = useState("");
  const [newIdentity, setNewIdentity] = useState("");

  const [editingHost, setEditingHost] = useState<string | null>(null);
  const [editHostAddr, setEditHostAddr] = useState("");
  const [editPort, setEditPort] = useState("");
  const [editIdentity, setEditIdentity] = useState("");
  const [editPassword, setEditPassword] = useState("");
  const [clearPassword, setClearPassword] = useState(false);
  const [pathDraft, setPathDraft] = useState("");
  const [browsingDirs, setBrowsingDirs] = useState<string[]>([]);
  const [browseParent, setBrowseParent] = useState("");
  const [browseErr, setBrowseErr] = useState("");

  const startEdit = (h: HostView) => {
    setAddingSSH(false);
    setEditingHost(h.id);
    setEditHostAddr(h.host);
    setEditPort(h.port ? String(h.port) : "");
    setEditIdentity(h.identity_file || "");
    setEditPassword("");
    setClearPassword(false);
    setPathDraft(h.workspace);
    setBrowsingDirs([]);
    setBrowseErr("");
  };

  const submitAddSSH = () => {
    const target = newHost.trim();
    if (!target) return;
    onUpsertSSHHost({
      id: newId.trim() || undefined,
      host: target,
      port: newPort.trim() ? Number(newPort.trim()) : null,
      workspace: newWorkspace.trim() || "/",
      password: newPassword || undefined,
      identity_file: newIdentity.trim(),
      auto_test: true,
      select: true,
    });
    setNewId("");
    setNewHost("");
    setNewPort("");
    setNewWorkspace("/");
    setNewPassword("");
    setNewIdentity("");
    setAddingSSH(false);
  };

  const browseDirs = async (hostId: string, dirPath: string) => {
    setBrowseErr("");
    try {
      const resp = await fetch(
        `/api/fs/dirs?host_id=${encodeURIComponent(hostId)}&path=${encodeURIComponent(dirPath)}`,
        { headers: token ? { Authorization: `Bearer ${token}` } : {} }
      );
      const data = (await resp.json()) as {
        current?: string;
        parent?: string;
        dirs?: string[];
        error?: string;
      };
      if (!resp.ok) {
        setBrowseErr(data.error || `HTTP ${resp.status}`);
        return;
      }
      if (data.current) setPathDraft(data.current);
      setBrowseParent(data.parent || "");
      setBrowsingDirs(data.dirs || []);
    } catch (err) {
      setBrowseErr(String(err));
    }
  };

  return (
    <div className="space-y-1.5">
      <div className="flex items-center justify-between px-2">
        <div>
          <div className="text-xs font-semibold uppercase tracking-wider text-ink-muted">
            Devices &amp; Workspaces
          </div>
          <div className="text-[10px] text-ink-muted">
            AI can use all devices in any session
          </div>
        </div>
        <button
          type="button"
          onClick={() => {
            setEditingHost(null);
            setAddingSSH((v) => !v);
          }}
          title="Add SSH remote host"
          className="inline-flex items-center gap-1 rounded-md bg-surface px-2 py-0.5 text-[11px] font-medium text-ink-secondary hover:bg-surface-hover hover:text-ink"
        >
          {addingSSH ? <X className="h-3 w-3" /> : <Plus className="h-3 w-3" />}
          {addingSSH ? "Close" : "SSH"}
        </button>
      </div>

      {addingSSH && (
        <div className="space-y-2 rounded-xl border border-line-strong bg-surface p-2.5 text-xs">
          <div className="font-semibold text-ink">Add SSH Remote</div>
          <input
            value={newHost}
            onChange={(e) => setNewHost(e.target.value)}
            placeholder="user@192.0.2.10 or ~/.ssh/config alias"
            className="w-full rounded-lg border border-line-strong bg-canvas px-2.5 py-1.5 font-mono text-xs text-ink placeholder-ink-muted focus:border-accent focus:outline-none"
          />
          <div className="grid grid-cols-3 gap-1.5">
            <input
              value={newId}
              onChange={(e) => setNewId(e.target.value)}
              placeholder="Alias (optional)"
              className="col-span-2 rounded-lg border border-line bg-canvas px-2 py-1 font-mono text-[11px] text-ink placeholder-ink-muted focus:border-accent focus:outline-none"
            />
            <input
              value={newPort}
              onChange={(e) => setNewPort(e.target.value)}
              placeholder="Port 22"
              className="rounded-lg border border-line bg-canvas px-2 py-1 font-mono text-[11px] text-ink placeholder-ink-muted focus:border-accent focus:outline-none"
            />
          </div>
          <input
            value={newWorkspace}
            onChange={(e) => setNewWorkspace(e.target.value)}
            placeholder="Remote dir (/ auto-detects $HOME)"
            className="w-full rounded-lg border border-line bg-canvas px-2 py-1 font-mono text-[11px] text-ink placeholder-ink-muted focus:border-accent focus:outline-none"
          />
          <input
            type="password"
            value={newPassword}
            onChange={(e) => setNewPassword(e.target.value)}
            placeholder="Password (blank = passwordless / SSH key)"
            className="w-full rounded-lg border border-line bg-canvas px-2 py-1 text-[11px] text-ink placeholder-ink-muted focus:border-accent focus:outline-none"
          />
          <input
            value={newIdentity}
            onChange={(e) => setNewIdentity(e.target.value)}
            placeholder="Identity file (optional, e.g. ~/.ssh/id_ed25519)"
            className="w-full rounded-lg border border-line bg-canvas px-2 py-1 font-mono text-[11px] text-ink placeholder-ink-muted focus:border-accent focus:outline-none"
          />
          <div className="flex justify-end gap-1.5 pt-0.5">
            <button
              type="button"
              onClick={() => setAddingSSH(false)}
              className="rounded-md px-2 py-1 text-ink-muted hover:bg-surface-hover"
            >
              Cancel
            </button>
            <button
              type="button"
              disabled={!newHost.trim()}
              onClick={submitAddSSH}
              className="inline-flex items-center gap-1 rounded-md bg-accent px-2.5 py-1 font-semibold text-accent-ink hover:bg-accent-hover disabled:opacity-40"
            >
              <Plug className="h-3 w-3" /> Add &amp; Connect
            </button>
          </div>
        </div>
      )}

      {hosts.map((h) => {
        const active = h.id === activeHostId;
        const isSSH = h.mode !== "local";
        const isEditing = editingHost === h.id;
        return (
          <div key={h.id} className="space-y-1">
            <div
              className={`group flex items-center justify-between rounded-xl px-2.5 py-2 text-sm transition ${
                active
                  ? "bg-accent-soft text-ink ring-1 ring-accent/40"
                  : "text-ink-secondary hover:bg-surface-hover hover:text-ink"
              }`}
            >
              <button
                type="button"
                onClick={() => onSelectHost(h.id)}
                className="flex min-w-0 flex-1 items-center gap-2 text-left"
              >
                {isSSH ? (
                  <Server className={`h-4 w-4 shrink-0 ${h.connected ? "text-ok" : "text-ink-muted"}`} />
                ) : (
                  <Laptop className="h-4 w-4 shrink-0 text-accent" />
                )}
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-1 truncate font-medium">
                    <span className="truncate">{h.id}</span>
                    {isSSH && h.has_password && (
                      <span title="Password configured">
                        <KeyRound className="h-3 w-3 shrink-0 text-warn" />
                      </span>
                    )}
                  </div>
                  <div className="truncate font-mono text-[11px] text-ink-muted">
                    {h.workspace}
                  </div>
                  {isSSH && h.os_info && (
                    <div className="truncate font-mono text-[10px] text-ok">{h.os_info}</div>
                  )}
                </div>
              </button>
              <div className="ml-1 flex shrink-0 items-center gap-0.5">
                {isSSH && (
                  <button
                    type="button"
                    title="Connect / Test SSH & detect remote home"
                    onClick={() => onTestHost(h.id)}
                    className="rounded-md p-1 text-ink-muted hover:bg-surface hover:text-ok"
                  >
                    <Plug className="h-3.5 w-3.5" />
                  </button>
                )}
                <button
                  type="button"
                  title={isSSH ? "Edit SSH connection & workspace" : "Edit workspace path"}
                  onClick={() => startEdit(h)}
                  className="rounded-md p-1 text-ink-muted hover:bg-surface hover:text-ink"
                >
                  <Pencil className="h-3.5 w-3.5" />
                </button>
                {isSSH && (
                  <button
                    type="button"
                    title="Delete SSH remote"
                    onClick={() => onDeleteHost(h.id)}
                    className="rounded-md p-1 text-ink-muted opacity-0 hover:bg-surface hover:text-bad group-hover:opacity-100"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                )}
                {h.connected ? (
                  <Wifi className="h-3.5 w-3.5 text-ok" />
                ) : (
                  <WifiOff className="h-3.5 w-3.5 text-ink-muted" />
                )}
              </div>
            </div>

            {h.last_error && (
              <div className="break-words rounded-lg bg-bad/10 px-2 py-1 text-[11px] text-bad" title={h.last_error}>
                SSH: {h.last_error}
              </div>
            )}

            {isEditing && (
              <div className="space-y-2 rounded-xl border border-line-strong bg-surface p-2.5 text-xs">
                {isSSH && (
                  <>
                    <div className="grid grid-cols-3 gap-1.5">
                      <input
                        value={editHostAddr}
                        onChange={(e) => setEditHostAddr(e.target.value)}
                        placeholder="user@host or alias"
                        className="col-span-2 rounded-lg border border-line bg-canvas px-2 py-1 font-mono text-[11px] text-ink focus:border-accent focus:outline-none"
                      />
                      <input
                        value={editPort}
                        onChange={(e) => setEditPort(e.target.value)}
                        placeholder="Port 22"
                        className="rounded-lg border border-line bg-canvas px-2 py-1 font-mono text-[11px] text-ink focus:border-accent focus:outline-none"
                      />
                    </div>
                    <input
                      type="password"
                      value={editPassword}
                      onChange={(e) => {
                        setEditPassword(e.target.value);
                        if (e.target.value) setClearPassword(false);
                      }}
                      placeholder={
                        h.has_password
                          ? "New password (leave blank to keep saved)"
                          : "Password (blank = passwordless / key)"
                      }
                      className="w-full rounded-lg border border-line bg-canvas px-2 py-1 text-[11px] text-ink placeholder-ink-muted focus:border-accent focus:outline-none"
                    />
                    {h.has_password && (
                      <label className="flex items-center gap-1.5 text-[11px] text-ink-muted">
                        <input
                          type="checkbox"
                          checked={clearPassword}
                          onChange={(e) => setClearPassword(e.target.checked)}
                        />
                        Clear saved password (use key / passwordless)
                      </label>
                    )}
                    <input
                      value={editIdentity}
                      onChange={(e) => setEditIdentity(e.target.value)}
                      placeholder="Identity file (optional)"
                      className="w-full rounded-lg border border-line bg-canvas px-2 py-1 font-mono text-[11px] text-ink placeholder-ink-muted focus:border-accent focus:outline-none"
                    />
                  </>
                )}

                <input
                  value={pathDraft}
                  onChange={(e) => setPathDraft(e.target.value)}
                  placeholder={isSSH ? "/home/user/project" : "C:\\path\\to\\project"}
                  className="w-full rounded-lg border border-line-strong bg-canvas px-2.5 py-1.5 font-mono text-xs text-ink focus:border-accent focus:outline-none"
                />
                <div className="flex items-center justify-between gap-1">
                  <button
                    type="button"
                    onClick={() => void browseDirs(h.id, pathDraft)}
                    className="inline-flex items-center gap-1 rounded-md bg-surface-hover px-2.5 py-1 text-xs text-ink hover:opacity-90"
                  >
                    <FolderOpen className="h-3.5 w-3.5" /> Browse
                  </button>
                  <div className="ml-auto flex gap-1">
                    <button
                      type="button"
                      onClick={() => setEditingHost(null)}
                      className="rounded-md px-2 py-1 text-xs text-ink-muted hover:bg-surface-hover"
                    >
                      Cancel
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        if (isSSH) {
                          onUpsertSSHHost({
                            id: h.id,
                            host: editHostAddr.trim() || h.host,
                            port: editPort.trim() ? Number(editPort.trim()) : null,
                            workspace: pathDraft.trim() || "/",
                            identity_file: editIdentity.trim(),
                            password: editPassword || undefined,
                            clear_password: clearPassword,
                            auto_test: true,
                            select: active,
                          });
                        } else {
                          onConfigureWorkspace(h.id, pathDraft.trim());
                        }
                        setEditingHost(null);
                      }}
                      className="inline-flex items-center gap-1 rounded-md bg-accent px-2.5 py-1 text-xs font-medium text-accent-ink hover:bg-accent-hover"
                    >
                      <Check className="h-3.5 w-3.5" /> {isSSH ? "Save & Test" : "Apply"}
                    </button>
                  </div>
                </div>
                {browseErr && <div className="text-xs text-bad">{browseErr}</div>}
                {browsingDirs.length > 0 && (
                  <div className="max-h-36 space-y-0.5 overflow-y-auto rounded-lg border border-line bg-codebg p-1 font-mono text-xs">
                    {browseParent && (
                      <button
                        type="button"
                        onClick={() => void browseDirs(h.id, browseParent)}
                        className="block w-full truncate rounded px-2 py-1 text-left text-accent hover:bg-surface-hover"
                      >
                        .. (parent)
                      </button>
                    )}
                    {browsingDirs.map((d) => (
                      <button
                        key={d}
                        type="button"
                        onClick={() => void browseDirs(h.id, d)}
                        className="block w-full truncate rounded px-2 py-1 text-left text-ink-secondary hover:bg-surface-hover hover:text-ink"
                      >
                        {d}
                      </button>
                    ))}
                  </div>
                )}
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}
