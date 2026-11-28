#!/usr/bin/env bash
# PreToolUse guard for a Bash/shell tool, shared by Claude Code (.claude/settings.json)
# and Codex CLI (.codex/hooks.json). Blocks two things no declarative permission
# rule reliably catches because they can be reached through any shell idiom:
#   1. writes to fintwin.db, .env, or uv.lock (>, rm, sed -i, truncate, dd)
#   2. destructive/history-rewriting git commands (push --force, reset --hard,
#      clean -f, branch -D, commit --amend, rebase)
# Reads are never blocked: each check requires a write-like verb AND a match.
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
sanitized=$(printf '%s' "$cmd" | sed 's/\.env\.example/ENVEXAMPLE/g')

has_protected=0
echo "$cmd" | grep -qE 'fintwin\.db|uv\.lock' && has_protected=1
echo "$sanitized" | grep -qE '\.env([^[:alnum:]_.-]|$)' && has_protected=1

has_write_verb=0
echo "$cmd" | grep -qE '(>{1,2}|:>|\brm\b|\btruncate\b|\bdd\b|\bsed\b[^;&|]*-i)' && has_write_verb=1

if [ "$has_protected" -eq 1 ] && [ "$has_write_verb" -eq 1 ]; then
  deny "Blocked: this command appears to write to a protected file (fintwin.db, .env, or uv.lock). Go through the app code path, .env.example, or uv sync/add instead."
fi

# --- 2. destructive / history-rewriting git ---
if echo "$cmd" | grep -qE '\bgit\b[^;&|]*(push[^;&|]*(--force|-f\b)|reset[^;&|]*--hard|clean[^;&|]*-f|branch[^;&|]*-D|commit[^;&|]*--amend|rebase)'; then
  deny "Blocked: destructive or history-rewriting git command. Confirm with the user before force-pushing, hard-resetting, or rewriting history."
fi

exit 0
