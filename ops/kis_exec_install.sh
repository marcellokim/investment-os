#!/usr/bin/env bash
# First installation for isolated Gate D / Gate F-dev KIS execution service.
# Execute from a verified root-owned staging directory via sudo in a private terminal.
set -euo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
umask 077

mode="account-read-only"
operator=""

while (($# > 0)); do
    case "$1" in
        --mode)
            [[ $# -ge 2 ]] || { printf 'Missing value for --mode\n' >&2; exit 2; }
            mode=$2
            shift 2
            ;;
        --operator-user)
            [[ $# -ge 2 ]] || { printf 'Missing value for --operator-user\n' >&2; exit 2; }
            operator=$2
            shift 2
            ;;
        *)
            printf 'Usage: %s [--mode account-read-only|dev-micro-live] [--operator-user <username>]\n' "$0" >&2
            exit 2
            ;;
    esac
done

[[ $mode == account-read-only || $mode == dev-micro-live ]] || {
    printf 'Invalid mode: %s\n' "$mode" >&2
    exit 2
}
if [[ $EUID != 0 || ! -t 0 || ! -t 1 || ! -t 2 ]]; then
    printf 'Run the verified release from your private terminal via sudo.\n' >&2
    exit 2
fi
src=$(builtin cd -- "${BASH_SOURCE[0]%/*}" && pwd -P)
[[ $src == /run/kis-exec-release.* && $(stat -c '%u:%a' "$src") == 0:700 ]] || exit 2

if [[ -n $operator ]]; then
    [[ $operator =~ ^[a-z_][a-z0-9_-]*$ ]] || { printf 'Invalid operator username.\n' >&2; exit 2; }
    uid=$(id -u "$operator" 2>/dev/null) || { printf 'Unknown operator user: %s\n' "$operator" >&2; exit 2; }
    [[ $uid =~ ^[1-9][0-9]*$ ]] || { printf 'Operator user must be non-root.\n' >&2; exit 2; }
else
    [[ ${SUDO_UID:-} =~ ^[1-9][0-9]*$ ]] || { printf 'Run via sudo or pass --operator-user <username>.\n' >&2; exit 2; }
    uid=$SUDO_UID
    entry=$(getent passwd "$uid")
    operator=${entry%%:*}
fi

lib=/usr/local/lib/kis-investment-exec
cfg=/etc/kis-investment-exec
unit=kis-investment-exec
units=/etc/systemd/system
exec 9>/run/kis-investment-exec-install.lock
flock -n 9
for path in "$lib" "$cfg" "$units/$unit.service" "$units/$unit.socket" "/run/$unit.sock"; do
    if [[ -e $path || -L $path ]]; then
        printf 'Existing exec deployment detected. First installer did not change it.\n' >&2
        exit 2
    fi
done

ctl=/usr/bin/systemctl
stage=$(mktemp -d "$src/units.XXXXXXXX")
registered=0
started=0
rollback() {
    rc=$?
    trap - EXIT
    if (( ! registered )); then
        if (( started )); then
            "$ctl" disable --now "$unit.socket" >&2 || :
            "$ctl" stop "$unit.service" >&2 || :
        fi
        rm -f -- "$units/$unit.service" "$units/$unit.socket" "$cfg/exec.cred"
        rm -rf -- "$lib"
        rmdir -- "$cfg" 2>/dev/null || :
        if (( started )); then "$ctl" daemon-reload >&2 || :; fi
    fi
    exit "$rc"
}
trap rollback EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

install -o root -g root -d -m 0755 "$lib" "$lib/ops" "$lib/research" "$lib/research/scenarios"
install -o root -g root -d -m 0700 "$cfg"
install -o root -g root -m 0644 -- "$src/kis_exec_service.py" "$lib/ops/"
install -o root -g root -m 0644 -- "$src/research/"*.py "$lib/research/"
install -o root -g root -m 0644 -- "$src/research/scenarios/"*.py "$lib/research/scenarios/"
sed "s/@OPERATOR_UID@/$uid/g" "$src/$unit.service" > "$stage/$unit.service"
sed "s/@OPERATOR_USER@/$operator/g" "$src/$unit.socket" > "$stage/$unit.socket"
/usr/bin/systemd-analyze verify "$stage/$unit.service" "$stage/$unit.socket"
/usr/bin/python3.12 -I -B "$lib/ops/kis_exec_service.py" enroll --mode "$mode"
install -o root -g root -m 0644 -- "$stage/$unit.service" "$stage/$unit.socket" "$units/"
started=1
"$ctl" daemon-reload
"$ctl" enable --now "$unit.socket"
[[ $(stat -c '%u:%a' "/run/$unit.sock") == "$uid:600" ]]
/usr/sbin/runuser -u "$operator" -- /usr/bin/python3.12 -I -B "$lib/ops/kis_exec_service.py" health
"$ctl" is-active --quiet "$unit.socket"
"$ctl" is-active --quiet "$unit.service"
registered=1
printf 'KIS exec service installed (mode=%s). No live order was sent.\n' "$mode"
