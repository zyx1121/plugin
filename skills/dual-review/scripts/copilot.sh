#!/usr/bin/env bash
# Ask a model through the GitHub Copilot CLI, read-only.
#
#   copilot.sh ask [--model <id>] [--effort <level>] <prompt...>
#
# Runs on this machine in the current directory, so the model can read local,
# uncommitted files. The default model is gpt-6.1-sol; the Copilot seat decides
# which ids are available. Effort is low, medium, high (default) or xhigh.
# The run cannot write files, run commands or call MCP servers: the model sees
# only the view, glob and rg tools, user and built-in MCP servers are off, and
# a check confirms the git working tree is unchanged afterwards.
set -euo pipefail

die() { echo "copilot.sh: $*" >&2; exit 2; }

command -v copilot >/dev/null 2>&1 || die "copilot not found. Install it with
  brew install copilot-cli
then run 'copilot login' once in a terminal."
command -v jq >/dev/null 2>&1 || die "jq not found."

[[ ${1:-} == ask ]] || die "usage: copilot.sh ask [--model <id>] [--effort <level>] <prompt>"
shift
model=gpt-6.1-sol effort=high
while [[ $# -gt 0 ]]; do
  case $1 in
    --model) model=${2:?--model needs an id}; shift 2 ;;
    --effort) effort=${2:?--effort needs a level}; shift 2 ;;
    --) shift; break ;;
    *) break ;;
  esac
done
[[ $model =~ ^[A-Za-z0-9._-]{1,64}$ ]] || die "bad model id"
case $effort in low|medium|high|xhigh) ;; *) die "effort must be low, medium, high or xhigh" ;; esac
[[ $# -gt 0 ]] || die "ask needs a prompt"

prompt="$*

You may read files in the current directory for context. Do not edit files or run commands. Cite file:line or a URL for each claim."
(( ${#prompt} < 900000 )) || die "prompt is ${#prompt} bytes, over the 900000 limit"

snapshot() { git status --porcelain=v1 -uall 2>/dev/null; git diff 2>/dev/null | shasum; }
in_git=false
git rev-parse --show-toplevel >/dev/null 2>&1 && in_git=true
$in_git && before=$(snapshot)

# Only read tools are visible. MCP servers from the user config are dropped by
# the tool allowlist; built-in ones are disabled outright.
out=$(copilot -p "$prompt" --model "$model" --reasoning-effort "$effort" \
  --available-tools view glob rg --deny-tool shell --deny-tool write \
  --disable-builtin-mcps --no-custom-instructions --no-ask-user \
  --disallow-temp-dir --no-auto-update --output-format json </dev/null 2>&1) || true

if $in_git && [[ $(snapshot) != "$before" ]]; then
  die "the working tree changed during the Copilot run; inspect 'git status' before trusting anything"
fi

err=$(printf '%s\n' "$out" | jq -rR 'fromjson? | select(.type == "session.error") | .data.message' | tail -n 1)
[[ -z $err ]] || die "copilot failed: $err"
answer=$(printf '%s\n' "$out" | jq -rR 'fromjson? | select(.type == "assistant.message" and (.data.content // "") != "") | .data.content' | tail -n 1)
[[ -n $answer ]] || die "copilot returned no answer: $(printf '%s' "$out" | tail -c 2000)"
printf '%s\n' "$answer"
printf '%s\n' "$out" | jq -rR 'fromjson? | select(.type == "assistant.message") | .data.model' | sort -u | paste -sd, - \
  | { read -r used; printf '[%s %s] premium requests %s\n' "${used:-?}" "$effort" \
      "$(printf '%s\n' "$out" | jq -rR 'fromjson? | select(.type == "result") | .usage.premiumRequests // "?"')"; } >&2
