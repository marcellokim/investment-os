#!/usr/bin/env bash
# Idempotent local root-daemon sync for kis-investment-market & kis-investment-exec.
# Strictly preserves /etc/kis-investment-*/{market,exec}.cred (never reads or modifies credentials).
set -euo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
umask 077

operator=""
while (($# > 0)); do
    case "$1" in
        --operator-user)
            [[ $# -ge 2 ]] || { printf 'Missing value for --operator-user\n' >&2; exit 2; }
            operator=$2
            shift 2
            ;;
        *)
            printf 'Usage: sudo bash %s [--operator-user <username>]\n' "$0" >&2
            exit 2
            ;;
    esac
done

if [[ $EUID != 0 ]]; then
    printf 'Run via sudo: sudo bash %s\n' "$0" >&2
    exit 2
fi

script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
repo_root=$(cd -- "$script_dir/../.." && pwd -P)
units_dir=/etc/systemd/system
market_lib=/usr/local/lib/kis-investment-market
exec_lib=/usr/local/lib/kis-investment-exec
market_cred=/etc/kis-investment-market/market.cred
exec_cred=/etc/kis-investment-exec/exec.cred

for cred in "$market_cred" "$exec_cred"; do
    [[ -f $cred && ! -L $cred ]] || { printf 'Missing regular credential file: %s\n' "$cred" >&2; exit 2; }
done

if [[ -n $operator ]]; then
    [[ $operator =~ ^[a-z_][a-z0-9_-]*$ ]] || { printf 'Invalid operator username.\n' >&2; exit 2; }
    uid=$(id -u "$operator")
elif [[ -f "$units_dir/kis-investment-market.service" ]]; then
    uid=$(grep -oE '^Environment=KIS_OPERATOR_UID=[0-9]+' "$units_dir/kis-investment-market.service" | head -n1 | cut -d= -f3)
    [[ -n $uid ]] || { printf 'Could not detect KIS_OPERATOR_UID; pass --operator-user.\n' >&2; exit 2; }
    operator=$(getent passwd "$uid" | cut -d: -f1)
else
    [[ ${SUDO_UID:-} =~ ^[1-9][0-9]*$ ]] || { printf 'Pass --operator-user <username>.\n' >&2; exit 2; }
    uid=$SUDO_UID
    operator=$(getent passwd "$uid" | cut -d: -f1)
fi

cred_stat_before=$(stat -c '%i:%s:%Y' "$market_cred" "$exec_cred")
stage=$(mktemp -d /run/kis-sync.XXXXXX)
trap 'rm -rf -- "$stage"' EXIT

sync_tree() {
    local dst="$1"
    install -o root -g root -d -m 0755 \
        "$dst/runtime" \
        "$dst/runtime/core" "$dst/runtime/core/ledger" "$dst/runtime/core/kis_contract" \
        "$dst/runtime/broker"
    install -o root -g root -m 0644 "$repo_root/runtime/__init__.py" "$dst/runtime/"
    install -o root -g root -m 0644 "$repo_root/runtime/core/"*.py "$repo_root/runtime/core/"*.json "$dst/runtime/core/"
    install -o root -g root -m 0644 "$repo_root/runtime/core/ledger/"*.py "$dst/runtime/core/ledger/"
    install -o root -g root -m 0644 "$repo_root/runtime/core/kis_contract/"*.py "$dst/runtime/core/kis_contract/"
    install -o root -g root -m 0644 "$repo_root/runtime/broker/"*.py "$dst/runtime/broker/"
}

sync_tree "$market_lib"
sync_tree "$exec_lib"

for svc in kis-investment-market kis-investment-exec; do
    sed -e "s/@OPERATOR_UID@/$uid/g" "$repo_root/runtime/broker/systemd/$svc.service" > "$stage/$svc.service"
    sed -e "s/@OPERATOR_USER@/$operator/g" "$repo_root/runtime/broker/systemd/$svc.socket" > "$stage/$svc.socket"
done
/usr/bin/systemd-analyze verify \
    "$stage/kis-investment-market.service" "$stage/kis-investment-market.socket" \
    "$stage/kis-investment-exec.service" "$stage/kis-investment-exec.socket"

for svc in kis-investment-market kis-investment-exec; do
    install -o root -g root -m 0644 "$stage/$svc.service" "$stage/$svc.socket" "$units_dir/"
done

systemctl daemon-reload
systemctl restart kis-investment-market.service kis-investment-exec.service

cred_stat_after=$(stat -c '%i:%s:%Y' "$market_cred" "$exec_cred")
[[ "$cred_stat_before" == "$cred_stat_after" ]] || { printf 'CRITICAL: credential stat changed!\n' >&2; exit 3; }

/usr/sbin/runuser -u "$operator" -- /usr/bin/python3.12 -I -B "$market_lib/runtime/broker/kis_market_service.py" health
/usr/sbin/runuser -u "$operator" -- /usr/bin/python3.12 -I -B "$exec_lib/runtime/broker/kis_exec_service.py" health
/usr/sbin/runuser -u "$operator" -- /usr/bin/python3.12 -I -B "$exec_lib/runtime/broker/kis_exec_service.py" balance
printf 'Sync complete (credentials untouched; operator=%s uid=%s).\n' "$operator" "$uid"
