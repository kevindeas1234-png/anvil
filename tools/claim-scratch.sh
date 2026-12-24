#!/bin/sh
# claim-scratch.sh - mark a disk as the sacrificial test target, by serial.
#
#   ./claim-scratch.sh WD-WCC2ENZX8CH1
#
# The disk letter is never trusted: after the failing drive was replaced, sda and
# sdb swapped places, and a script that defaulted to /dev/sdb would have claimed
# ANVIL-DATA. The serial is the only identifier that survives that.
set -eu

WANT=${1:?usage: claim-scratch.sh <serial>}
SAFE=/srv/bickiron-data/scratch

DEV=""
for candidate in /dev/sd? /dev/nvme?n?; do
    [ -b "$candidate" ] || continue
    if [ "$(lsblk -dno SERIAL "$candidate" 2>/dev/null)" = "$WANT" ]; then
        DEV=$candidate
        break
    fi
done
if [ -z "$DEV" ]; then
    echo "REFUSING: no disk has serial $WANT" >&2
    lsblk -dno NAME,SIZE,SERIAL | sed 's/^/  /' >&2
    exit 2
fi
if mount | grep -q "^$DEV"; then
    echo "REFUSING: something on $DEV is mounted" >&2
    exit 3
fi

MODEL=$(lsblk -dno MODEL "$DEV")
echo "target : $DEV  $MODEL  serial $WANT"

mkdir -p "$SAFE"
STAMP=$(date +%Y%m%d-%H%M%S)
BASE="$SAFE/smart-baseline-$WANT-$STAMP.txt"
{
    echo "baseline taken: $(date -Is)"
    echo "device: $DEV  serial: $WANT  model: $MODEL"
    smartctl -a "$DEV" || true
} > "$BASE"
echo "SMART baseline: $BASE"
grep -E "Reallocated_Sector_Ct|Current_Pending|Offline_Uncorrect|Power_On_Hours" "$BASE" | sed 's/^/  /'

echo "removing every filesystem signature..."
wipefs -a "$DEV"

echo "writing the warning at LBA 0..."
BANNER=$(mktemp)
trap 'rm -f "$BANNER"' EXIT
head -c 512 /dev/zero > "$BANNER"
printf 'BICKIRON-SCRATCH  SACRIFICIAL TEST TARGET - DO NOT STORE DATA\r\n' \
       'serial %s  model %s  node-0001\r\n' \
       'Claimed %s. Tests may write from LBA 8 upward; leave LBA 0 alone.\r\n' \
       "$WANT" "$MODEL" "$(date -Is)" \
    | dd of="$BANNER" conv=notrunc status=none
dd if="$BANNER" of="$DEV" bs=512 count=1 conv=notrunc status=none
sync

echo "--- LBA 0 reads back as ---"
dd if="$DEV" bs=512 count=1 status=none | tr -d '\0' | head -3
echo "--- nothing thinks it is a filesystem ---"
blkid "$DEV" || echo "(blkid: nothing recognised - correct)"

echo "--- old target retired ---"
echo "The previous sacrificial disk W3T3PKP0 was removed on 2026-12-23 after" \
     "32280 reallocated sectors. Its health history stays in $SAFE for the record:"
ls -1 "$SAFE"/smart-baseline-*.txt 2>/dev/null | tail -3
