#!/usr/bin/env python3
"""anvil-lamps - the machine shows its own state on the case lighting.

The point is not decoration. It is that a machine which runs unattended should
be readable from across the room: awake or asleep, busy or idle, and above all
whether something needs attention. Every colour here is derived from a fact the
machine already records - the service state, the model's own metrics, and the
drive-health report - never from a timer or a mood.

Hardware: ITE 5702 (048d:5702) on node-0001's A520I AC, driven through OpenRGB.
Two things about that chip had to be learned the hard way:

  * the zone must be told how many LEDs it has (-sz). A zone of size 0 accepts
    colours and writes nothing, and still reports success.
  * Direct mode is required; a firmware effect holds the LEDs otherwise.

Driving it costs about half a second per change, so this is a state machine with
a one-second heartbeat, not an animation. The colour is only re-sent when it
actually changes, so an idle machine writes to the controller not at all.
"""

import os
import subprocess
import sys
import time
import urllib.request

ORGB = "/opt/openrgb/squashfs-root/AppRun"
DEVICE = ["-d", "0", "-z", "0", "-sz", "60", "-m", "Direct"]
METRICS = "http://127.0.0.1:8080/metrics"

ASLEEP_A = "200800"      # dim amber: node up, no model listening
ASLEEP_B = "120400"
AWAKE_A = "00C8C8"       # steady cyan: listening, nothing to do
AWAKE_B = "00C8C8"
BUSY_A = "00FFFF"        # breathing bright: generating
BUSY_B = "006060"
ALERT_A = "FF0000"       # red pulse: something needs a human
ALERT_B = "200000"


def run(cmd, timeout=10):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except Exception as exc:
        return -1, repr(exc)


def model_active():
    rc, out = run(["systemctl", "is-active", "llama-server"])
    return out.strip() == "active"


def metrics():
    """Requests in flight and tokens generated - the model's own account."""
    try:
        with urllib.request.urlopen(METRICS, timeout=2) as r:
            text = r.read().decode("utf-8", "replace")
    except Exception:
        return 0, 0
    busy = tokens = 0
    for line in text.splitlines():
        if line.startswith("llamacpp:requests_processing "):
            try:
                busy = int(float(line.split()[1]))
            except ValueError:
                pass
        elif line.startswith("llamacpp:tokens_predicted_total "):
            try:
                tokens = int(float(line.split()[1]))
            except ValueError:
                pass
    return busy, tokens


def drive_alerting():
    """A drive alert is a human matter, so it outranks everything else."""
    rc, out = run(["anvil-health", "report"], timeout=60)
    if rc != 0:
        return False
    for line in out.splitlines():
        if line.strip().startswith(("FAILING ", "DEGRADING ", "WATCH ")):
            return True
    return False


def apply_colour(hex_rgb):
    rc, out = run([ORGB] + DEVICE + ["-c", hex_rgb], timeout=15)
    return rc == 0


def main():
    if not os.path.exists(ORGB):
        print("OpenRGB not found at " + ORGB, file=sys.stderr)
        return 1

    last_sent = None
    last_sent_at = 0.0
    phase = 0
    last_tokens = None
    REASSERT_SECONDS = 10
    print("anvil-lamps: watching", flush=True)

    while True:
        phase ^= 1
        busy, tokens = metrics()

        if drive_alerting():
            colour = ALERT_A if phase else ALERT_B
            state = "alert"
        elif not model_active():
            colour = ASLEEP_A if phase else ASLEEP_B
            state = "asleep"
        elif busy > 0 or (last_tokens is not None and tokens > last_tokens):
            colour = BUSY_A if phase else BUSY_B
            state = "busy"
        else:
            colour = AWAKE_A if phase else AWAKE_B
            state = "awake"

        last_tokens = tokens

        # Write when the colour changes, and re-assert it periodically.
         #
         # One write is not enough on this hardware. The firmware effect reclaims
         # the LEDs after a power cycle, and a write issued immediately after the
         # service starts was silently lost - the case stayed red while the log
         # said cyan. Re-asserting costs one HID write every ten seconds and makes
         # the lighting self-healing, which is the only version of this worth
         # running unattended.
        now = time.time()
        changed = colour != last_sent
        stale = (now - last_sent_at) >= REASSERT_SECONDS

        if changed or stale:
            ok = apply_colour(colour)
            if changed or not ok:
                print("%s  %s  %s%s" % (time.strftime("%H:%M:%S"), state, colour,
                                        "" if ok else "  (write failed)"), flush=True)
            last_sent = colour if ok else None
            if ok:
                last_sent_at = now

        time.sleep(1)


if __name__ == "__main__":
    sys.exit(main())
