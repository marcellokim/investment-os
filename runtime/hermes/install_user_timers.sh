#!/usr/bin/env bash
# Render and enable Investment OS local user systemd timers (no sudo, no broker write access).
set -euo pipefail

script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
repo_root=$(cd -- "$script_dir/../.." && pwd -P)
template_dir="$script_dir/systemd"
target_dir="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
mkdir -p "$target_dir"

units=(
    invos-pre-open.service
    invos-pre-open.timer
    invos-post-close.service
    invos-post-close.timer
    invos-ws-intraday.service
    invos-ws-intraday.timer
    invos-intraday-guard.service
    invos-intraday-guard.timer
    invos-minute-archive.service
    invos-minute-archive.timer
    invos-pit-update.service
    invos-pit-update.timer
)

for unit in "${units[@]}"; do
    sed -e "s|\${repoRoot}|$repo_root|g" -e "s|\${userHome}|$HOME|g" \
        "$template_dir/$unit" > "$target_dir/$unit"
    chmod 0644 "$target_dir/$unit"
done

/usr/bin/systemd-analyze --user verify "${units[@]/#/$target_dir/}"
systemctl --user daemon-reload
systemctl --user enable --now invos-pre-open.timer invos-post-close.timer invos-ws-intraday.timer invos-intraday-guard.timer invos-minute-archive.timer invos-pit-update.timer
systemctl --user list-timers --all 'invos-*' --no-pager
