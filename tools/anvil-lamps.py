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

import json
import os
import subprocess
import sys
import time
import urllib.request

# Through the SDK server, not the one-shot wrapper. Each CLI call used to open the
# HID device, take half a second, and leave an OpenRGB process behind that kept the
# device claimed - so writes started failing outright. Through the server a colour
# change costs about 40 ms and nothing leaks.
ORGB = "/opt/openrgb/squashfs-root/usr/bin/OpenRGB"
DEVICE = ["--client", "127.0.0.1:6742", "-d", "0", "-z", "0", "-sz", "60", "-m", "Direct"]
METRICS = "http://127.0.0.1:8080/metrics"
# --- paths shared between tools ------------------------------------------------------
#
# A path that one tool writes and another reads is an INTERFACE, exactly like a unit name
# or an SSH key. The rename to BICKIRON moved one of these inside a single file and the
# security alarm went silent for ten minutes (SYMPTOMS row 90) - so the definition lives in
# ONE file now: /etc/anvil/paths.env, installed from tools/paths.env in the repository.
#
# Shell-compatible KEY=value, so a shell tool can ". /etc/anvil/paths.env" and a Python tool
# can read it. If the file is missing, the tool falls back to the default written here and
# says so once on stderr: a machine mid-upgrade must not lose its alarm to a missing file,
# and a silent fallback is how the last one survived.
PATHS_FILE = "/etc/anvil/paths.env"
_said_missing = {"done": False}


def shared_path(key, default):
    value = None
    try:
        with open(PATHS_FILE) as handle:
            for line in handle:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                name, _, val = line.partition("=")
                if name.strip() == key:
                    value = val.strip()
                    break
    except OSError:
        if not _said_missing["done"]:
            _said_missing["done"] = True
            print("%s: %s missing - using built-in defaults for shared paths"
                  % (__file__, PATHS_FILE), file=sys.stderr)
    return value or default


SIGNAL = shared_path("LAMPS_SIGNAL", "/run/anvil-lamps/signal")   # the agent writes it
STATE_FILE = shared_path("LAMPS_STATE", "/run/anvil-lamps/state")  # published for readers
# This path is an INTERFACE between two tools: anvil-watch writes it and anvil-failsafe
# reads it. The rename to BICKIRON carried it along and the lamps stopped seeing
# security alerts - silently, because the read is wrapped in except. A path shared by
# two programs is not the project's name to change (SYMPTOMS row 90).
SECURITY_FLAG = shared_path("SECURITY_FLAG", "/run/anvil-security/alert")

# The scheme a person already knows from indicator lights:
#
#   RED    alert               a drive needs attention
#   AMBER  waiting for human   the agent asked something and is blocked on an answer
#   GREEN  working             generating, or an agent task running
#   BLUE   standby, breathing  listening, nothing to do, ready to be spoken to
#
# Two shades per state: alternating at 1 Hz is a slow breath. Steady states use the
# same value twice, because the loop alternates and identical values mean no breath.
COLOURS = {
    # Alert flashes rather than breathes: bright red against OFF, so it reads as an
    # alarm across a room instead of a mood. The pair is chosen for contrast, not
    # for prettiness - 0x200000 at 12 inches looks like the same red.
    "alert":   ("FF0000", "000000"),
    "waiting": ("FFA000", "6B3D00"),
    "working": ("00C000", "00C000"),
    "standby": ("0060FF", "002060"),
    "asleep":  ("200800", "100400"),
    "signal":  ("FFFFFF", "000000"),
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


def waiting_for_human():
    """Is the agent blocked on a person?

    A pending request is exactly that: it has asked for a capability and cannot
    proceed without an answer. Amber therefore means something specific - not
    "the model is thinking" but "it is waiting for you" - which is the one state a
    human should act on and the one most easily missed.
    """
    try:
        with open("/etc/anvil/capabilities.json") as f:
            granted = set(json.load(f).get("granted", {}).keys())
    except Exception:
        granted = set()
    # A denial is an ANSWER. Without this the lights stayed amber after a refusal,
    # because a withheld capability is not a granted one either - the check could
    # not tell "waiting for you" from "you said no". The answers log is the
    # difference: every request a human has replied to is no longer pending.
    # WHICH answer matters, and WHEN. A capability name is not enough: if the
    # agent is refused and then asks again later with a new reason, that is a new
    # question and the lights should say so. Comparing timestamps gets that right;
    # comparing names silently swallowed every re-ask.
    last_answer = {}
    try:
        with open("/srv/bickiron-data/requests/answers.log") as f:
            for line in f:
                parts = line.rstrip("\n").split("\t")
                if len(parts) >= 3 and parts[1] in ("grant", "deny"):
                    last_answer[parts[2]] = parts[0]
    except Exception:
        pass

    try:
        with open("/srv/bickiron-data/requests/requests.jsonl") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    req = json.loads(line)
                except Exception:
                    continue
                cap = req.get("capability", "")
                asked = req.get("ts", "")
                if not cap or cap in granted:
                    continue
                answered_at = last_answer.get(cap)
                if answered_at and answered_at >= asked:
                    continue
                return True
    except Exception:
        pass
    return False


def security_alerting():
    """Is anvil-watch reporting something knocking?

    A flag with a deadline, so a burst of port scans turns the case red for half an
    hour and then goes back to telling the truth about now. Red for something that
    happened yesterday would be a lie in the other direction.
    """
    try:
        with open(SECURITY_FLAG) as f:
            first = f.read().split()[0]
        return float(first) > time.time()
    except Exception:
        return False


_drive_cache = {"at": 0.0, "value": False}
DRIVE_CACHE_SECONDS = 30


def drive_alerting():
    """Are any drives alerting? Cached for 30 s, and that matters.

    This used to run anvil-health report on every pass of the loop, which takes a
    second or two - so the loop period was set by the health check, not by the
    flash interval, and the alarm flashed at about 0.2 Hz. A one-second sleep
    between colour writes cannot produce a flash if the work between writes takes
    two seconds.
    """
    now = time.time()
    if now - _drive_cache["at"] < DRIVE_CACHE_SECONDS:
        return _drive_cache["value"]
    rc, out = run(["anvil-health", "report"], timeout=60)
    alerting = False
    if rc == 0:
        for line in out.splitlines():
            if line.strip().startswith(("FAILING ", "DEGRADING ", "WATCH ")):
                alerting = True
                break
    _drive_cache["at"] = now
    _drive_cache["value"] = alerting
    return alerting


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


# --- the screen is a lamp too -------------------------------------------------------
#
# The panel blanks after ten minutes without input, deliberately: a static image on a TV
# is a burn-in risk, the machine's state is already carried physically by the case lights,
# and there is nobody to read it when nobody is there. But an ALERT is the one moment the
# screen is worth lighting: red across the room that nobody can see is half an alert.
#
# Guarded and debounced, because this runs in a loop that can pass every second: no xset,
# no X, or a screen that is already on costs nothing, and a repeated force-on every sixty
# seconds cannot fight the blanking.
XSET = "/usr/bin/xset"
SCREEN = ":0"
_wake = {"at": 0.0}


def wake_screen():
    """Bring the panel back for an alert. Safe to call in a loop."""
    now = time.time()
    if now - _wake["at"] < 60:
        return False
    _wake["at"] = now
    if not os.path.exists(XSET):
        return False
    rc, _ = run([XSET, "-display", SCREEN, "dpms", "force", "on"], timeout=5)
    return rc == 0


def apply_colour(hex_rgb):
    rc, _ = run([ORGB] + DEVICE + ["-c", hex_rgb], timeout=15)
    return rc == 0


def main():
    # A branch nobody can make fail is decoration. This runs the wake path once, so the
    # alert-to-screen wiring can be checked on demand:
    #     anvil-lamps --wake-test
    if "--wake-test" in sys.argv[1:]:
        ok = wake_screen()
        print("wake_screen ->", "sent" if ok else "not sent (no xset, or debounced)")
        return 0 if ok else 1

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

        # Priority: a fault outranks everything, including the agent's own request
        # to be noticed. Then a deliberate signal, then a block on a human, then
        # work, then readiness.
        if drive_alerting():
            colour = COLOURS["alert"][phase]
            state = "alert"
        elif security_alerting():
            colour = COLOURS["alert"][phase]
            state = "security"
        elif flash:
            colour, state = flash, "signal"
        elif not service_active("llama-server"):
            colour = COLOURS["asleep"][phase]
            state = "asleep"
        elif waiting_for_human():
            colour = COLOURS["waiting"][phase]
            state = "waiting"
        elif busy > 0 or service_active("anvil-nightly") or \
                (last_tokens is not None and tokens > last_tokens):
            colour = COLOURS["working"][phase]
            state = "working"
        else:
            colour = COLOURS["standby"][phase]
            state = "standby"

        last_tokens = tokens

        # An alert lights the screen as well as the case. TESTED by writing the security
        # flag by hand, not by assuming: see WORKLOG for the run.
        if state in ("alert", "security"):
            wake_screen()

        # Publish the state so other things (the desktop console, a person with
        # cat) can read what the lights are saying without decoding colours.
        #
        # The directory must be created here: /run is tmpfs and empties at reboot,
        # and a silent failure here meant the console showed nothing and the lamps
        # looked broken after every restart. A quiet except is how that survived.
        try:
            os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
            with open(STATE_FILE, "w") as f:
                f.write("%s %s %d\n" % (state, colour, int(time.time())))
        except Exception as exc:
            print("could not publish state: %r" % (exc,), file=sys.stderr)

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

        # Please. A slow breath is right for standby and wrong for an alarm: the
        # alert states get a shorter interval so they read as flashing. The floor is
        # the controller itself, about half a second per write.
        # A flash, not a breath: two changes a second is possible now that a colour
        # change costs 40 ms instead of 500.
        time.sleep(0.25 if state in ("alert", "security") else 1.0)


if __name__ == "__main__":
    sys.exit(main())
