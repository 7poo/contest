#!/usr/bin/env bash
# PreToolUse guard for a Bash/shell tool, shared by Claude Code (.claude/settings.json)
# and Codex CLI (.codex/hooks.json). Blocks two things no declarative permission
# rule reliably catches because they can be reached through any shell idiom:
#   1. writes to fintwin.db, .env, or uv.lock (>, rm, sed -i, truncate, dd, tee,
#      mv/cp, PowerShell Set-Content/Out-File/Remove-Item ...)
#   2. destructive/history-rewriting git commands (push --force, reset --hard,
#      clean -f, branch -D, commit --amend, rebase)
# Reads are never blocked. A write is blocked only when its TARGET is a
# protected file: `uv run --env-file .env ... 2>&1` or `grep X .env >/dev/null`
# are reads (the redirect goes elsewhere) and pass. Changed 2026-12-01 at the
# owner's request: the earlier rule paired ANY `>` with ANY mention of .env, so
# loading the env file to start the API was blocked as a false positive.
set -u

PYBIN=python
command -v python >/dev/null 2>&1 || PYBIN=python3
cmd=$("$PYBIN" -c "import sys, json
try:
    data = json.load(sys.stdin)
except Exception:
    data = {}
print(data.get('tool_input', {}).get('command', '') or '')
" 2>/dev/null)
if [ -z "$cmd" ]; then
  exit 0
fi

deny() {
  printf '%s\n' '{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"deny","permissionDecisionReason":"'"$1"'"}}'
  exit 0
}

# --- 1. protected-file writes ---
# .env.example is a normal, editable template.
sanitized=$(printf '%s' "$cmd" | sed 's/\.env\.example/ENVEXAMPLE/g')

# A protected path token: optional directory, then the file name, then a token end.
P='[^[:space:];&|<>]*(\.env|fintwin\.db[^[:space:];&|<>]*|uv\.lock)(["'"'"'[:space:];&|)]|$)'

write_target=0
# Redirect or tee whose target is a protected file (2>&1, >/dev/null, > out.txt pass).
printf '%s' "$sanitized" | grep -qE "(>{1,2}|:>)[[:space:]]*[\"']?$P" && write_target=1
printf '%s' "$sanitized" | grep -qE "\btee\b[^;&|]*[[:space:]][\"']?$P" && write_target=1
# Commands that delete, truncate, move or overwrite a file named in their arguments.
printf '%s' "$sanitized" | grep -qE "\b(rm|unlink|shred|truncate|mv|cp|install)\b[^;&|]*[[:space:]][\"']?$P" && write_target=1
printf '%s' "$sanitized" | grep -qE "\bsed\b[^;&|]*[[:space:]]-[a-zA-Z]*i[^;&|]*[[:space:]][\"']?$P" && write_target=1
printf '%s' "$sanitized" | grep -qE "\bdd\b[^;&|]*of=[\"']?$P" && write_target=1
# PowerShell write/delete cmdlets.
printf '%s' "$sanitized" | grep -qiE "\b(Set-Content|Add-Content|Out-File|Clear-Content|Remove-Item|Move-Item|Copy-Item|New-Item)\b[^;&|]*[[:space:]][\"']?$P" && write_target=1

if [ "$write_target" -eq 1 ]; then
  deny "Blocked: this command appears to write to a protected file (fintwin.db, .env, or uv.lock). Go through the app code path, .env.example, or uv sync/add instead."
fi

# --- 2. destructive / history-rewriting git ---
if echo "$cmd" | grep -qE '\bgit\b[^;&|]*(push[^;&|]*(--force|-f\b)|reset[^;&|]*--hard|clean[^;&|]*-f|branch[^;&|]*-D|commit[^;&|]*--amend|rebase)'; then
  deny "Blocked: destructive or history-rewriting git command. Confirm with the user before force-pushing, hard-resetting, or rewriting history."
fi

exit 0
