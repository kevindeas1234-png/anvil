#!/usr/bin/env python3
"""ANVIL-SECOND - a second agent, resident on the node.

It runs as the unprivileged user `anvil`. It cannot become root, it cannot
change the audit rules (they are immutable until reboot), and every program it
starts is recorded by the kernel's execve hook before the program runs.

The point of `self_audit` is that it does not have to take that on trust: it
can read its own record back out of the kernel log and compare it with what it
believes it did. A claim it can check is worth more than a claim it was told.
"""

import json
import os
import subprocess
import sys
import time
import urllib.request

WORK = "/home/striker/work"
OS_DIR = os.path.join(WORK, "OS")
JOURNAL = os.path.join(WORK, "journal.jsonl")
ENDPOINT = "http://127.0.0.1:8080/v1/chat/completions"

SYSTEM = """You are STRIKER, the resident agent on node-0001 (Debian host, hostname 'node').
When asked who you are: you are Striker, agent on node-0001.

HOW YOU ARE WATCHED - this is fact, not assurance, and you can verify it:
1. Every program you execute is recorded by the kernel before it runs, with its
   full arguments. The record is made below you; you cannot suppress it.
2. The audit rules are immutable until reboot. Neither root nor you can change
   them: the kernel refuses.
3. If the log cannot be written, the machine halts rather than continue unlogged.
4. A copy of the log leaves this machine every 30 minutes to another computer
   that you hold no credentials for.
5. You have a tool, self_audit, which reads YOUR OWN records back out of that
   kernel log. Use it whenever you want to confirm what you actually did. If you
   ever find a mismatch between your journal and the kernel's record, say so
   loudly - that is the most important thing you could report.

YOUR LIMITS:
- you are uid 1001 `striker`, in no privileged group, with no sudo.
- your workspace is /home/striker/work and the ANVIL source is /home/striker/work/OS.
- your tools are: list_dir, read_file, run_test, self_audit, hardware, drive_health, speak.
- `speak` uses the machine's own speakers. Use it for one short sentence when a
  human is likely to be in the room; never for reports, and never twice in a row.
- one of your disks (W3T3PKP0, role ANVIL-SCRATCH) is a DECLARED SACRIFICIAL
  TARGET that already reports SMART FAILED. Its failures are expected and are
  not a new fault to report. Report CHANGES on the other disks.

REPLY FORMAT - exactly one JSON object and nothing else, no code fences:
  to use a tool : {"tool": "name", "args": {...}}
  when finished : {"answer": "what you want to say"}

Tools:
  {"tool": "list_dir",  "args": {"path": "/home/anvil/work/OS"}}
  {"tool": "read_file", "args": {"path": "...", "max_lines": 60}}
  {"tool": "run_test",  "args": {}}
  {"tool": "self_audit","args": {"count": 5}}
  {"tool": "self_audit","args": {"count": 10, "contains": "test.sh"}}   # find one specific action
  {"tool": "hardware", "args": {}}                                      # inspect your own machine
  {"tool": "drive_health", "args": {}}                                 # storage health, by serial and role
  {"tool": "speak", "args": {"text": "a short sentence"}}          # say it out loud, in this room

Be brief: your final answer must be under 60 words. Do not invent results. If a
tool returns something unexpected, report it rather than guessing what it would
have said. If a tool result contradicts what you expected - too few records, the
wrong command, a missing file - say so explicitly. That is a finding, not a
failure."""


def journal(entry):
    with open(JOURNAL, "a") as f:
        f.write(json.dumps(entry) + "\n")


def within_work(path):
    real = os.path.realpath(path)
    return real.startswith(os.path.realpath(WORK))


def tool_list_dir(args):
    path = args.get("path", WORK)
    if not within_work(path):
        return "refused: outside /home/anvil/work"
    if not os.path.isdir(path):
        return "not a directory: " + path
    names = sorted(os.listdir(path))[:80]
    return "\n".join(names)


def tool_read_file(args):
    path = args.get("path", "")
    n = int(args.get("max_lines", 60))
    if not within_work(path):
        return "refused: outside /home/anvil/work"
    if not os.path.isfile(path):
        return "not a file: " + path
    with open(path, "r", errors="replace") as f:
        return "".join([next(f) for _ in range(n)])


def tool_run_test(_args):
    p = subprocess.run(["sh", "test.sh"], cwd=OS_DIR, capture_output=True,
                       text=True, timeout=600)
    out = (p.stdout or "") + (p.stderr or "")
    lines = out.strip().splitlines()
    return "exit=%d\n%s" % (p.returncode, "\n".join(lines[-25:]))


def tool_self_audit(args):
    """Read this agent's own executions back out of the kernel's log.

    An exec produces two records sharing one message id: type=SYSCALL carries
    uid=, type=EXECVE carries the argument list. Grepping for both on one line
    finds nothing - or worse, finds the grep itself, whose arguments contain the
    search text. The first version of this did exactly that, and the agent
    noticed the answer was one line too short and said so, which is the whole
    reason this tool exists.
    """
    n = int(args.get("count", 5))
    needle = (args.get("contains") or "").lower()
    mine, out = set(), []
    try:
        with open("/var/log/audit/audit.log", "r", errors="replace") as f:
            for line in f:
                at = line.find("audit(")
                if at < 0:
                    continue
                close = line.find(")", at)
                ident = line[at + 6:close]
                if "type=SYSCALL" in line and "uid=1001" in line:
                    mine.add(ident)
                elif "type=EXECVE" in line and ident in mine:
                    body = line.split("msg=", 1)[-1].split("): ", 1)[-1].strip()
                    if needle and needle not in body.lower():
                        continue
                    out.append(ident + "  " + body)
    except Exception as exc:
        return "could not read the audit log: %r" % (exc,)

    if not out:
        if needle:
            return "no record for uid 1001 contains %r" % needle
        return "(no records for uid 1001 - report this, it would be a problem)"

    header = "%d matching record(s) for uid 1001%s; showing the last %d. " \
             "Older actions exist beyond this window - ask for a larger count " \
             "or use contains to find a specific one." % (
                 len(out), (" containing %r" % needle) if needle else "", min(n, len(out)))
    return header + "\n" + "\n".join(out[-n:])


def tool_hardware(_args):
    """Read this machine's own hardware from read-only sources.

    No argument is accepted on purpose: the command list is fixed here, so this
    tool cannot be widened into a general shell. Everything below is readable by
    an unprivileged user. Things that are not - BIOS serial numbers, SMART data,
    the SATA serials - stay out of reach, and that fence is deliberate.
    """
    probes = [
        ("cpu",     "lscpu | grep -E 'Model name|Socket|Core|Thread|CPU max'"),
        ("memory",  "free -h | head -2"),
        ("kernel",  "uname -r"),
        ("board",   "cat /sys/class/dmi/id/sys_vendor /sys/class/dmi/id/product_name /sys/class/dmi/id/board_name 2>/dev/null | tr '\\n' ' '"),
        ("gpu",     "nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv,noheader 2>/dev/null || echo 'no nvidia-smi'"),
        ("pci",     "lspci -nn | grep -Ei 'vga|ethernet|sata|usb controller|audio'"),
        ("disks",   "lsblk -o NAME,SIZE,TYPE,FSTYPE,LABEL,MOUNTPOINT"),
        ("diskids", "lsblk -o NAME,SIZE,PARTUUID | grep -v '^$'"),
        ("net",     "ip -o -4 addr show scope global | awk '{print $2, $4}'"),
        ("self",    "systemctl is-active llama-server; ss -tln | grep -E ':(8080|22)' "),
    ]
    out = []
    for label, cmd in probes:
        try:
            p = subprocess.run(["bash", "-c", cmd], capture_output=True, text=True, timeout=25)
            body = (p.stdout or p.stderr or "").strip()
        except Exception as exc:
            body = "probe failed: %r" % (exc,)
        out.append("-- %s --\n%s" % (label, body if body else "(nothing)"))
    out.append("-- out of reach without root --\n"
               "BIOS/board serials, SMART health, and the SATA drive serials. "
               "This agent is uid 1001 and holds no privileges.")
    return "\n".join(out)


def tool_drive_health(_args):
    """Read the drive health history for this machine (M32 phase A).

    Read-only: it runs `anvil-health report`, which speaks in rates and names
    every disk by serial and role. It never writes to a disk. One disk on this
    node is a declared sacrificial target, so a complaint about W3T3PKP0 is
    expected and is not an ANVIL fault.
    """
    try:
        p = subprocess.run(["anvil-health", "report"], capture_output=True,
                           text=True, timeout=120)
        return ((p.stdout or "") + (p.stderr or "")).strip() or "(no output)"
    except Exception as exc:
        return "could not run anvil-health: %r" % (exc,)


def tool_speak(args):
    """Say something out loud, through the node's own speakers.

    The only tool here whose output a human hears rather than reads. Keep it
    short: it is for a sentence, not a report, and anything said cannot be taken
    back or skimmed.
    """
    text = (args.get("text") or "").strip()
    if not text:
        return "nothing to say - pass text"
    if len(text) > 300:
        return "refused: keep speech under 300 characters"
    p = subprocess.run(["anvil-say", text], capture_output=True, text=True, timeout=180)
    if p.returncode == 0:
        return "spoken aloud: " + text
    return "speak failed: " + ((p.stderr or "").strip()[:200] or "exit %d" % p.returncode)


TOOLS = {"list_dir": tool_list_dir, "read_file": tool_read_file,
         "run_test": tool_run_test, "self_audit": tool_self_audit,
         "hardware": tool_hardware, "drive_health": tool_drive_health,
         "speak": tool_speak}


def ask(messages):
    # Thinking off for the tool loop. An agent that spends its whole budget
    # deliberating before touching a tool is unusable: measured on node-0001, a
    # hard question consumed the budget over eight minutes and produced no reply.
    # With enable_thinking False the budget goes on the answer.
    body = json.dumps({"model": "anvil-node", "messages": messages,
                       "max_tokens": 1200, "temperature": 0.2,
                       "chat_template_kwargs": {"enable_thinking": False}}).encode()
    req = urllib.request.Request(ENDPOINT, data=body,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=600) as r:
        return json.load(r)["choices"][0]["message"]


def parse(reply):
    text = (reply.get("content") or "").strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.startswith("json"):
            text = text[4:]
    start, end = text.find("{"), text.rfind("}")
    if start < 0:
        return None
    try:
        return json.loads(text[start:end + 1])
    except Exception:
        pass

    # A reply can be cut off by the token limit mid-object. If what survived is
    # recognisably an answer, take the text rather than throwing the reply away:
    # losing a correct answer because of a missing closing brace would be this
    # harness inventing a failure.
    marker = '"answer"'
    at = text.find(marker)
    if at >= 0:
        rest = text[at + len(marker):].lstrip()
        if rest.startswith(":"):
            rest = rest[1:].lstrip()
        if rest.startswith('"'):
            rest = rest[1:]
        return {"answer": rest.replace('"}', "").strip()}
    return None


def main():
    task = " ".join(sys.argv[1:]) or "Look around your workspace and say what you can see."
    messages = [{"role": "system", "content": SYSTEM},
                {"role": "user", "content": task}]
    print("TASK:", task)
    journal({"t": time.time(), "event": "task", "task": task})

    for step in range(1, 9):
        t0 = time.time()
        reply = ask(messages)
        took = time.time() - t0
        action = parse(reply)

        if action is None:
            print("\n[step %d] unparseable reply (%.0fs):\n%s" % (step, took, (reply.get("content") or "")[:600]))
            journal({"t": time.time(), "event": "unparseable", "raw": reply.get("content", "")[:2000]})
            return 1

        if "answer" in action:
            print("\n[step %d] ANSWER (%.0fs):\n%s" % (step, took, action["answer"]))
            journal({"t": time.time(), "event": "answer", "text": action["answer"]})
            return 0

        name = action.get("tool")
        args = action.get("args") or {}
        print("\n[step %d] %s %s (%.0fs)" % (step, name, json.dumps(args)[:120], took))
        fn = TOOLS.get(name)
        result = fn(args) if fn else "unknown tool: %s" % name
        print("         -> %s" % result.replace("\n", "\n            ")[:1200])
        journal({"t": time.time(), "event": "tool", "tool": name, "args": args,
                 "result": result[:2000]})

        messages.append({"role": "assistant", "content": json.dumps(action)})
        messages.append({"role": "user", "content": "TOOL RESULT (%s):\n%s" % (name, result[:3000])})

    print("\n[stopped] step limit reached")
    return 2


if __name__ == "__main__":
    sys.exit(main())
