"""installed-check.py - do the tools that RUN on the node match the tree?

    py tools\\installed-check.py            compare, change nothing
    py tools\\installed-check.py --diff X   show the first difference in tool X

WHY THIS EXISTS

`source-check.py` compares the repository with `/home/striker/work/OS` - the copy the agent
READS. That is the right check for "is the brief quoting a stale README", and it is not the
same question as "is the thing that runs the thing in the tree".

On 2026-12-24 that gap caused three incidents in one day:

  * `anvil-ask`: the repo held a 132-line stub, the node ran a 149-line tool with `--stat`.
    The stub was deployed over it and the console's status panel went blank.
  * `anvil-brief`, `anvil-failsafe`: they existed ONLY on the node - a safety-critical guard
    with no copy in the repository at all.
  * `striker-agent`: the repo copy was 13 lines behind the running agent.

Every one was found by a person noticing something, never by a check. This is that check.

WHAT IT COMPARES

    /usr/local/bin/anvil-*        the node's tools            <->  tools/ (by basename)
    /home/striker/agent.py        the resident agent          <->  tools/striker-agent.py
    /etc/anvil/capabilities.json  the capability grant table  <->  tools/capabilities.json

Comparison is normalised (line endings, trailing whitespace) because the node's files are LF
and the tree's are CRLF; a difference in endings alone is not a difference in behaviour, and
reporting it as one is how a check gets ignored.

Exit codes: 0 identical, 1 differ, 2 could not check (no SSH, no key).

It does NOT deploy. Deciding which side is right is a judgement - the repo may be the stale
one, which is exactly what happened three times - and a tool that silently picks a winner is
the fault this file is meant to prevent.
"""

from __future__ import annotations

import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SSH = r"C:\Windows\System32\OpenSSH\ssh.exe"
KEY = os.path.expanduser(r"~\.ssh\anvil_node")
HOST = "root@node.modem"

# node path -> repository path
PAIRS = [
    ("/home/striker/agent.py", "tools/striker-agent.py"),
    ("/etc/anvil/capabilities.json", "tools/capabilities.json"),
]


def ssh(command: str, timeout=60):
    try:
        p = subprocess.run([SSH, "-i", KEY, "-o", "BatchMode=yes",
                            "-o", "StrictHostKeyChecking=accept-new", HOST, command],
                           capture_output=True, timeout=timeout)
        return p.returncode, p.stdout
    except Exception:
        return None, b""


def normalise(data: bytes) -> bytes:
    """LF/CRLF, trailing spaces, trailing blank lines - none of those change behaviour."""
    text = data.decode("utf-8", "replace").replace("\r\n", "\n")
    return "\n".join(line.rstrip() for line in text.split("\n")).strip().encode()


def remote_tools():
    """The node's /usr/local/bin/anvil-* names, one per line."""
    rc, out = ssh("ls -1 /usr/local/bin/anvil-* 2>/dev/null")
    if rc != 0:
        return None
    return [line.strip() for line in out.decode().splitlines() if line.strip()]


def first_difference(a: bytes, b: bytes):
    left, right = a.split(b"\n"), b.split(b"\n")
    for i in range(max(len(left), len(right))):
        la = left[i] if i < len(left) else b"<missing>"
        lb = right[i] if i < len(right) else b"<missing>"
        if la != lb:
            return (i + 1, la.decode("utf-8", "replace")[:120],
                    lb.decode("utf-8", "replace")[:120])
    return None


def main(argv) -> int:
    show = None
    if "--diff" in argv:
        index = argv.index("--diff")
        if index + 1 < len(argv):
            show = argv[index + 1]

    tools = remote_tools()
    if tools is None:
        print("[installed] cannot reach the node - nothing was checked, and nothing is not 'fine'")
        return 2

    pairs = list(PAIRS)
    for path in tools:
        # The node installs "anvil-health"; the tree may keep "anvil-health.py". Matching on
        # the bare basename reported twelve tools as "missing from the tree" when the only
        # difference was a suffix - a check that cries wolf is a check that gets ignored
        # (the lesson of row 92, in a new place).
        base = os.path.basename(path)
        for candidate in (base, base + ".py", base + ".sh"):
            rel = os.path.join("tools", candidate)
            if os.path.exists(os.path.join(ROOT, rel)):
                pairs.append((path, rel))
                break
        else:
            pairs.append((path, os.path.join("tools", base)))

    print("[installed] comparing %d installed file(s) with the tree" % len(pairs))
    differing, missing_in_repo, missing_on_node, same = [], [], [], 0

    for remote, rel in pairs:
        local = os.path.join(ROOT, rel.replace("/", os.sep))
        rc, out = ssh("cat %s 2>/dev/null" % remote)
        if rc is None:
            print("[installed] SSH failed part way through - stopping rather than half-reporting")
            return 2
        if rc != 0 and not out:
            missing_on_node.append(remote)
            continue
        if not os.path.exists(local):
            missing_in_repo.append((remote, rel))
            continue
        with open(local, "rb") as handle:
            mine = normalise(handle.read())
        theirs = normalise(out)
        if mine == theirs:
            same += 1
            continue
        differing.append((remote, rel, mine, theirs))

    for remote, rel in missing_in_repo:
        print("  ONLY ON THE NODE  %-30s -> %s is missing from the tree" % (remote, rel))
    for remote in missing_on_node:
        print("  NOT INSTALLED     %-30s" % remote)
    for remote, rel, mine, theirs in differing:
        print("  DIFFERS           %-30s -> %s" % (remote, rel))
        if show and (show in remote or show in rel):
            d = first_difference(mine, theirs)
            if d:
                print("      first difference at line %d" % d[0])
                print("      tree: %s" % d[1])
                print("      node: %s" % d[2])

    print("\n  identical: %d   differ: %d   only on the node: %d   not installed: %d"
          % (same, len(differing), len(missing_in_repo), len(missing_on_node)))

    if differing or missing_in_repo:
        print("\nRESULT: they differ. NOTHING was changed: which side is right is a judgement, and "
              "the repository has been the stale one three times in one day.")
        return 1
    print("\nRESULT: the tools that run on the node match the tree")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
