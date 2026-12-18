# Values come from the locked inventory and Nix-generated service environment.
stamp=/var/lib/kun-new-site
pending="$stamp-pending"
test -f "$pending"
test ! -e /var/lib/kun-maintenance
exec 9>/run/lock/kun-new-site
flock -n 9 || exit 0

if [[ ! -f /var/lib/kun-replica-enrolled ]]; then
    if [[ $KUN_DATA == yes ]]; then
        kun-first-start prepare "$KUN_NODE"
    else
        kun-first-start prepare
    fi
fi
systemctl start kun-replica.service

if [[ $KUN_DATA == yes ]]; then
    # shellcheck disable=SC1090,SC1091
    source "$KUN_FIRST_START_STATE"
    if [[ $KUN_SOURCE == yes ]]; then
        if [[ ! -f $stamp-seed-done ]]; then
            # Never retry forced promotion/mkfs after an interrupted seed.
            if [[ -f $stamp-seed-started ]]; then
                echo "Commissioning seed was interrupted; maintainer recovery required." >&2
                exit 1
            fi
            if ! drbdsetup events2 --now r0 | ready_to_seed "$KUN_PEER" "$KUN_WITNESS"; then
                echo "Waiting for a fresh data replica and the witness."
                exit 0
            fi
            touch "$stamp-seed-started"
            sync -f "$stamp-seed-started"
            kun-first-start seed "$KUN_NODE"
            touch "$stamp-seed-done"
            sync -f "$stamp-seed-done"
        fi
        # If interrupted while assigning the address, never infer its current
        # ownership from the local boot state or automatically retry.
        if [[ -f $stamp-vip-attempted ]]; then
            echo "Initial VIP publication was attempted; maintainer must verify ownership." >&2
            exit 1
        fi
        if ! drbdsetup events2 --now r0 | replicas_synchronized "$KUN_PEER" "$KUN_WITNESS"; then
            echo "Waiting for both synchronized data copies and the witness."
            exit 0
        fi
        kun-first-start activate
        if ! systemctl is-active --quiet kun-ready.service ||
           ! drbdsetup events2 --now r0 | ready_for_initial_vip "$KUN_PEER" "$KUN_WITNESS"; then
            echo "Waiting for KUN on the initial data node."
            exit 0
        fi
        if [[ -f $stamp-vip-conflict ]]; then
            echo "Initial VIP conflict requires maintainer review." >&2
            exit 1
        fi
        if ! arping -D -c 2 -w 3 -I "$KUN_BUSINESS_NIC" "$KUN_VIP"; then
            touch "$stamp-vip-conflict"
            sync -f "$stamp-vip-conflict"
            echo "VIP duplicate-address check failed; no VIP was published." >&2
            exit 1
        fi
        touch "$stamp-vip-attempted"
        sync -f "$stamp-vip-attempted"
        systemctl start kun-vip.service
    else
        # Keep only the designated initial primary eligible for promotion
        # until the service has appeared on the VIP.
        if ! drbdsetup events2 --now r0 | ready_standby "$KUN_PEER" "$KUN_WITNESS" ||
           [[ $(curl --noproxy '*' -fsS -m 2 "http://$KUN_VIP:10584/health/ready" 2>/dev/null) != ready ]]; then
            echo "Waiting for KUN on the initial VIP before enrolling standby."
            exit 0
        fi
        kun-first-start activate
    fi
fi
mv "$pending" "$stamp-complete"
sync -f "$stamp-complete"
