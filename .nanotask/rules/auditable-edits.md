# Auditable source edits

Prefer `edit` for focused source changes or Codex `apply_patch` for multi-file changes so each modified file has an auditable Diff card. Do not write one-off scripts to bulk overwrite source files. After worktree start or activation, use paths relative to the active worktree.
