#!/usr/bin/env bash
# Runs on the sandbox host, fed through `ssh sandbox bash -s` by review.sh.
# Every argument arrives base64-encoded, so ssh never re-parses user data:
#   model repo branch sha base round effort intent schema review_id proxy relay hosts [from]
# With from (a sha), the review covers the merged range from..sha on base.
#   preflight model proxy relay hosts
# checks the same tools a review uses (bun, the proxy, the jail, the CLI and
# its sign-in) and exits 0 without reviewing anything.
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

  # The real bun binary. On the sandbox, bun on PATH can be the heavy shim
  # (~/shared/heavy-bin/bun -> _shim), a bash script that finds the real tool
  # by its own name; resolved and run as _shim, it finds nothing (#203). The
  # jail also bind-mounts this path and runs it with a bare PATH, so only an
  # ELF binary will do.
  find_bun() {
    local c r
    for c in $(type -aP bun) "$HOME/.bun/bin/bun"; do
      r=$(readlink -f "$c" 2>/dev/null) || continue
      [[ -f $r && -x $r && $(head -c 4 "$r") == $'\x7fELF' ]] || continue
      "$r" --version >/dev/null 2>&1 || die "$r does not run"
      printf '%s\n' "$r"; return 0
    done
    die "no bun binary on the sandbox (checked PATH and ~/.bun/bin; wrappers are skipped)"
  }

  # Start the allowlist proxy (one per leg) and wait for its socket. Its
  # deny log (host and reason) lands in <state>/proxy.log.
  start_proxy() { # state net
    "$bun" "$1/proxy.ts" "$2/proxy.sock" "$1/allowed-hosts.txt" > /dev/null 2> "$1/proxy.log" </dev/null &
    proxy_pid=$!
    local _
    for _ in $(seq 100); do [[ -S $2/proxy.sock ]] && break; sleep 0.1; done
    [[ -S $2/proxy.sock ]] || die "proxy did not start: $(tail -c 500 "$1/proxy.log")"
  }

  if [[ $# -eq 5 && $(d "$1") == preflight ]]; then
    local model pf bun
    model=$(d "$2")
    [[ $model == codex || $model == gemini ]] || die "bad model"
    bun=$(find_bun)
    command -v bwrap >/dev/null || die "bwrap is not installed on the sandbox"
    case $model in
      codex)
        [[ -x $HOME/.local/bin/codex ]] || die "codex is not installed on the sandbox"
        [[ -s $HOME/.codex/auth.json ]] || die "codex is not signed in on the sandbox"
        "$HOME/.local/bin/codex" --version >/dev/null 2>&1 || die "codex does not run" ;;
      gemini)
        [[ -x $HOME/.local/bin/agy ]] || die "agy is not installed on the sandbox"
        [[ -s $HOME/.gemini/antigravity-cli/antigravity-oauth-token ]] || die "agy is not signed in on the sandbox" ;;
    esac
    pf=$(mktemp -d)
    trap "kill \$proxy_pid 2>/dev/null; rm -rf -- '$pf'" EXIT
    d "$3" > "$pf/proxy.ts"; d "$4" > "$pf/relay.ts"; d "$5" > "$pf/allowed-hosts.txt"
    start_proxy "$pf" "$pf"
    # The relay runs in the jail from this bind mount; prove it can start there.
    bwrap --ro-bind / / --tmpfs /run --dev /dev --proc /proc --unshare-net --unshare-pid --die-with-parent \
      --ro-bind "$bun" /run/review-bun --clearenv --setenv PATH /usr/bin:/bin \
      /run/review-bun --version >/dev/null 2>"$pf/jail.err" \
      || die "bun does not run in the jail: $(tail -c 500 "$pf/jail.err")"
    echo "preflight ok: $model, bun $("$bun" --version) at $bun"
    exit 0
  fi

  [[ $# -eq 13 || $# -eq 14 ]] || die "expected 13 or 14 arguments, got $#"
  local model repo branch sha base round effort intent rid from=
  [[ $# -eq 14 ]] && from=$(d "${14}")
  model=$(d "$1") repo=$(d "$2") branch=$(d "$3") sha=$(d "$4")
  base=$(d "$5") round=$(d "$6") effort=$(d "$7") intent=$(d "$8") rid=$(d "${10}")

  [[ $model == codex || $model == gemini ]] || die "bad model"
  [[ $repo =~ ^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$ && $repo != *..* ]] || die "bad repo"
  git check-ref-format --branch "$branch" >/dev/null 2>&1 || die "bad branch"
  git check-ref-format --branch "$base" >/dev/null 2>&1 || die "bad base"
  [[ $sha =~ ^[0-9a-f]{40}$ ]] || die "bad sha"
  [[ $round == 1 || $round == 2 ]] || die "bad round"
  [[ $effort =~ ^(low|medium|high|xhigh)$ ]] || die "bad effort"
  [[ -n $intent ]] || die "empty intent"
  [[ $rid =~ ^[A-Za-z0-9_.-]{1,64}$ ]] || die "bad review id"
  [[ -z $from || ( $from =~ ^[0-9a-f]{40}$ && $round == 1 ) ]] || die "bad from"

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
  bun=$(find_bun)
  rm -rf -- "$net"
  mkdir -p "$net"
  d "${11}" > "$state/proxy.ts"
  d "${12}" > "$net/relay.ts"
  d "${13}" > "$state/allowed-hosts.txt"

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
  # never the real ~/.codex or ~/.gemini, so a reviewer cannot plant config,
  # hooks or plugins that would run outside the jail later. Sessions stay in
  # it for round 2. rm before cp, so a planted symlink is replaced, not followed.
  # The reviewer can write inside $home between rounds, so refuse any
  # symlink on the paths the host writes to.
  mkdir -p "$home"
  local p
  for p in "$home/auth.json" "$home/antigravity-cli" "$home/antigravity-cli/antigravity-oauth-token"; do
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
  esac

  # A fresh full clone every round: nothing from an earlier run survives, and
  # the diff never needs a lazy fetch, which would need credentials the jail hides.
  rm -rf -- "$src"
  gh repo clone "$repo" "$src" -- -q </dev/null >&2 || die "clone of $repo failed"
  git -C "$src" fetch -q origin "+refs/heads/$base:refs/remotes/origin/$base" "$sha" ${from:+"$from"} </dev/null \
    || die "fetch failed: base must be a branch on origin"
  git -C "$src" checkout -q --detach "$sha" || die "commit $sha not found on origin"

  local prompt
  if [[ -n $from ]]; then
    prompt="You are an adversarial code reviewer for $repo. These commits are already merged to $base; review them together as one change, from $from to $sha (HEAD). Try to break them; do not praise them.

What was merged:
$intent

Start with: git log --oneline $from..HEAD and git diff --stat $from..HEAD, then read the diff. Review high-risk areas first and hardest: auth, permissions and secrets; migrations, deletes and save paths; the lab door; money; email; writes to third-party systems; DNS and certificates.

This checkout is disposable and you run in a jail: you may read files, run commands and tests, and edit files to prove an exploit or a fix. Nothing you change is kept. Do not push and do not call external services the project talks to.

Look for: security holes, data loss or corruption, wrong external side effects, broken existing behavior, crashes on common paths, and claims the code does not back up. Skip style, wording, formatting and lint; CI owns those. Rate each finding against today's real users and data: a path production cannot reach is not blocking.
Every finding needs a concrete failure: the input or state, and the wrong result. Prefer findings you reproduced. Put the file path relative to the repo root and the line at HEAD. Mark every finding status \"new\". Give verdict \"fail\" if any finding is blocking."
  elif [[ $round == 1 ]]; then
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
  local proxy_url=http://127.0.0.1:3128
  # The proxy runs outside the jail, one per leg; kill only this pid when the
  # leg ends. Set the trap first, so a proxy that never opens its socket is
  # killed too. proxy_pid is global, so it is still set when the trap fires
  # after main returns.
  trap 'kill $proxy_pid 2>/dev/null || true' EXIT
  start_proxy "$state" "$net"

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
      local args=(-p="$prompt" --mode=accept-edits --model "gemini-4-hydrogen-$effort" --output-format json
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
      # Token use for the nightly cost cap: the sum over the run's turns.
      jq -s '[.[] | select(.type == "turn.completed") | .usage // {}]
        | {input_tokens: (map(.input_tokens // 0) | add // 0), cached_input_tokens: (map(.cached_input_tokens // 0) | add // 0),
           output_tokens: (map(.output_tokens // 0) | add // 0)}' "$state/events.jsonl" > "$state/usage.json" 2>/dev/null \
        || echo '{}' > "$state/usage.json"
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
  local usage='{}'
  [[ -s $state/usage.json ]] && usage=$(cat "$state/usage.json")
  jq -c --arg m "$model" --arg s "$sha" --argjson r "$round" --argjson u "$usage" \
    '. + {model: $m, sha: $s, round: $r, usage: $u}' "$state/out.json"
}

proxy_pid=
main "$@"
