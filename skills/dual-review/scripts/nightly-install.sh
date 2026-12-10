#!/usr/bin/env bash
# Installs the nightly review on kilo: a copy of these scripts in
# ~/.local/share/nightly-review (so a plugin update never changes a pass that
# is running) and the user timer. Run again after each plugin update.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
dest=$HOME/.local/share/nightly-review
mkdir -p "$dest.new"
cp "$here"/{nightly.sh,review.sh,remote.sh,finding.schema.json,sorted.schema.json,proxy.ts,relay.ts,allowed-hosts.txt,repo-align.ts} "$dest.new/"
rm -rf -- "$dest.old"; [[ -d $dest ]] && mv "$dest" "$dest.old"
mv "$dest.new" "$dest"; rm -rf -- "$dest.old"
install -d "$HOME/.config/systemd/user"
install -m 644 "$here/nightly-review.service" "$here/nightly-review.timer" "$HOME/.config/systemd/user/"
export XDG_RUNTIME_DIR=${XDG_RUNTIME_DIR:-/run/user/$(id -u)}
systemctl --user daemon-reload
systemctl --user enable --now nightly-review.timer
systemctl --user list-timers nightly-review.timer --no-pager
