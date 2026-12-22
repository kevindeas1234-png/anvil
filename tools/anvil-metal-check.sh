#!/bin/sh
# anvil-metal-check.sh - read ANVIL's store off the metal disk and verify it.
#
# This is how a machine with no serial port and no working screen reports what
# its own kernel did: ANVIL writes the store to the disk, and Linux - booted
# afterwards, over SSH - reads those sectors and checks them with the
# independent reference implementation. The disk is the channel.
#
#   ./anvil-metal-check.sh [device]
#
# Refuses if the device is not the declared sacrificial disk, so a mistyped
# device name cannot make this script read the wrong drive's first 8 MB and
# call the result evidence.
set -eu

DEV=${1:-/dev/sdb}
WANT=W3T3PKP0
TOOLS=/home/kevin/OS/tools
OUT=/tmp/anvil-metal.img

GOT=$(lsblk -dno SERIAL "$DEV")
if [ "$GOT" != "$WANT" ]; then
    echo "REFUSING: $DEV is '$GOT', expected the sacrificial disk '$WANT'" >&2
    exit 2
fi

# The store's own size, taken from the reference implementation rather than
# guessed: a hardcoded number here would silently drift from the format.
SECS=$(python3 -c "import sys; sys.path.insert(0,'$TOOLS'); import rawstore_check as r; print(r.TOTAL_SECTORS)")

echo "device     : $DEV (serial $GOT)"
echo "store area : $SECS sectors ($((SECS * 512)) bytes)"
echo "reading..."
dd if="$DEV" of="$OUT" bs=512 count="$SECS" status=none
echo "read back  : $(stat -c %s "$OUT") bytes"

echo
echo "--- is there an ANVIL superblock in sector 0? ---"
if dd if="$OUT" bs=512 count=1 status=none | head -c 8 | grep -q "ANVILRS1"; then
    echo "YES: magic ANVILRS1 present - a store was written here"
else
    echo "NO: no ANVILRS1 magic. Either ANVIL never wrote here, or it never ran."
    echo "    (this is the expected result before any metal boot: a verifier that"
    echo "     cannot report a negative proves nothing)"
fi

echo
echo "--- the reference verifier's opinion ---"
python3 "$TOOLS/rawstore_check.py" --verify "$OUT" || true
