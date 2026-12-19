// Present the wire formats emitted by the tool packs without changing ServerState.
export type ToolArgs = Record<string, unknown>;
type Kind = "read" | "edit" | "write" | "move" | "delete" | "terminal" | "search" | "directory" | "agent" | "transfer" | "lint" | "todo" | "other";
type Tone = "ok" | "bad" | "warn";
export type DiffLine = { text: string; kind: "add" | "remove" | "hunk" | "context" };
export type ResultRow = { label: string; detail?: string };
export type TerminalResult = { command: string; cwd: string; sections: { label: string; text: string }[] };
export type ToolDisplay = {
  kind: Kind;
  title: string;
  activity: string;
  badges: { text: string; tone?: Tone }[];
  host?: string;
  path?: string;
  code?: { text: string; note?: string };
  diff?: DiffLine[];
  terminal?: TerminalResult;
  rows?: ResultRow[];
  note?: string;
};

function object(raw: string): ToolArgs {
  try {
    const value: unknown = JSON.parse(raw);
    return value && typeof value === "object" && !Array.isArray(value) ? value as ToolArgs : {};
  } catch {
    return {};
  }
}

const lines = (text: string) => text ? text.replace(/\r?\n$/, "").split(/\r?\n/) : [];
export const basename = (path: string) => path.split(/[\\/]/).filter(Boolean).pop() ?? path;
export function fileLanguage(path: string) {
  const name = basename(path).toLowerCase();
  if (name === "dockerfile" || name === "containerfile") return "dockerfile";
  return name.includes(".") ? name.split(".").pop() ?? "" : "";
}

function editLines(before: string, after: string): DiffLine[] {
  const old = lines(before);
  const next = lines(after);
  if (before.replace(/\r\n/g, "\n") === after.replace(/\r\n/g, "\n")) return [];
  let start = 0;
  let end = 0;
  while (start < Math.min(old.length, next.length) && old[start] === next[start]) start++;
  // A final-newline-only change still affects the last line.
  if (start === old.length && start === next.length) start = Math.max(0, start - 1);
  else while (end < Math.min(old.length, next.length) - start && old[old.length - 1 - end] === next[next.length - 1 - end]) end++;
  return [
    ...old.slice(0, start).map((text): DiffLine => ({ text: ` ${text}`, kind: "context" })),
    ...old.slice(start, old.length - end).map((text): DiffLine => ({ text: `-${text}`, kind: "remove" })),
    ...next.slice(start, next.length - end).map((text): DiffLine => ({ text: `+${text}`, kind: "add" })),
    ...old.slice(old.length - end).map((text): DiffLine => ({ text: ` ${text}`, kind: "context" })),
  ];
}

function patchLines(patch: string): DiffLine[] {
  let inHunk = false;
  return lines(patch).map((text) => {
    if (text.startsWith("@@")) {
      inHunk = true;
      return { text, kind: "hunk" };
    }
    if (text.startsWith("diff ")) inHunk = false;
    if (!inHunk && /^(?:--- |\+\+\+ |diff |index )/.test(text)) return { text, kind: "context" };
    return { text, kind: text.startsWith("+") ? "add" : text.startsWith("-") ? "remove" : "context" };
  });
}

function readCode(name: string, output: string) {
  const body = name === "host_read" && /^\[[^\n]+\] .+ \(lines \d+-\d+ of \d+, \d+ bytes\)\r?\n/.test(output)
    ? output.slice(output.indexOf("\n") + 1) : output;
  const rows = lines(body);
  const last = rows.at(-1);
  const note = last && /^\.\.\. \(\d+ more lines; total \d+\)$/.test(last) ? rows.pop() : undefined;
  const numbered = rows.length > 0 && rows.every((line) => /^\s*\d+\|/.test(line));
  return { text: numbered ? rows.map((line) => line.replace(/^\s*\d+\|/, "")).join("\n") : note ? rows.join("\n") : body, note };
}

function terminalDisplay(name: string, args: ToolArgs, output: string, host?: string): ToolDisplay {
  const str = (key: string) => typeof args[key] === "string" ? args[key] as string : "";
  const process = name.startsWith("process_");
  const job = process ? object(output) : {};
  const jobId = str("process_id") || (typeof job.process_id === "string" ? job.process_id : "");
  const argv = Array.isArray(args.argv) ? args.argv.map((arg) => typeof arg === "string" && /^[\w./:@%+=,-]+$/.test(arg) ? arg : JSON.stringify(arg)).join(" ") : "";
  const command = str("command") || argv || (typeof job.command === "string" ? job.command : "");
  const cwd = str("cwd") || (typeof job.cwd === "string" ? job.cwd : command ? "." : "");
  const header = !process && output.match(/^(?:host=\S+ )?exit_code=(-?\d+) timed_out=(True|False) duration=[\d.]+s(?:\r?\n|$)/);
  const exit = header ? Number(header[1]) : typeof job.exit_code === "number" ? job.exit_code : undefined;
  const timeout = header ? header[2] === "True" : job.status === "timeout";
  const action = name === "process_output" ? "Read process output" : name === "process_kill" ? "Stop process" : "Run command";
  const title = name === "process_output" || name === "process_kill" ? `${action} ${jobId}`.trim() : command ? `$ ${command}` : action;
  const badges: ToolDisplay["badges"] = [];
  if (host) badges.push({ text: host });
  if (cwd) badges.push({ text: `in ${cwd}` });
  if (jobId && command && title.startsWith("$")) badges.push({ text: jobId });
  if (exit !== undefined) badges.push({ text: `exit ${exit}`, tone: exit === 0 ? "ok" : "bad" });
  if (timeout) badges.push({ text: "timeout", tone: "warn" });
  else if (exit === undefined && typeof job.status === "string") badges.push({ text: job.status });
  const sections: TerminalResult["sections"] = [];
  if (header) {
    const body = output.slice(header[0].length);
    const first = body.match(/^\[(stdout|stderr)\]\r?\n/);
    if (first) {
      const text = body.slice(first[0].length);
      const separator = first[1] === "stdout" ? /\r?\n\[stderr\]\r?\n/.exec(text) : null;
      sections.push({ label: `[${first[1]}]`, text: separator ? text.slice(0, separator.index) : text });
      if (separator) sections.push({ label: "[stderr]", text: text.slice(separator.index + separator[0].length) });
    } else if (body) sections.push({ label: "[output]", text: body });
  } else if (typeof job.output === "string") {
    sections.push({ label: "[combined output]", text: job.output });
  } else if (output && (!process || !Object.keys(job).length)) {
    sections.push({ label: "[output]", text: output });
  }
  const activity = command && title.startsWith("$")
    ? `Running ${host ? `[${host}] ` : ""}$ ${command}${cwd ? ` (in ${cwd})` : ""}`
    : name === "process_kill" ? `Stopping process ${jobId}` : name === "process_output" ? `Reading process output ${jobId}` : "Running command";
  return { kind: "terminal", title, activity: activity.trim(), badges, host, terminal: { command, cwd, sections } };
}

export function describeTool(name: string, args: ToolArgs, output?: string, isError = false): ToolDisplay {
  const str = (key: string) => typeof args[key] === "string" ? args[key] as string : "";
  const integer = (key: string, fallback: number) => typeof args[key] === "number" && Number.isFinite(args[key]) ? Math.max(1, Math.trunc(args[key] as number)) : fallback;
  const path = str("path");
  const hostArg = str("host");
  const host = hostArg && !hostArg.includes("://") && hostArg !== "local" ? `ssh://${hostArg}` : hostArg;
  const badges: ToolDisplay["badges"] = host ? [{ text: host }] : [];
  const base = { badges, host };
  const file = basename(path) || "file";
  switch (name) {
    case "read":
    case "host_read": {
      const start = integer("offset", 1);
      const range = `L${start}-${start + integer("limit", 200) - 1}`;
      badges.push({ text: range });
      return { ...base, kind: "read", title: `Read ${file}`, activity: `Reading ${file} (${range})${host ? ` on ${host}` : ""}`, path, code: !isError && output !== undefined ? readCode(name, output) : undefined };
    }
    case "edit":
    case "apply_patch": {
      const diff = name === "edit" ? editLines(str("old_string"), str("new_string")) : patchLines(str("patch"));
      badges.push({ text: `+${diff.filter((line) => line.kind === "add").length}`, tone: "ok" }, { text: `-${diff.filter((line) => line.kind === "remove").length}`, tone: "bad" });
      if (isError) badges.push({ text: "not applied", tone: "warn" });
      else if (args.replace_all === true) badges.push({ text: "per replacement" });
      return { ...base, kind: "edit", title: `Edit ${file}`, activity: `Editing ${file}`, path, diff };
    }
    case "write":
    case "host_write": {
      const text = str("content");
      badges.push({ text: `${lines(text).length} lines` }, { text: `${new TextEncoder().encode(text).length} B` });
      return { ...base, kind: "write", title: `Write ${file}`, activity: `Writing ${file}${host ? ` on ${host}` : ""}`, path, code: { text } };
    }
    case "move": {
      const target = `${str("src")} → ${str("dst")}`;
      return { ...base, kind: "move", title: `Move ${target}`, activity: `Moving ${target}`, path: str("dst") };
    }
    case "delete": return { ...base, kind: "delete", title: `Delete ${path || "path"}`, activity: `Deleting ${path || "path"}` };
    case "process": {
      const action = str("action");
      if (action === "start" || action === "output" || action === "kill") {
        return terminalDisplay(`process_${action}`, args, output ?? "", host);
      }
      const title = action === "list" ? "List processes" : "Manage processes";
      return { ...base, kind: "terminal", title, activity: title, terminal: { command: "", cwd: "", sections: output ? [{ label: "[processes]", text: output }] : [] } };
    }
    case "exec": case "exec_argv": case "host_exec": case "process_start": case "process_output": case "process_kill":
      return terminalDisplay(name, args, output ?? "", host);
    case "grep": case "glob": case "list_dir": case "host_list_dir": {
      const directory = name.endsWith("list_dir");
      const target = directory ? path || "." : JSON.stringify(str("pattern"));
      const verb = directory ? "List dir" : name === "grep" ? "Grep" : "Glob";
      const scope = str("glob_pattern") || str("root");
      if (scope) badges.push({ text: scope });
      let rows: ResultRow[] | undefined;
      let note: string | undefined;
      if (output !== undefined && !isError) {
        if (name === "host_list_dir") {
          const entries = object(output).entries;
          if (Array.isArray(entries)) rows = entries.flatMap((entry: unknown): ResultRow[] => {
            if (!entry || typeof entry !== "object" || !("path" in entry) || typeof entry.path !== "string") return [];
            return [{ label: entry.path, detail: "is_dir" in entry && entry.is_dir ? "directory" : "size" in entry ? `${entry.size} B` : undefined }];
          });
        } else {
          rows = lines(output).flatMap((line): ResultRow[] => {
            if (line === "(no matches)" || line === "(empty directory)") return [];
            if (/^\.\.\. \(capped at \d+ matches\)$/.test(line)) { note = line; return []; }
            const hit = name === "grep" ? line.match(/^(.+?):(\d+):(.*)$/) : null;
            const item = directory ? line.match(/^([df])\s+(\d+) (.*)$/) : null;
            return [hit ? { label: `${hit[1]}:${hit[2]}`, detail: hit[3] } : item ? { label: item[3], detail: item[1] === "d" ? "directory" : `${item[2]} B` } : { label: line }];
          });
        }
        if (rows) badges.unshift({ text: `${rows.length}${note ? "+" : ""} ${directory ? "items" : "matches"}` });
      }
      return { ...base, kind: directory ? "directory" : "search", title: `${verb} ${target}`, activity: `${directory ? "Listing" : "Searching"} ${target}${host ? ` on ${host}` : ""}`, rows, note };
    }
    case "subagent": {
      const action = str("action");
      const verb = action === "list" ? "List subagents" : action === "status" ? "Subagent status" : action === "wait" ? "Wait for subagents" : action === "cancel" ? "Cancel subagent" : "Manage subagents";
      const child = str("child_run_id");
      if (child) badges.push({ text: child });
      return { ...base, kind: "agent", title: verb, activity: child ? `${verb}: ${child}` : verb };
    }
    case "view_image":
      return { ...base, kind: "other", title: `View image ${file}`, activity: `Viewing image ${file}`, path };
    case "ask_human":
      return { ...base, kind: "other", title: `Ask user: ${str("question")}`, activity: "Waiting for user input" };
    case "web_fetch":
      return { ...base, kind: "other", title: `Fetch ${str("url")}`, activity: `Fetching ${str("url")}` };
    case "spawn_subagent": {
      const role = str("role") || "worker";
      return { ...base, kind: "agent", title: `Subagent [${role}]${args.background === true ? " (async)" : ""}`, activity: `Spawning subagent [${role}]` };
    }
    case "host_transfer": {
      const target = `${str("src_host")}:${str("src_path")} → ${str("dst_host")}:${str("dst_path")}`;
      return { ...base, kind: "transfer", title: `Transfer ${target}`, activity: `Transferring ${target}` };
    }
    case "read_lints": {
      const count = Array.isArray(args.paths) ? args.paths.length : str("paths").split(/[\r\n,]+/).filter((p) => p.trim()).length;
      const scope = count ? `${count} ${count === 1 ? "file" : "files"}` : "workspace";
      return { ...base, kind: "lint", title: `Lint ${scope}`, activity: `Linting ${scope}` };
    }
    case "todo_write": {
      const count = object(output ?? "").total;
      const items = typeof count === "number" ? count : Array.isArray(args.items) ? args.items.length : undefined;
      return { ...base, kind: "todo", title: "Update checklist", activity: "Updating checklist", badges: items === undefined ? badges : [{ text: `${items} tasks` }] };
    }
    default: {
      const title = name.replace(/_/g, " ") || "Tool";
      return { ...base, kind: "other", title, activity: `Running ${title}` };
    }
  }
}
