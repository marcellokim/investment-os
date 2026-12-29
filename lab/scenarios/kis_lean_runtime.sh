#!/usr/bin/env bash
# On-demand, project-scoped Docker Engine for the KIS Lean research runner.
set -euo pipefail
umask 077
base="$HOME/.local/share/investment-os"
backtester="$base/kis-research-apps-f098dc7/backtester"
repo=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)
bin="$base/docker-rootless-29.10.1/bin"
rundir="${XDG_RUNTIME_DIR:?Run from the WSL user session}/investment-os-docker"
socket="unix://$rundir/docker.sock"
unit=investment-os-docker.service
image=quantconnect/lean@sha256:c9390a95823029135910fe6fc94d2c7f4eb23c1d732c22f4f02d71bf17eb7f54
docker=("$bin/docker" --host "$socket")

start() {
    if ! systemctl --user is-active --quiet "$unit"; then
        install -d -m 700 "$rundir"
        # Run the prerequisite check under the user's systemd service, not
        # inside the stdio client user namespace (where the caller is uid 0).
        systemd-run --user --unit="$unit" --property=Type=notify \
            --property=NotifyAccess=all --property=Delegate=yes --property=TimeoutStartSec=30 \
            --property="ExecStartPre=$bin/dockerd-rootless-setuptool.sh check" \
            --setenv=PATH="$bin:/usr/sbin:/usr/bin:/bin" --setenv=XDG_RUNTIME_DIR="$rundir" \
            --setenv=DOCKERD_ROOTLESS_ROOTLESSKIT_NET=slirp4netns \
            "$bin/dockerd-rootless.sh" --host "$socket" --data-root "$base/docker-data" \
            --pidfile "$rundir/docker.pid"
    fi
    if [[ $# == 1 ]]; then
        /usr/bin/env -i HOME="$1" PATH="$bin:/usr/sbin:/usr/bin:/bin" LANG=C.UTF-8 \
            "${docker[@]}" info --format 'Docker {{.ServerVersion}}; {{json .SecurityOptions}}; {{.Driver}}'
    else
        "${docker[@]}" info --format 'Docker {{.ServerVersion}}; {{json .SecurityOptions}}; {{.Driver}}'
    fi
}

run_sample() (
    local mode="$1" results_root="$2" scratch_home
    shift 2
    scratch_home=$(mktemp -d "${TMPDIR:-/tmp}/kis-lean-home.XXXXXX")
    trap 'rm -rf -- "$scratch_home"' EXIT
    start "$scratch_home" >&2
    /usr/bin/env -i HOME="$scratch_home" PATH="$bin:/usr/sbin:/usr/bin:/bin" DOCKER_HOST="$socket" \
        LANG=C.UTF-8 "$backtester/.venv/bin/python" -I -B "$repo/lab/scenarios/kis_lean_history.py" \
        "$mode" "$backtester" "$results_root" "$@"
)

case "${1:-}" in
    start) start ;;
    pull) start; "${docker[@]}" pull --platform linux/amd64 "$image" ;;
    check)
        "${docker[@]}" info --format 'Docker {{.ServerVersion}}; {{json .SecurityOptions}}; {{.Driver}}'
        "${docker[@]}" image inspect "$image" --format '{{json .RepoDigests}} {{.Os}}/{{.Architecture}}'
        ;;
    smoke)
        start
        scratch=${TMPDIR:-/tmp}
        scratch_home=$(mktemp -d "$scratch/kis-lean-home.XXXXXX")
        env -i HOME="$scratch_home" PATH="$bin:/usr/sbin:/usr/bin:/bin" DOCKER_HOST="$socket" \
            LANG=C.UTF-8 "$backtester/.venv/bin/python" -I -B "$repo/lab/scenarios/kis_lean_smoke.py" \
            "$backtester" "$base/lean-results"
        ;;
    history)
        if [[ $# != 2 || ${2:-} != /* ]]; then
            printf 'Usage: %s history <absolute private dataset directory>\n' "$0" >&2
            exit 2
        fi
        run_sample history "$base/lean-results" "$base/kis-history" "$2"
        ;;
    fixture)
        if [[ $# != 1 ]]; then
            printf 'Usage: %s fixture\n' "$0" >&2
            exit 2
        fi
        run_sample fixture "$base/lean-fixture-results"
        ;;
    scenario)
        if [[ $# != 2 || ${2:-} != /* ]]; then
            printf 'Usage: %s scenario <absolute scenario workspace>\n' "$0" >&2
            exit 2
        fi
        scratch_home=$(mktemp -d "${TMPDIR:-/tmp}/ios-scenario-home.XXXXXX")
        trap 'rm -rf -- "$scratch_home"' EXIT
        start "$scratch_home" >&2
        /usr/bin/env -i HOME="$scratch_home" PATH="$bin:/usr/sbin:/usr/bin:/bin" DOCKER_HOST="$socket" \
            LANG=C.UTF-8 "$backtester/.venv/bin/python" -I -B "$repo/lab/scenarios/scenario_lean.py" "$backtester" "$2"
        ;;
    stop) systemctl --user stop "$unit" ;;
    *) printf 'Usage: %s {start|pull|check|smoke|history|fixture|scenario|stop}\n' "$0" >&2; exit 2 ;;
esac
