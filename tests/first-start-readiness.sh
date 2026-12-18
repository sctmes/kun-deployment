#!/usr/bin/env bash
# Isolate the state gate from the minutes-long VM boot and sync.
set -euo pipefail
# shellcheck source=assembly/first-start-state.sh
source "$(dirname "$0")/../assembly/first-start-state.sh"
state='exists resource name:r0 role:Primary suspended:no
exists device name:r0 volume:0 disk:UpToDate quorum:yes
exists connection name:r0 conn-name:server-02 connection:Connected role:Secondary
exists peer-device name:r0 conn-name:server-02 volume:0 replication:Established peer-disk:UpToDate
exists connection name:r0 conn-name:manager connection:Connected role:Secondary
exists peer-device name:r0 conn-name:manager volume:0 replication:Established peer-disk:Diskless'
ready_for_initial_vip server-02 manager <<< "$state"
# Local primary, one healthy replica (local), the witness and quorum are
# sufficient for some normal service modes, but not first site publication.
if ready_for_initial_vip server-02 manager <<< "${state/peer-disk:UpToDate/peer-disk:Inconsistent}"; then
  echo 'First VIP must wait for the other data copy even with quorum.' >&2
  exit 1
fi
if ready_for_initial_vip server-02 manager <<< "${state/replication:Established peer-disk:UpToDate/replication:SyncSource peer-disk:UpToDate}"; then
  echo 'First VIP must wait for replication to finish.' >&2
  exit 1
fi
if ready_for_initial_vip server-02 manager <<< "${state/quorum:yes/quorum:no}"; then
  echo 'First VIP requires quorum.' >&2
  exit 1
fi
echo 'First VIP requires both current replicas and quorum.'
