"""source-check.py - does the node hold the same BICKIRON source this PC does?

    py tools\\source-check.py            report differences, change nothing
    py tools\\source-check.py --sync     copy this PC's copy over the node's

WHY THIS EXISTS, AND WHAT IT COST

node-0001 holds a copy of the BICKIRON tree at /home/striker/work/OS, which the agent reads
and which `bickiron-brief` quotes facts from. Two copies of the truth is a standing bug, and
it collected its debt on 2026-12-23: the README on the node still said BICKIRON boots from a
floppy image, hours after it started booting from a partitioned disk too. The brief quoted
the stale line, the model answered "No" to a question whose answer was now "Yes", and it
was marked wrong for reading the record accurately.

So the duplication is not removed - the agent needs a copy it can read without reaching
back over SSH - but it is now CHECKED. Differences are reported per file, and the brief
carries a line saying how many there are, so a stale copy shows up in the prompt instead of
producing a confidently wrong answer.

What is compared: text files only, with the same extensions the dictionary reads, skipping
build output, images, logs and history. What is not compared: anything binary, because a
hash of an image file that changes every build would report noise every run.
"""

import argparse
import hashlib
import os
import subprocess
import sys

LOCAL = r"D:\OS"
REMOTE = "/home/striker/work/OS"
KEY = os.path.expanduser(r"~\.ssh\anvil_node")
SSH = r"C:\Windows\System32\OpenSSH\ssh.exe"
SKIP_DIRS = {".git", "__pycache__", "build", "images", "logs", "history", "reports",
             "node_modules", "Lm studio tokens"}
EXT = {".md", ".txt", ".py", ".c", ".h", ".asm", ".sh", ".bat", ".ps1", ".json", ".ld",
       ".cfg", ".conf", ".service", ".timer"}


def ssh(command, stdin_bytes=None):
    return subprocess.run([SSH, "-i", KEY, "-o", "BatchMode=yes", "-o",
                           "StrictHostKeyChecking=accept-new", "root@node.modem", command],
                          input=stdin_bytes, capture_output=True, timeout=300)


def looks_like_a_script(path):
    """A text file with no extension that starts with a shebang.

    The node's tools are mostly extension-less (anvil-watch, anvil-failsafe, anvil-nightly),
    and this check skipped every one of them because it filtered on extension alone. That is
    how anvil-failsafe - the 15-minute unattended-shutdown guard - came to exist only on the
    machine and nowhere in the repository, and stayed that way (SYMPTOMS row 91).
    """
    if os.path.splitext(path)[1]:
        return False
    try:
        with open(path, "rb") as handle:
            return handle.read(2) == b"#!"
    except OSError:
        return False


def wanted(rel):
    """Is this a file worth comparing?

    Deliberately narrow. The first version walked everything with a text extension and
    found 10,964 files, because D:\\OS holds a whole compiler toolchain under tools/ -
    and syncing that to the node would have pushed a C compiler into the agent's workspace.
    What the agent needs is the source and the documents, not the tools used to build them.
    """
    ext = os.path.splitext(rel)[1].lower()
    if ext not in EXT and not looks_like_a_script(os.path.join(ROOT, rel)):
        return False
    depth = rel.count("/")
    if depth == 0:
        return True                       # top-level docs and scripts
    if rel.startswith("kernel/"):
        return True
    if rel.startswith("docs/"):
        return True
    if rel.startswith("tools/") and depth == 1 and ext == ".py":
        return True                       # our tools, not the toolchain's sources
    return False


def local_hashes():
    """path -> sha256, for the files worth comparing."""
    out = {}
    for folder, dirs, files in os.walk(LOCAL):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith(".")]
        for name in files:
            if os.path.splitext(name)[1].lower() not in EXT:
                continue
            path = os.path.join(folder, name)
            rel = os.path.relpath(path, LOCAL).replace("\\", "/")
            try:
                with open(path, "rb") as handle:
                    data = handle.read()
            except OSError:
                continue
            # Hash the CONTENT, not the line endings. This working tree is Windows and the
            # node's copy is Unix, and the sync normalises endings deliberately - so a
            # comparison of raw bytes reports every text file as different for ever after.
            # Found by normalising the node and watching 47 files light up as "differs".
            out[rel] = hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()
    return out


def remote_hashes():
    """The same, computed on the node in one round trip."""
    pattern = " -o ".join("-name '*%s'" % ext for ext in sorted(EXT))
    command = ("cd %s && find . -type f \\( %s \\) -not -path './.git/*' "
               "-not -path './build/*' -not -path './images/*' -not -path './logs/*' "
               "-not -path './history/*' -print0 | xargs -0 sha256sum 2>/dev/null"
               % (REMOTE, pattern))
    result = ssh(command)
    out = {}
    for line in result.stdout.decode("utf-8", "replace").splitlines():
        parts = line.split(None, 1)
        if len(parts) == 2:
            digest, rel = parts
            out[rel.strip().lstrip("./")] = digest
    return out


def main(argv):
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--sync", action="store_true")
    args, _unknown = parser.parse_known_args(argv)

    if not os.path.isdir(LOCAL):
        print("no local tree at %s" % LOCAL)
        return 2

    here = {k: v for k, v in local_hashes().items() if wanted(k)}
    # SOURCE-SYNC.txt exists only on the node: it is the receipt this tool writes. Counting
    # it as a difference made a synced tree report as unsynced, which is the sort of false
    # alarm that teaches a person to ignore the check.
    there = {k: v for k, v in remote_hashes().items()
             if wanted(k) and k != "SOURCE-SYNC.txt"}
    if not there:
        print("the node returned no hashes at all - is %s there, and is ssh working?" % REMOTE)
        return 2

    missing = sorted(set(here) - set(there))
    extra = sorted(set(there) - set(here))
    differ = sorted(f for f in set(here) & set(there) if here[f] != there[f])

    print("comparing source and docs only: this PC %d file(s), node %d file(s)"
          % (len(here), len(there)))
    print("missing on the node: %d   only on the node: %d   differing: %d"
          % (len(missing), len(extra), len(differ)))
    for label, names in (("missing", missing), ("only on node", extra), ("differs", differ)):
        for name in names[:12]:
            print("  %-12s %s" % (label, name))
        if len(names) > 12:
            print("  %-12s ... and %d more" % (label, len(names) - 12))

    if not (missing or extra or differ):
        print("RESULT: identical - the copy the agent reads matches this tree")
        return 0

    if not args.sync:
        print("RESULT: they differ. Nothing was changed. --sync copies this tree over.")
        return 1

    # Copy the files that differ or are missing, as one tar stream, and give them back to
    # the agent's uid: a sync that leaves root-owned files in the agent's workspace would
    # be a new fault created by the fix.
    send = missing + differ
    if not send:
        print("nothing to copy (the node has files this tree does not; left alone)")
        return 0
    listing = "\n".join(send)
    with open(os.path.join(LOCAL, ".sync-list"), "w", encoding="utf-8") as handle:
        handle.write(listing + "\n")
    try:
        tar = subprocess.run(["tar", "-cf", "-", "-T", ".sync-list"], cwd=LOCAL,
                             capture_output=True, timeout=300)
        if tar.returncode != 0:
            print("tar failed: %s" % tar.stderr.decode("utf-8", "replace")[:300])
            return 2
        # Line endings matter on the far side and not on this one. A Windows working tree
        # has CRLF, and a shell script synced with CRLF fails on Linux with
        # "set: Illegal option -" - which is how the agent's BICKIRON test broke on
        # 2026-12-23, hours before the night shift that would have depended on it. So the
        # copy on the node is normalised to LF as part of the sync, deliberately and
        # visibly, rather than left as whatever the local disk happened to hold.
        # A shell loop rather than a find with grouped -name patterns: no escaping to
        # get wrong in a Python string, and the file list is explicit.
        normalise = ("for f in $(find %s -type f); do case \"$f\" in "
                     '*.sh|*.py|*.c|*.h|*.asm|*.md|*.json|*.bat|*.ld|*.txt) '
                     "sed -i 's/\r$//' \"$f\";; esac; done" % REMOTE)
        result = ssh("tar -xf - -C %s && %s && chown -R striker:striker %s && echo SYNCED"
                     % (REMOTE, normalise, REMOTE), stdin_bytes=tar.stdout)
        print(result.stdout.decode("utf-8", "replace").strip())
        print(result.stderr.decode("utf-8", "replace").strip()[:300])
    finally:
        try:
            os.remove(os.path.join(LOCAL, ".sync-list"))
        except OSError:
            pass

    after = remote_hashes()
    left = [f for f in here if here[f] != after.get(f)]

    # A receipt on the node, so anything that quotes this tree can say how fresh it is.
    # A copy with no date on it is a copy nobody can judge - which is exactly how a stale
    # README produced a confidently wrong answer earlier.
    head = subprocess.run(["git", "-C", LOCAL, "log", "-1", "--format=%h %s"],
                          capture_output=True, text=True, timeout=60).stdout.strip()
    receipt = ("synced from the operator PC on %s by tools/source-check.py\n"
               "files compared: %d, files copied: %d\n"
               "D:\\OS at: %s\n"
               % (__import__("time").strftime("%Y-%m-%dT%H:%M:%S"), len(here),
                  len(send), head or "unknown"))
    ssh("cat > %s/SOURCE-SYNC.txt" % REMOTE, stdin_bytes=receipt.encode())
    print("receipt written to %s/SOURCE-SYNC.txt" % REMOTE)
    print("after syncing: %d file(s) still differ" % len(left))
    for name in left[:10]:
        print("  still differs: %s" % name)
    print("RESULT: %s" % ("synced" if not left else "INCOMPLETE"))
    return 0 if not left else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
