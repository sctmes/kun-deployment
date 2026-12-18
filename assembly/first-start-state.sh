# Require exactly the expected participants in the current DRBD snapshot.
state_matches() {
    local peer=$1 witness=$2 local_role=$3 local_disk=$4 data_role=$5 peer_disk=$6 quorum=$7
    awk -v peer="$peer" -v witness="$witness" -v role="$local_role" -v disk="$local_disk" \
        -v data_role="$data_role" -v peer_disk="$peer_disk" -v quorum="$quorum" '
    $1 == "exists" {
        for (k in f) delete f[k]
        for (i = 3; i <= NF; i++) {
            split($i, pair, ":")
            f[pair[1]] = pair[2]
        }
        if (f["name"] != "r0") next
        if ($2 == "resource") {
            resources++
            if (role == "any" ? f["role"] != "Primary" && f["role"] != "Secondary" : f["role"] != role) bad++
        } else if ($2 == "device") {
            devices++
            if (f["volume"] != "0" || f["disk"] != disk || (quorum == "yes" && f["quorum"] != "yes")) bad++
        } else if ($2 == "connection") {
            if (f["conn-name"] == peer) {
                peers++
                if (f["role"] != data_role) bad++
            } else if (f["conn-name"] == witness) {
                witnesses++
                if (f["role"] != "Secondary") bad++
            } else bad++
            if (f["connection"] != "Connected") bad++
        } else if ($2 == "peer-device") {
            if (f["conn-name"] == peer) {
                peer_devices++
                if (f["peer-disk"] != peer_disk) bad++
            } else if (f["conn-name"] == witness) {
                witness_devices++
                if (f["peer-disk"] != "Diskless") bad++
            } else bad++
            if (f["volume"] != "0" || f["replication"] != "Established") bad++
        }
    }
    END {
        exit !(resources == 1 && devices == 1 && peers == 1 && witnesses == 1 &&
              peer_devices == 1 && witness_devices == 1 && !bad)
    }'
}
ready_to_seed() { state_matches "$1" "$2" Secondary Inconsistent Secondary Inconsistent any; }
replicas_synchronized() { state_matches "$1" "$2" any UpToDate Secondary UpToDate yes; }
ready_for_initial_vip() { state_matches "$1" "$2" Primary UpToDate Secondary UpToDate yes; }
ready_standby() { state_matches "$1" "$2" Secondary UpToDate Primary UpToDate yes; }
