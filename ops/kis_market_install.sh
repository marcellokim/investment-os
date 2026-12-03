#!/usr/bin/env bash
# First installation only. Execute from a verified root-owned staging directory.
set -euo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
umask 077
if [[ $EUID != 0 || ! -t 0 || ! -t 1 || ! -t 2 || ! ${SUDO_UID:-} =~ ^[1-9][0-9]*$ ]]; then
    printf 'Run the verified release from your private WSL terminal via sudo.\n' >&2
    exit 2
fi
src=$(builtin cd -- "${BASH_SOURCE[0]%/*}" && pwd -P)
[[ $src == /run/kis-market-release.* && $(stat -c '%u:%a' "$src") == 0:700 ]] || exit 2
uid=$SUDO_UID
entry=$(getent passwd "$uid")
operator=${entry%%:*}
[[ $operator =~ ^[a-z_][a-z0-9_-]*$ && $(id -u "$operator") == "$uid" ]] || exit 2
lib=/usr/local/lib/kis-investment-market
cfg=/etc/kis-investment-market
unit=kis-investment-market
units=/etc/systemd/system
exec 9>/run/kis-investment-market-install.lock
flock -n 9
for path in "$lib" "$cfg" "$units/$unit.service" "$units/$unit.socket" "/run/$unit.sock"; do
    if [[ -e $path || -L $path ]]; then
        printf 'Existing deployment detected. First installer did not change it.\n' >&2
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
        rm -f -- "$units/$unit.service" "$units/$unit.socket" "$lib/kis_market_service.py" "$lib/kis_quote_check.py" "$cfg/market.cred"
        rmdir -- "$lib" "$cfg" 2>/dev/null || :
        if (( started )); then "$ctl" daemon-reload >&2 || :; fi
    fi
    exit "$rc"
}
trap rollback EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
install -o root -g root -d -m 0755 "$lib"
install -o root -g root -d -m 0700 "$cfg"
install -o root -g root -m 0644 -- "$src/kis_market_service.py" "$src/kis_quote_check.py" "$lib/"
sed "s/@OPERATOR_UID@/$uid/g" "$src/$unit.service" > "$stage/$unit.service"
sed "s/@OPERATOR_USER@/$operator/g" "$src/$unit.socket" > "$stage/$unit.socket"
/usr/bin/systemd-analyze verify "$stage/$unit.service" "$stage/$unit.socket"
/usr/bin/python3.12 -I -B "$lib/kis_market_service.py" enroll
install -o root -g root -m 0644 -- "$stage/$unit.service" "$stage/$unit.socket" "$units/"
started=1
"$ctl" daemon-reload
"$ctl" enable --now "$unit.socket"
[[ $(stat -c '%u:%a' "/run/$unit.sock") == "$uid:600" ]]
/usr/sbin/runuser -u "$operator" -- /usr/bin/python3.12 -I -B "$lib/kis_market_service.py" health
"$ctl" is-active --quiet "$unit.socket"
"$ctl" is-active --quiet "$unit.service"
registered=1
printf 'KIS registration complete. No live API request was made.\n'
