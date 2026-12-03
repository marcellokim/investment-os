#!/usr/bin/env bash
# Update only the installed history parser, preserving the encrypted enrollment.
set -euo pipefail
if [[ $EUID == 0 || ! -t 0 || ! -t 1 || ! -t 2 ]]; then
    printf 'Run as your normal WSL user in a private terminal.\n' >&2
    exit 2
fi
payload="$HOME/.local/share/investment-os/kis-market-history-update-v2.py"
expected=f07b6692e687f6d8ec8f67be3d97ba204e3c4cb3fc9d965864626c7092ec3fd1
previous=1878b6e8fe2cae7fddded22a6fae231752537c1d03f2d7077ca44ef95907aba6
printf '%s  %s\n' "$expected" "$payload" | /usr/bin/sha256sum -c -
/usr/bin/sudo -- /bin/bash -c '
    set -euo pipefail
    export PATH=/usr/sbin:/usr/bin:/sbin:/bin
    umask 077
    uid=${SUDO_UID:?}
    [[ $uid =~ ^[1-9][0-9]*$ ]]
    entry=$(getent passwd "$uid")
    operator=${entry%%:*}
    [[ $operator =~ ^[a-z_][a-z0-9_-]*$ && $(id -u "$operator") == "$uid" ]]
    unit=kis-investment-market
    lib=/usr/local/lib/kis-investment-market
    dest=$lib/kis_quote_check.py
    exec 9>/run/kis-investment-market-install.lock
    flock -n 9
    [[ $(stat -c "%u:%a" "$lib") == 0:755 && $(stat -c "%u:%a" "$dest") == 0:644 && ! -L $dest ]]
    [[ $(stat -c "%u:%a" "/run/$unit.sock") == "$uid:600" ]]
    systemctl is-active --quiet "$unit.socket"
    stage=$(mktemp -d "$lib/.update.XXXXXXXX")
    applied=0
    cleanup() {
        rc=$?
        trap - EXIT
        if (( applied )); then
            mv -T -- "$stage/old.py" "$dest"
            systemctl restart "$unit.service" >&2 || :
        fi
        rm -f -- "$stage/old.py" "$stage/new.py"
        rmdir -- "$stage"
        exit "$rc"
    }
    trap cleanup EXIT
    trap "exit 130" INT
    trap "exit 143" TERM
    health() {
        runuser -u "$operator" -- /usr/bin/python3.12 -I -B "$lib/kis_market_service.py" health
    }
    if printf "%s  %s\n" "$2" "$dest" | sha256sum -c --status -; then
        health
        printf "KIS history update already installed.\n"
        exit 0
    fi
    printf "%s  %s\n" "$3" "$dest" | sha256sum -c -
    install -m 0644 -- "$dest" "$stage/old.py"
    install -m 0644 -- "$1" "$stage/new.py"
    printf "%s  %s\n" "$2" "$stage/new.py" | sha256sum -c -
    /usr/bin/python3.12 -I -B -c "import pathlib,sys; compile(pathlib.Path(sys.argv[1]).read_bytes(), sys.argv[1], '\''exec'\'')" "$stage/new.py"
    applied=1
    mv -T -- "$stage/new.py" "$dest"
    systemctl restart "$unit.service"
    health
    applied=0
    printf "KIS history update complete. Credentials unchanged.\n"
' kis-market-update "$payload" "$expected" "$previous"
