"""human-check.py - boot BICKIRON the way a person would, and type at it.

    py tools\\human-check.py                boot images/anvil.img, type "help", read the log
    py tools\\human-check.py --shot         also write logs/human.ppm, to look at the screen

WHY THIS EXISTS

M28 exists for one sentence from the owner: **"When installed it need to open ready for
human user to use!"** That is a claim about a *running machine*, and it cannot be graded
by verify.py, which looks for the tick test and a deliberate fault - exactly the two
things a machine meant for a person must not do.

So this boots the person-facing image (AOS_SELFTEST=0), types at it through QEMU's
monitor with real PS/2 scancodes, and reads back what the kernel recorded. It asserts:

    1. the machine reaches the prompt                      'BICKIRON shell ready'
    2. a keystroke arrives as input, not as a mystery       'evt id=input.line'
    3. the shell answers what was typed                     'commands: help, mem, heap...'
    4. it is STILL ALIVE afterwards: no timeout, no self-fault, still listening
    5. it echoed the characters to the screen and the log   'help', and the record's hex
       decodes to 'help', so the log proves what arrived rather than what was hoped for

What this does not prove: that a physical keyboard on a particular board works (that is
what the metal run is for), or that anything about USB keyboards is true.

Exit code: 0 pass, 1 fail, 2 could not run (no QEMU, no image).
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
QEMU = os.environ.get("QEMU") or r"C:\Program Files\qemu\qemu-system-x86_64.exe"
PORT = int(os.environ.get("AOS_MONITOR_PORT", "5599"))
LOG = os.path.join(ROOT, "logs", "human.log")
SHOT = os.path.join(ROOT, "logs", "human.ppm")

# The keys that spell "help" and press Enter, in QEMU's sendkey names.
KEYS = ("h", "e", "l", "p", "ret")


def monitor(commands, settle: float = 0.35):
    """Send monitor commands over the socket QEMU opened, one line each."""
    deadline = time.time() + 15
    sock = None
    while time.time() < deadline:
        try:
            sock = socket.create_connection(("127.0.0.1", PORT), timeout=2)
            break
        except OSError:
            time.sleep(0.2)
    if sock is None:
        return False
    try:
        sock.settimeout(2)
        for command in commands:
            sock.sendall((command + "\n").encode())
            time.sleep(settle)
    finally:
        sock.close()
    return True


def main() -> int:
    shot = "--shot" in sys.argv[1:]

    image = os.path.join(ROOT, "images", "anvil.img")
    disk = os.path.join(ROOT, "images", "testdisk.img")
    for path in (image, disk):
        if not os.path.exists(path):
            print("[human] missing %s - run: AOS_SELFTEST=0 sh test.sh human" % path)
            return 2
    if not os.path.exists(QEMU):
        print("[human] QEMU not found at %s (set QEMU=...)" % QEMU)
        return 2

    os.makedirs(os.path.join(ROOT, "logs"), exist_ok=True)
    for path in (LOG, SHOT):
        if os.path.exists(path):
            os.remove(path)

    argv = [
        QEMU,
        "-drive", "format=raw,if=floppy,file=images/anvil.img",
        "-drive", "file=images/testdisk.img,format=raw,if=virtio",
        "-snapshot", "-nic", "none", "-display", "none",
        "-serial", "file:logs/human.log",
        "-m", "256", "-no-reboot",
        "-monitor", "tcp:127.0.0.1:%d,server=on,wait=off" % PORT,
        "-device", "isa-debug-exit,iobase=0x501,iosize=0x04",
    ]
    # Relative paths in the QEMU arguments, as everywhere else in this project: a
    # POSIX path after "file:" is not translated for a native Windows binary.
    proc = subprocess.Popen(argv, cwd=ROOT,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        time.sleep(4.0)                       # boot, in an emulator, on a slow day
        typed = ["sendkey " + key for key in KEYS]
        if not monitor(typed):
            print("[human] could not reach the QEMU monitor on port %d" % PORT)
            return 1
        time.sleep(1.5)                       # let the answer arrive
        if shot:
            # AFTER the answer, not with the keystrokes: a screenshot taken as the
            # last key lands shows what was typed and none of what it did.
            monitor(["screendump logs/human.ppm"], settle=0.2)
            time.sleep(0.5)
        # Still alive? The machine must not have timed out, faulted or halted.
        alive = proc.poll() is None
        monitor(["quit"], settle=0.1)
        time.sleep(0.5)
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=10)

    try:
        with open(LOG, errors="replace") as handle:
            log = handle.read()
    except OSError:
        print("[human] no serial log was produced at all")
        return 1

    problems = []

    def need(what: str, present: bool):
        if not present:
            problems.append(what)

    need("the machine never printed the prompt 'BICKIRON shell ready'",
         "BICKIRON shell ready" in log)
    need("no keystroke was recorded as input (evt id=input.line) - "
         "the keyboard path did not deliver anything",
         "evt id=input.line" in log)
    need("the shell did not answer 'help' - typing reached it but it did not act",
         "commands: help, mem, heap, ticks, exit" in log)
    # The prompt and the typed characters land on the same line: "bickiron> help".
    need("the typed characters were not echoed after the prompt ('bickiron> help')",
         "bickiron> help" in log)
    need("the self-test fault ran, so this is not the person-facing build "
         "(build it with AOS_SELFTEST=0)",
         "fault test: raising" not in log)
    need("the machine was not alive at the end - it timed out or halted instead of "
         "staying ready for its user", alive)

    typed_lines = [line for line in log.splitlines() if line.startswith("evt id=input.line")]
    print("[human] log: %s (%d lines)" % (os.path.relpath(LOG, ROOT), log.count("\n")))
    print("[human] input recorded: %s" % ("; ".join(typed_lines) or "none"))
    need("the recorded line is not the one that was typed (hex should be 68656c70 = \"help\")",
         any("hex=68656c70" in line for line in typed_lines))
    print("[human] typed: %s" % " ".join(KEYS))
    if shot:
        print("[human] screen: %s" % os.path.relpath(SHOT, ROOT))
    print("[human] still running after typing: %s" % ("yes" if alive else "NO"))
    if problems:
        print("[human] unexpected: %d" % len(problems))
        for problem in problems:
            print("  - " + problem)
        print("RESULT: FAIL")
        return 1

    print("RESULT: PASS - it booted to a prompt, heard the keyboard, answered, and stayed up")
    return 0


if __name__ == "__main__":
    sys.exit(main())
