#!/usr/bin/env python3
"""anvil-health - watch the machine's own drives (M32 Phase A prototype).

  anvil-health sample     take one sample per disk, append to the history (root)
  anvil-health report     read the history, speak in rates, print verdicts

Design rules, from M32-DRIVE-HEALTH.md:
  * the kernel/host records; the AI concludes. This tool records and reports,
    it does not pretend to predict.
  * rate, never absolute count. A stable 32280 can run for years.
  * two samples are a fact, one sample is an opinion.
  * a rising 199/188 is a CABLE finding, not a dead disk.
  * an alert names the serial and the role, always.
  * never write to a disk to test it.

History: one CSV per serial, append-only, in /srv/bickiron-data/health/.
"""

import csv
import datetime
import json
import os
import subprocess
import sys

HEALTH_DIR = "/srv/bickiron-data/health"
ALERT_DIR = "/srv/bickiron-data/alerts"
ALERT_FILE = os.path.join(ALERT_DIR, "alerts.jsonl")
IDENTITY = "/etc/anvil/identity.json"

# attribute id -> column name, for ATA/SATA drives
ATA_ATTRS = [(5, "a5_realloc"), (9, "a9_hours"), (10, "a10_spin_retry"),
             (187, "a187_reported_unc"), (188, "a188_cmd_timeout"),
             (194, "a194_temp"), (197, "a197_pending"), (198, "a198_offline_unc"),
             (199, "a199_crc")]
COLUMNS = (["ts", "serial", "role", "model", "smart"]
           + [name for _, name in ATA_ATTRS]
           + ["nvme_pct_used", "nvme_media_err", "nvme_spare", "io_errors"])


def identity_roles():
    """serial -> role, so the history names a disk the way the records do."""
    try:
        with open(IDENTITY) as f:
            d = json.load(f)
    except Exception:
        return {}
    roles = {}
    for entry in d.get("storage", {}).values():
        serial = entry.get("serial")
        if not serial:
            continue
        roles[serial] = (entry.get("label") or entry.get("role_short")
                         or entry.get("status") or entry.get("role") or "?")
    return roles


def smart_ata(dev):
    """One ATA drive: SMART status plus the attributes we care about."""
    out = {}
    try:
        # smartctl exits non-zero on a failing disk; the output is still valid.
        text = subprocess.run(["smartctl", "-H", "-A", "-i", dev],
                              capture_output=True, text=True, timeout=40).stdout
    except Exception as exc:
        return {"_error": repr(exc)}
    if "FAILED!" in text:
        out["smart"] = "FAILED"
    elif "PASSED" in text:
        out["smart"] = "PASSED"
    else:
        out["smart"] = "unknown"
    for line in text.splitlines():
        parts = line.split()
        if len(parts) >= 10 and parts[0].isdigit():
            try:
                ident = int(parts[0])
            except ValueError:
                continue
            for wanted, name in ATA_ATTRS:
                if ident == wanted:
                    out[name] = parts[-1]
        if "Device Model:" in line:
            out["model"] = line.split(":", 1)[1].strip()
    return out


def smart_nvme(dev):
    out = {}
    try:
        text = subprocess.run(["smartctl", "-H", "-A", "-i", dev],
                              capture_output=True, text=True, timeout=40).stdout
    except Exception as exc:
        return {"_error": repr(exc)}
    out["smart"] = "FAILED" if "FAILED!" in text else ("PASSED" if "PASSED" in text else "unknown")
    def grab(label):
        for line in text.splitlines():
            if line.strip().startswith(label):
                val = line.split(":", 1)[1].strip()
                digits = "".join(c for c in val.split()[0] if c.isdigit())
                return digits or "0"
        return ""
    out["nvme_pct_used"] = grab("Percentage Used")
    out["nvme_media_err"] = grab("Media and Data Integrity Errors")
    out["nvme_spare"] = grab("Available Spare")
    for line in text.splitlines():
        if "Model Number:" in line or "Device Model:" in line:
            out["model"] = line.split(":", 1)[1].strip()
            break
    return out


def io_errors(devname):
    """Kernel-logged I/O errors for this disk. Cheap, and a direct symptom."""
    try:
        text = subprocess.run(["dmesg"], capture_output=True, text=True, timeout=20).stdout
    except Exception:
        return ""
    return str(sum(1 for line in text.splitlines()
                   if devname in line and ("I/O error" in line or "critical medium error" in line)))


def sample():
    roles = identity_roles()
    os.makedirs(HEALTH_DIR, exist_ok=True)
    os.makedirs(ALERT_DIR, exist_ok=True)
    taken = 0
    for name in sorted(os.listdir("/sys/block")):
        if not (name.startswith("sd") or name.startswith("nvme")):
            continue
        dev = "/dev/" + name
        try:
            serial = subprocess.run(["lsblk", "-dno", "SERIAL", dev],
                                    capture_output=True, text=True, timeout=15).stdout.strip()
        except Exception:
            serial = ""
        if not serial:
            continue
        info = smart_nvme(dev) if name.startswith("nvme") else smart_ata(dev)
        if "_error" in info:
            print("  %-8s smartctl failed: %s" % (name, info["_error"]), file=sys.stderr)
            continue
        row = {c: "" for c in COLUMNS}
        row.update({
            "ts": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
            "serial": serial,
            "role": roles.get(serial, "unrecorded"),
            "model": info.get("model", ""),
            "smart": info.get("smart", ""),
            "io_errors": io_errors(name),
        })
        for key, value in info.items():
            if key in row:
                row[key] = value
        path = os.path.join(HEALTH_DIR, serial + ".csv")
        new = not os.path.exists(path)
        with open(path, "a", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=COLUMNS)
            if new:
                writer.writeheader()
            writer.writerow(row)
        os.chmod(path, 0o644)
        taken += 1
        print("  %-8s %-10s %-14s smart=%-7s%s" % (name, serial, row["role"], row["smart"],
                                                   "" if new else " (+1 sample)"))
    print("sampled %d disk(s) into %s" % (taken, HEALTH_DIR))


def num(v, default=None):
    try:
        return int(str(v).strip())
    except Exception:
        return default


def rate(first, last, hours):
    if hours <= 0:
        return 0.0
    return (last - first) / (hours / 24.0)


def present_serials():
    """Which disks are actually fitted right now.

    A history file outlives the disk it describes. Without this check, replacing a
    failing drive leaves a report that alerts forever about hardware that is not
    in the machine - and an alert that cannot stop is one people learn to ignore.
    The record stays; the alert does not.
    """
    serials = set()
    try:
        for name in os.listdir("/sys/block"):
            if not (name.startswith("sd") or name.startswith("nvme")):
                continue
            out = subprocess.run(["lsblk", "-dno", "SERIAL", "/dev/" + name],
                                 capture_output=True, text=True, timeout=15).stdout.strip()
            if out:
                serials.add(out)
    except Exception:
        pass
    return serials


def report():
    files = sorted(f for f in os.listdir(HEALTH_DIR) if f.endswith(".csv")) if os.path.isdir(HEALTH_DIR) else []
    fitted = present_serials()
    if not files:
        print("no history yet - run: anvil-health sample")
        return 0
    alerts = []
    print("DRIVE HEALTH - node-0001 (%d disk(s) with history)" % len(files))
    for fname in files:
        with open(os.path.join(HEALTH_DIR, fname)) as f:
            rows = list(csv.DictReader(f))
        if not rows:
            continue
        first, last = rows[0], rows[-1]
        try:
            t0 = datetime.datetime.fromisoformat(first["ts"])
            t1 = datetime.datetime.fromisoformat(last["ts"])
            hours = max((t1 - t0).total_seconds() / 3600.0, 0.0)
        except Exception:
            hours = 0.0

        serial, role, model = last["serial"], last["role"], last["model"]
        reasons, cable = [], []
        verdict = "STABLE"

        if fitted and serial not in fitted:
            print("\n  %s  (%s)" % (serial, role))
            print("    model    : %s" % model)
            print("    samples  : %d, last seen %s" % (len(rows), last["ts"]))
            print("    verdict  : ABSENT - not fitted in this machine (retired or removed)")
            continue

        if last["smart"] == "FAILED":
            verdict = "FAILING"
            reasons.append("the drive itself reports SMART FAILED")

        for col, label in (("a197_pending", "197 pending"), ("a198_offline_unc", "198 uncorrectable")):
            a, b = num(first.get(col)), num(last.get(col))
            if a is not None and b is not None and b > a:
                verdict = "DEGRADING" if verdict in ("STABLE", "WATCH") else verdict
                reasons.append("%s %d -> %d (sectors it cannot read)" % (label, a, b))

        a, b = num(first.get("a5_realloc")), num(last.get("a5_realloc"))
        if a is not None and b is not None and b > a:
            per_day = rate(a, b, hours)
            level = "DEGRADING" if per_day >= 10 else "WATCH"
            if verdict == "STABLE":
                verdict = level
            reasons.append("attribute 5 %d -> %d in %.1f h (%.1f/day)" % (a, b, hours, per_day))
        elif a is not None:
            reasons.append("attribute 5 steady at %d over %.1f h" % (a, hours))

        for col, label in (("a199_crc", "199 CRC"), ("a188_cmd_timeout", "188 timeouts")):
            a, b = num(first.get(col)), num(last.get(col))
            if a is not None and b is not None and b > a:
                cable.append("%s %d -> %d" % (label, a, b))

        io_a, io_b = num(first.get("io_errors"), 0) or 0, num(last.get("io_errors"), 0) or 0
        if io_b > io_a:
            cable.append("kernel I/O errors %d -> %d" % (io_a, io_b))

        # One sample is not evidence - but only for RATE based verdicts. A drive
        # that declares SMART FAILED has said so on its own authority, and that
        # must not be softened into "we don't know yet".
        if len(rows) < 2 and verdict == "STABLE":
            verdict = "OPINION"
            reasons.insert(0, "only one sample so far - rates need at least two")

        print("\n  %s  (%s)" % (serial, role))
        print("    model    : %s" % model)
        print("    samples  : %d over %.1f h" % (len(rows), hours))
        print("    verdict  : %s" % verdict)
        for r in reasons:
            print("      - %s" % r)
        if cable:
            print("    NOT the disk (cable/controller/power):")
            for c in cable:
                print("      - %s" % c)

        if verdict in ("WATCH", "DEGRADING", "FAILING"):
            alerts.append({
                "ts": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
                "serial": serial, "role": role, "verdict": verdict,
                "window_hours": round(hours, 1), "samples": len(rows),
                "reasons": reasons, "not_disk": cable,
                "advice": ("declared sacrificial target - corruption here is expected"
                           if "SCRATCH" in (role or "").upper()
                           else "move anything you care about, then verify the copy"),
            })

    if alerts:
        print("\n%d alert(s)" % len(alerts))
        # Only root appends to the machine's alert log; anyone may read the report.
        if os.geteuid() == 0:
            os.makedirs(ALERT_DIR, exist_ok=True)
            with open(ALERT_FILE, "a") as f:
                for a in alerts:
                    f.write(json.dumps(a) + "\n")
            print("written to %s" % ALERT_FILE)
        for a in alerts:
            print("  %s %s (%s): %s" % (a["verdict"], a["serial"], a["role"], a["reasons"][0]))
    else:
        print("\nno alerts")
    return 0


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "report"
    if mode == "sample":
        sample()
    elif mode == "report":
        sys.exit(report())
    else:
        print(__doc__)
        sys.exit(2)
