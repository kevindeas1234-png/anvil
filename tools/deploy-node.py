"""deploy-node.py - put tools on the node, but never blindly.

    py tools\\deploy-node.py                 dry run: say what would change
    py tools\\deploy-node.py --apply         copy what is safe to copy
    py tools\\deploy-node.py --apply --force  overwrite files that DIFFER (think first)

WHY THIS EXISTS

Three times on 2026-12-24 a repository copy was deployed over a newer one on the machine:

  * `anvil-ask` - a 132-line stub over the real 149-line tool: the console's status panel went blank
  * `anvil-brief` and `anvil-failsafe` - not in the repository at all, so "deploy" could only guess
  * `striker-agent` - 13 lines behind the running agent

Each time the assumption was "the tree is the truth". It was not: these tools were edited live on the
machine for weeks while the repository held older copies. So this deployer asks before it acts:

    identical                 skip, says nothing
    missing on the node       install it (nothing is destroyed)
    missing in the tree       REFUSE - we cannot deploy what we do not have
    differs                   REFUSE, show the first differing line, and say which side is which

`--force` exists because the repository is *sometimes* the right side. It is deliberately a separate,
explicit word: the point is that nobody overwrites a running tool by accident again.

What it does NOT do: touch systemd units, restart services, or write to /etc. Copying a file and
reloading a daemon are different decisions with different blast radii; a deployer that did both would
be the thing that took the machine down next.
"""

from __future__ import annotations

import io
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SSH = r"C:\Windows\System32\OpenSSH\ssh.exe"
KEY = os.path.expanduser(r"~\.ssh\anvil_node")
HOST = "root@node.modem"

# repository path -> node path. Only tools; units and configuration are a human's call.
TARGETS = [
    ("tools/striker-agent.py", "/home/striker/agent.py"),
    ("tools/capabilities.json", "/etc/anvil/capabilities.json"),
]


def remote_tools():
    rc, out = run_ssh("ls -1 /usr/local/bin/anvil-* /home/striker/agent.py 2>/dev/null")
    if rc != 0:
        return []
    return [line.strip() for line in out.decode().splitlines() if line.strip()]


def run_ssh(command, stdin_bytes=None, timeout=90):
    try:
        p = subprocess.run([SSH, "-i", KEY, "-o", "BatchMode=yes",
                            "-o", "StrictHostKeyChecking=accept-new", HOST, command],
                           input=stdin_bytes, capture_output=True, timeout=timeout)
        return p.returncode, p.stdout if stdin_bytes is None else p.stdout
    except Exception:
        return None, b""


def normalise(data: bytes) -> bytes:
    text = data.decode("utf-8", "replace").replace("\r\n", "\n")
    return "\n".join(line.rstrip() for line in text.split("\n")).strip().encode()


def first_difference(a: bytes, b: bytes):
    left, right = a.split(b"\n"), b.split(b"\n")
    for i in range(max(len(left), len(right))):
        la = left[i] if i < len(left) else b"<end of file>"
        lb = right[i] if i < len(right) else b"<end of file>"
        if la != lb:
            return i + 1, la.decode("utf-8", "replace")[:110], lb.decode("utf-8", "replace")[:110]
    return None


def main(argv) -> int:
    apply_changes = "--apply" in argv
    force = "--force" in argv

    pairs = list(TARGETS)
    for remote in remote_tools():
        if not remote.startswith("/usr/local/bin/"):
            continue
        base = os.path.basename(remote)
        for candidate in (base, base + ".py", base + ".sh"):
            rel = os.path.join("tools", candidate)
            if os.path.exists(os.path.join(ROOT, rel)):
                pairs.append((rel, remote))
                break

    print("[deploy] %d target(s), %s" % (len(pairs), "APPLYING" if apply_changes else "dry run"))

    install, refused_differs, refused_missing, same = [], [], [], 0

    for rel, remote in pairs:
        local = os.path.join(ROOT, rel.replace("/", os.sep))
        if not os.path.exists(local):
            refused_missing.append((rel, remote))
            continue
        with io.open(local, "rb") as handle:
            mine = normalise(handle.read())
        rc, out = run_ssh("cat %s 2>/dev/null" % remote)
        if rc is None:
            print("[deploy] SSH failed - stopping rather than half-deploying")
            return 2
        if not out:
            install.append((rel, remote, mine))
            continue
        theirs = normalise(out)
        if mine == theirs:
            same += 1
            continue
        refused_differs.append((rel, remote, mine, theirs))

    for rel, remote in refused_missing:
        print("  MISSING IN TREE   %-30s cannot deploy what we do not have" % rel)

    for rel, remote, mine, theirs in refused_differs:
        print("  DIFFERS           %-30s -> %s" % (rel, remote))
        d = first_difference(mine, theirs)
        if d:
            print("      first difference at line %d" % d[0])
            print("      tree: %s" % d[1])
            print("      node: %s" % d[2])
        if force:
            rc, _ = run_ssh("cat > %s" % remote, mine + b"\n")
            print("      --force: overwrote the node with the tree's copy (rc=%s)" % rc)
        else:
            print("      NOT copied. Decide which side is right; --force overwrites the node.")

    for rel, remote, mine in install:
        print("  NOT ON THE NODE   %-30s -> %s" % (rel, remote))
        if apply_changes:
            rc, _ = run_ssh("cat > %s && chmod 755 %s" % (remote, remote), mine + b"\n")
            print("      installed (rc=%s)" % rc)
        else:
            print("      would install")

    print("\n  identical: %d   to install: %d   differ: %d   missing here: %d"
          % (same, len(install), len(refused_differs), len(refused_missing)))

    if refused_missing:
        return 1
    if refused_differs and not force:
        print("\nRESULT: nothing overwritten - %d file(s) differ, and the repository has been the "
              "stale side before" % len(refused_differs))
        return 1
    print("\nRESULT: %s" % ("nothing to do" if not install and not refused_differs
                            else "done - re-run without --apply to confirm"))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
