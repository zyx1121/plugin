#!/usr/bin/env bash
# Runs on the sandbox host, fed through `ssh sandbox bash -s` by review.sh.
# Every argument arrives base64-encoded, so ssh never re-parses user data:
#   model repo branch sha base round effort intent schema review_id proxy relay hosts
# All work happens inside main(), so bash has read the whole script before
# any child process can touch stdin.
set -euo pipefail

main() {
  umask 077 # review dirs and copied sign-ins stay private to this user
  export PATH="$HOME/.local/bin:$PATH"
  die() { echo "remote.sh: $*" >&2; exit 2; }
  # Codex reports a refused or failed turn on stdout as JSON, not on stderr.
  codex_failed() {
    local why
    why=$(jq -r 'select(.type == "turn.failed" or .type == "error") | .error.message // .message // empty' \
      "$state/events.jsonl" 2>/dev/null | tail -n 1 || true)
    die "codex failed: ${why:-$(tail -c 2000 "$state/err")}"
  }
  d() { printf '%s' "$1" | base64 -d; }

  [[ $# -eq 13 ]] || die "expected 13 arguments, got $#"
  local model repo branch sha base round effort intent rid
  model=$(d "$1") repo=$(d "$2") branch=$(d "$3") sha=$(d "$4")
  base=$(d "$5") round=$(d "$6") effort=$(d "$7") intent=$(d "$8") rid=$(d "${10}")

  [[ $model == codex || $model == gemini || $model == copilot ]] || die "bad model"
  [[ $repo =~ ^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$ && $repo != *..* ]] || die "bad repo"
  git check-ref-format --branch "$branch" >/dev/null 2>&1 || die "bad branch"
  git check-ref-format --branch "$base" >/dev/null 2>&1 || die "bad base"
  [[ $sha =~ ^[0-9a-f]{40}$ ]] || die "bad sha"
  [[ $round == 1 || $round == 2 ]] || die "bad round"
  [[ $effort =~ ^(low|medium|high|xhigh)$ ]] || die "bad effort"
  [[ -n $intent ]] || die "empty intent"
  [[ $rid =~ ^[A-Za-z0-9_.-]{1,64}$ ]] || die "bad review id"

  # One dir per branch and review: a readable slug plus a hash of repo, branch
  # and review id, so feat/a and feat-a differ and two reviews of one branch
  # never share a session id.
  local key work src state home
  key=$(printf '%s' "$branch" | tr -c 'A-Za-z0-9._-' '-' | cut -c1-40)-$(printf '%s' "$repo:$branch:$rid" | sha256sum | cut -c1-16)
  work=$HOME/p/$repo/review-$key
  src=$work/$model
  state=$work/$model.state
  home=$work/$model.home
  # Only touch a dir this script created: a new one gets an owner marker, an
  # existing one without the marker is someone else's.
  # Both legs start in parallel, so create the dir and its marker under a lock.
  mkdir -p "$HOME/p/$repo"
  (
    flock 8
    if [[ -e $work ]]; then
      [[ -f $work/.review-owner ]] || die "$work exists but was not made by review.sh"
    else
      mkdir "$work" && printf '%s\n' "$repo:$branch" > "$work/.review-owner"
    fi
  ) 8>>"$HOME/p/$repo/.review.lock" || exit 2
  [[ $(cat "$work/.review-owner") == "$repo:$branch" ]] || die "$work belongs to another branch"
  mkdir -p "$state"
  touch "$work/.seeded" # `claim --reap` deletes the dir after 24 h idle

  exec 9>"$work/$model.lock"
  flock -n 9 || die "another $model review of $branch is running"

  # The proxy, the relay and the host allowlist travel as arguments, like the
  # schema, so the sandbox needs no checkout of this plugin. $net holds only
  # files this script writes; the jail mounts it read-only, so the reviewer
  # cannot edit the relay or replace the proxy socket.
  local net=$work/$model.net bun
  bun=$(command -v bun || true)
  [[ -n $bun ]] || bun=$HOME/.bun/bin/bun
  bun=$(readlink -f "$bun" 2>/dev/null || true)
  [[ -x $bun ]] || die "bun is not installed on the sandbox"
  rm -rf -- "$net"
  mkdir -p "$net"
  d "${11}" > "$state/proxy.ts"
  d "${12}" > "$net/relay.ts"
  # A line "<model> <host>" opens the host to that leg only; a bare host is
  # open to every leg. api.github.com stays Copilot-only: the other legs hold
  # no GitHub token, and no leg should reach a write API it does not need.
  d "${13}" | awk -v m="$model" 'NF == 1 { print $1 } NF == 2 && $1 == m { print $2 }' > "$state/allowed-hosts.txt"

  # $state is host-only: it is never mounted into the jail, so a reviewer
  # cannot plant symlinks where the host writes.
  rm -f -- "$state/schema.json"
  d "$9" > "$state/schema.json"
  # A new round 1 voids any earlier session and CLI home, so round 2 never
  # resumes a stale one and no earlier reviewer's config carries over.
  if [[ $round == 1 ]]; then
    rm -f -- "$state/id"
    rm -rf -- "$home"
  fi

  # The CLI home the reviewer sees: a per-review copy holding only the sign-in,
  # never the real ~/.codex, ~/.gemini or ~/.copilot, so a reviewer cannot plant config,
  # hooks or plugins that would run outside the jail later. Sessions stay in
  # it for round 2. rm before cp, so a planted symlink is replaced, not followed.
  # The reviewer can write inside $home between rounds, so refuse any
  # symlink on the paths the host writes to.
  mkdir -p "$home"
  local p
  for p in "$home/auth.json" "$home/antigravity-cli" "$home/antigravity-cli/antigravity-oauth-token" "$home/review-token"; do
    [[ -L $p ]] && die "$p is a symlink; delete $work and run round 1 again"
  done
  case $model in
    codex)
      rm -f -- "$home/auth.json"
      cp -- "$HOME/.codex/auth.json" "$home/auth.json" || die "codex is not signed in on the sandbox"
      ;;
    gemini)
      mkdir -p "$home/antigravity-cli"
      rm -f -- "$home/antigravity-cli/antigravity-oauth-token"
      cp -- "$HOME/.gemini/antigravity-cli/antigravity-oauth-token" "$home/antigravity-cli/" \
        || die "agy is not signed in on the sandbox"
      ;;
    copilot)
      # The token sits in a file, not in an env var or argv, so it never shows
      # in the process list. The jail reads it into the CLI's environment.
      rm -f -- "$home/review-token"
      cp -- "$HOME/.copilot/review-token" "$home/review-token" \
        || die "copilot has no token on the sandbox (~/.copilot/review-token)"
      # Only a fine-grained PAT with the Copilot Requests permission alone may
      # enter the jail. The OAuth token from 'copilot login' carries repo and
      # gist scopes, and the jail can reach api.github.com.
      [[ $(head -c 11 "$home/review-token") == github_pat_ ]] \
        || die "~/.copilot/review-token must be a fine-grained PAT (github_pat_) with only Copilot Requests"
      ;;
  esac

  # A fresh full clone every round: nothing from an earlier run survives, and
  # the diff never needs a lazy fetch, which would need credentials the jail hides.
  rm -rf -- "$src"
  gh repo clone "$repo" "$src" -- -q </dev/null >&2 || die "clone of $repo failed"
  git -C "$src" fetch -q origin "+refs/heads/$base:refs/remotes/origin/$base" "$sha" </dev/null \
    || die "fetch failed: base must be a branch on origin"
  git -C "$src" checkout -q --detach "$sha" || die "commit $sha not found on origin"

  local prompt
  if [[ $round == 1 ]]; then
    prompt="You are an adversarial code reviewer for $repo, branch $branch at commit $sha. Try to break the change; do not praise it.

Intent from the author:
$intent

Review the change from the merge base of refs/remotes/origin/$base to HEAD. Start with: git diff refs/remotes/origin/$base...HEAD

This checkout is disposable and you run in a jail: you may read files, run commands and tests, and edit files to prove an exploit or a fix. Nothing you change is kept. Do not push and do not call external services the project talks to.

Look for: security holes, data loss or corruption, wrong external side effects, broken existing behavior, crashes on common paths, and claims the code does not back up. Skip style, wording, formatting and lint; CI owns those.
Every finding needs a concrete failure: the input or state, and the wrong result. Prefer findings you reproduced. Mark every finding status \"new\". Give verdict \"fail\" if any finding is blocking."
  else
    prompt="The author pushed fixes. This is a fresh checkout of $branch at $sha. Run: git diff refs/remotes/origin/$base...HEAD

For each finding from your previous review, set status \"fixed\" or \"still_open\" after checking the code, and run the reproduction again where you had one. Then check whether the fixes broke anything else; mark such findings \"new\". Only security holes and data loss count as blocking among new findings. Give verdict \"fail\" if any finding that is not fixed is blocking."
  fi

  # The jail: the whole filesystem read-only; home, /tmp and /run replaced by
  # empty tmpfs; then only the checkout (writable), the schema (read-only),
  # the per-review CLI home and the proxy socket mounted back; and a clean
  # environment. The jail has its own empty network namespace (#139): its
  # loopback is private, so a dev server on the sandbox is out of reach. The
  # model API is reached through relay.ts (127.0.0.1:3128 in the jail), which
  # pipes to the allowlist proxy that runs outside, resolves DNS and refuses
  # every host not in allowed-hosts.txt. Every writable tree except the CLI home is a size-capped
  # tmpfs, so a runaway test fills its own cap, not the host disk (#134). The
  # checkout is copied into its tmpfs from a read-only seed mount. Other repos, gh, ssh keys, the agent socket, user sockets and
  # the other model's tokens are invisible.
  local proxy_url=http://127.0.0.1:3128 proxy_pid
  # The proxy runs outside the jail, one per leg; kill only this pid when the
  # leg ends. Its deny log (host and reason) lands in $state/proxy.log.
  "$bun" "$state/proxy.ts" "$net/proxy.sock" "$state/allowed-hosts.txt" > /dev/null 2> "$state/proxy.log" </dev/null &
  proxy_pid=$!
  # Expand the pid now: proxy_pid is local and gone when the trap fires.
  trap "kill $proxy_pid 2>/dev/null || true" EXIT
  local _
  for _ in $(seq 100); do [[ -S $net/proxy.sock ]] && break; sleep 0.1; done
  [[ -S $net/proxy.sock ]] || die "proxy did not start: $(tail -c 500 "$state/proxy.log")"

  jail() {
    local args=(--ro-bind / / --size 134217728 --tmpfs "$HOME" --size 1073741824 --tmpfs /tmp
      --size 1073741824 --tmpfs /run --dev /dev --proc /proc
      --unshare-net --ro-bind "$net" /run/review-net --ro-bind "$bun" /run/review-bun
      --ro-bind "$HOME/.local/bin" "$HOME/.local/bin" --ro-bind "$HOME/.local/lib" "$HOME/.local/lib"
      --ro-bind "$state/schema.json" "$HOME/.review-schema.json"
      --ro-bind "$src" /run/review-seed --size 2147483648 --tmpfs "$src" --chdir "$src" --die-with-parent --unshare-pid --unshare-ipc
      --clearenv --setenv HOME "$HOME" --setenv PATH "$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin"
      --setenv LANG C.UTF-8 --setenv TERM dumb
      --setenv HTTPS_PROXY "$proxy_url" --setenv HTTP_PROXY "$proxy_url"
      --setenv ALL_PROXY "$proxy_url" --setenv NO_PROXY "")
    case $model in
      gemini) args+=(--bind "$home" "$HOME/.gemini") ;;
      codex) args+=(--bind "$home" "$HOME/.codex") ;;
      copilot) args+=(--bind "$home" "$HOME/.copilot") ;;
    esac
    # Seed the capped checkout tmpfs, start the relay and wait until it
    # listens, then run the reviewer. The relay exits with the reviewer, whose
    # pid it watches (exec keeps the shell's pid).
    bwrap "${args[@]}" bash -c '
      cp -a /run/review-seed/. . || exit 1
      /run/review-bun /run/review-net/relay.ts /run/review-net/proxy.sock 3128 &
      for _ in $(seq 100); do (exec 3<>/dev/tcp/127.0.0.1/3128) 2>/dev/null && break; sleep 0.1; done
      exec "$@"' seed "$@" </dev/null
  }

  case $model in
    gemini)
      [[ -x $HOME/.local/bin/agy ]] || die "agy is not installed on the sandbox"
      # accept-edits, not the default auto mode: auto starts agy's own
      # namespace sandbox, which cannot nest inside the jail (EPERM).
      local settings='{"enableTerminalSandbox":false,"permissions":{"allow":["command(*)","write_file(*)","read_file(*)"]}}'
      local args=(-p="$prompt" --mode=accept-edits --model "gemini-4-neon-$effort" --output-format json
        --json-schema "$HOME/.review-schema.json" --settings "$settings" --print-timeout 1500s)
      if [[ $round == 2 ]]; then
        local id; id=$(cat "$state/id" 2>/dev/null || true)
        [[ -n $id && $id != null ]] || die "no round 1 conversation to resume"
        args+=(--conversation "$id")
      fi
      jail "$HOME/.local/bin/agy" "${args[@]}" > "$state/raw.json" 2> "$state/err" || true
      [[ $(jq -r '.status // "ERROR"' "$state/raw.json" 2>/dev/null) == SUCCESS ]] \
        || die "agy failed: $(tail -c 2000 "$state/err") $(head -c 2000 "$state/raw.json")"
      local tid; tid=$(jq -r '.conversation_id // empty' "$state/raw.json")
      jq -r '.response' "$state/raw.json" > "$state/out.json"
      ;;
    codex)
      [[ -x $HOME/.local/bin/codex ]] || die "codex is not installed on the sandbox"
      # Codex cannot nest its own bwrap sandbox inside the jail, so the jail
      # is the sandbox and Codex runs with full access inside it.
      local common=(-c "model_reasoning_effort=$effort" --output-schema "$HOME/.review-schema.json"
        --json --skip-git-repo-check)
      if [[ $round == 1 ]]; then
        jail "$HOME/.local/bin/codex" exec -C "$src" -s danger-full-access "${common[@]}" "$prompt" \
          > "$state/events.jsonl" 2> "$state/err" || codex_failed
      else
        local id; id=$(cat "$state/id" 2>/dev/null || true)
        [[ -n $id ]] || die "no round 1 session to resume"
        jail "$HOME/.local/bin/codex" exec resume -c sandbox_mode=danger-full-access "${common[@]}" "$id" "$prompt" \
          > "$state/events.jsonl" 2> "$state/err" || codex_failed
      fi
      # The report is the last agent message on stdout; nothing is read back
      # from a path the reviewer could write.
      jq -s -r 'map(select(.type == "item.completed" and .item.type == "agent_message")) | last | .item.text // empty' \
        "$state/events.jsonl" > "$state/out.json"
      local tid; tid=$(jq -r 'select(.type == "thread.started") | .thread_id' "$state/events.jsonl" | head -1)
      ;;
    copilot)
      [[ -x $HOME/.local/bin/copilot ]] || die "copilot is not installed on the sandbox"
      # The Copilot CLI has no output schema flag, so the schema goes in the
      # prompt and the jq check below enforces it. The jail is the sandbox:
      # every tool is allowed inside it, built-in MCP servers are off and the
      # fresh CLI home has no user MCP config.
      local cprompt="$prompt

Reply with one JSON object and nothing else: no prose and no code fence. It must follow this JSON schema:
$(cat "$state/schema.json")"
      local args=(-p "$cprompt" --model gpt-6.1-sol --reasoning-effort "$effort" --allow-all-tools --allow-all-paths
        --disable-builtin-mcps --no-ask-user --no-auto-update --output-format json
        --excluded-tools skill task)
      if [[ $round == 2 ]]; then
        local id; id=$(cat "$state/id" 2>/dev/null || true)
        [[ $id =~ ^[0-9a-f-]{36}$ ]] || die "no round 1 session to resume"
        args+=(--resume "$id")
      fi
      # The CLI unpacks about 325 MiB into its cache on start, more than the
      # 128 MiB home tmpfs holds, so the cache goes to the 1 GiB /tmp.
      copilot_run() {
        # The CLI unpacks about 325 MiB into its cache on start, more than the
        # 128 MiB home tmpfs holds, so the cache goes to the 1 GiB /tmp.
        jail bash -c 'export COPILOT_CACHE_HOME=/tmp/copilot-cache
          COPILOT_GITHUB_TOKEN=$(cat "$HOME/.copilot/review-token") exec "$HOME/.local/bin/copilot" "$@"' copilot "$@" \
          > "$state/events.jsonl" 2> "$state/err" || true
        local cerr; cerr=$(jq -rR 'fromjson? | select(.type == "session.error") | .data.message' "$state/events.jsonl" | tail -n 1)
        [[ -z $cerr ]] || die "copilot failed: $cerr $(tail -c 1000 "$state/err")"
        # The report is the last non-empty agent message on stdout, with a code
        # fence removed if the model added one anyway. Nothing is read back
        # from a path the reviewer could write.
        jq -rRs '[split("\n")[] | fromjson? | select(.type == "assistant.message" and (.data.content // "") != "")
          | .data.content] | last // "" | sub("^\\s*```(json)?\\s*"; "") | sub("\\s*```\\s*$"; "")' \
          "$state/events.jsonl" > "$state/out.json"
        tid=$(jq -rR 'fromjson? | select(.type == "result") | .sessionId' "$state/events.jsonl" | tail -n 1)
      }
      local tid=
      copilot_run "${args[@]}"
      # Copilot has no schema flag and sometimes answers in prose. Ask once
      # more in the same session for the JSON alone; the check below decides.
      if ! jq -e 'type == "object" and has("verdict")' "$state/out.json" >/dev/null 2>&1 && [[ $tid =~ ^[0-9a-f-]{36}$ ]]; then
        copilot_run -p "Send your review again as one JSON object that follows the schema I gave you. Output only the JSON." \
          "${args[@]:2}" --resume "$tid"
      fi
      ;;
  esac

  # Exactly one report that matches the schema, then the host's metadata,
  # which the report cannot override.
  jq -e -s '
    length == 1 and (.[0] | type == "object" and (keys == ["findings", "verdict"])
      and (.verdict == "pass" or .verdict == "fail") and (.findings | type == "array")
      and all(.findings[];
        type == "object" and (keys == ["failure", "file", "fix", "line", "severity", "status", "title"])
        and (.severity | IN("blocking", "issue", "nit")) and (.status | IN("new", "still_open", "fixed"))
        and (.line | type == "number" and . == floor) and ([.file, .title, .failure, .fix] | all(type == "string"))))' \
    "$state/out.json" >/dev/null 2>&1 || die "$model returned no valid report: $(head -c 2000 "$state/out.json")"
  # Publish the session id only after a valid report, so round 2 resumes this run.
  [[ -n ${tid:-} && ${tid:-} != null ]] && printf '%s\n' "$tid" > "$state/id"
  jq -c --arg m "$model" --arg s "$sha" --argjson r "$round" '. + {model: $m, sha: $s, round: $r}' "$state/out.json"
}

main "$@"
