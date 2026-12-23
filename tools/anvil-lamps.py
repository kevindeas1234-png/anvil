#!/usr/bin/env python3
"""anvil-lamps - the machine shows its own state on the case lighting.

The point is not decoration. A machine that runs unattended should be readable
from across the room, and the most useful thing it can say is whether it is ready
for someone to talk to it:

  READY   green, slow breathing  - listening, nothing in flight, come and talk
  BUSY    steady cyan            - generating, or an agent task is running
  ALERT   red pulse              - a drive needs attention
  ASLEEP  dim amber              - the model is not running
  SIGNAL  quick white flash      - a short message the agent asked to show

Every colour comes from a fact the machine already records - the service state,
the model's own metrics, the health report, the nightly unit - never from a timer
or a mood.

Hardware: ITE 5702 (048d:5702) through OpenRGB, and two things learned the hard
way: a zone must be told how many LEDs it has (-sz), and one write is not enough
because the firmware effect reclaims the LEDs after a power cycle.
"""

import os
import subprocess
import sys
import time
import urllib.request

ORGB = "/opt/openrgb/squashfs-root/AppRun"
DEVICE = ["-d", "0", "-z", "0", "-sz", "60", "-m", "Direct"]
METRICS = "http://127.0.0.1:8080/metrics"
SIGNAL = "/run/anvil-lamps/signal"     # written by the agent: "colour expiry_epoch"

# Two shades per state: alternating them at 1 Hz is a slow breath, and it is the
# fastest this controller can be driven (about half a second per write).
COLOURS = {
    "ready":  ("00C000", "004000"),
    "busy":   ("00FFFF", "00FFFF"),
    "alert":  ("FF0000", "200000"),
    "asleep": ("200800", "100400"),
    "signal": ("FFFFFF", "000000"),
}


def run(cmd, timeout=10):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except Exception as exc:
        return -1, repr(exc)


def service_active(name):
    rc, out = run(["systemctl", "is-active", name])
    return out.strip() == "active"


def metrics():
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
    rc, out = run(["anvil-health", "report"], timeout=60)
    if rc != 0:
        return False
    for line in out.splitlines():
        if line.strip().startswith(("FAILING ", "DEGRADING ", "WATCH ")):
            return True
    return False


def signal_colour():
    """A colour the agent asked for, with an expiry, honoured for a few seconds.

    The agent may ask to be noticed; it may not take the lights over. Anything with
    a deadline is a message, not a state.
    """
    try:
        with open(SIGNAL) as f:
            colour, expiry = f.read().split()
        if float(expiry) > time.time() and len(colour) == 6:
            return colour.upper()
    except Exception:
        pass
    return None


def apply_colour(hex_rgb):
    rc, _ = run([ORGB] + DEVICE + ["-c", hex_rgb], timeout=15)
    return rc == 0


def main():
    if not os.path.exists(ORGB):
        print("OpenRGB not found at " + ORGB, file=sys.stderr)
        return 1

    last_sent, last_sent_at, last_logged = None, 0.0, None
    phase = 0
    last_tokens = None
    REASSERT_SECONDS = 10
    print("anvil-lamps: watching", flush=True)

    while True:
        phase ^= 1
        busy, tokens = metrics()
        flash = signal_colour()

        if flash:
            colour, state = flash, "signal"
        elif drive_alerting():
            colour = COLOURS["alert"][phase]
            state = "alert"
        elif not service_active("llama-server"):
            colour = COLOURS["asleep"][phase]
            state = "asleep"
        elif busy > 0 or service_active("anvil-nightly") or \
                (last_tokens is not None and tokens > last_tokens):
            colour = COLOURS["busy"][phase]
            state = "busy"
        else:
            # Listening, nothing in flight, no agent task: ready for a human.
            colour = COLOURS["ready"][phase]
            state = "ready"

        last_tokens = tokens

        now = time.time()
        changed = colour != last_sent
        stale = (now - last_sent_at) >= REASSERT_SECONDS
        if changed or stale:
            ok = apply_colour(colour)
            if state != last_logged:
                print("%s  %s  %s%s" % (time.strftime("%H:%M:%S"), state, colour,
                                        "" if ok else "  (write failed)"), flush=True)
                last_logged = state
            last_sent = colour if ok else None
            if ok:
                last_sent_at = now

        time.sleep(1)


if __name__ == "__main__":
    sys.exit(main())
