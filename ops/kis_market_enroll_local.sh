#!/usr/bin/env bash
# Run as the WSL operator from a private terminal, not as root.
set -euo pipefail
if [[ $EUID == 0 || ! -t 0 || ! -t 1 || ! -t 2 ]]; then
    printf 'Run this as your normal WSL user from your private terminal.\n' >&2
    exit 2
fi
archive="$HOME/.local/share/investment-os/kis-market-release-v1.tar"
expected=12e6793be32caf732a5f8af4b12e09c675dbbe96632d09f2689ddb5c19ed81a6
printf '%s  %s\n' "$expected" "$archive" | /usr/bin/sha256sum -c -
/usr/bin/sudo -- /bin/bash -c '
    set -euo pipefail
    umask 077
    stage=$(/usr/bin/mktemp -d /run/kis-market-release.XXXXXXXX)
    trap '\''/usr/bin/rm -rf -- "$stage"'\'' EXIT
    /usr/bin/install -m 0600 -- "$1" "$stage/release.tar"
    printf "%s  %s\n" "$2" "$stage/release.tar" | /usr/bin/sha256sum -c -
    /usr/bin/tar --extract --file="$stage/release.tar" --directory="$stage" --no-same-owner --no-same-permissions
    /bin/bash "$stage/kis_market_install.sh"
' kis-market-enroll "$archive" "$expected"
