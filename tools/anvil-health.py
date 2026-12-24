#!/usr/bin/env python3
"""anvil-health - watch the machine's own drives (M32 Phase A prototype).

  anvil-health sample     take one sample per disk, append to the history (root)
  anvil-health report     read the history, speak in rates, print verdicts
  anvil-health space      how full every filesystem is, by role and serial
  anvil-health net        interfaces, default route, and three reachability probes

Design rules, from M32-DRIVE-HEALTH.md:
  * the kernel/host records; the AI concludes. This tool records and reports,
    it does not pretend to predict.
  * rate, never absolute count. A stable 32280 can run for years.
  * two samples are a fact, one sample is an opinion.
  * a rising 199/188 is a CABLE finding, not a dead disk.
  * an alert names the serial and the role, always.
  * never write to a disk to test it.

History: one CSV per serial, append-only, in /srv/anvil-data/health/.
"""

import csv
import datetime
import json
import os
import subprocess
import sys

HEALTH_DIR = "/srv/anvil-data/health"
ALERT_DIR = "/srv/anvil-data/alerts"
ALERT_FILE = os.path.join(ALERT_DIR, "alerts.jsonl")
# Overridable so the thresholds and the "a disk on the card is not in the machine"
# path can be tested without editing the real card.
IDENTITY = os.environ.get("ANVIL_IDENTITY", "/etc/anvil/identity.json")

# attribute id -> column name, for ATA/SATA drives
ATA_ATTRS = [(5, "a5_realloc"), (9, "a9_hours"), (10, "a10_spin_retry"),
             (187, "a187_reported_unc"), (188, "a188_cmd_timeout"),
             (194, "a194_temp"), (197, "a197_pending"), (198, "a198_offline_unc"),
             (199, "a199_crc")]
COLUMNS = (["ts", "serial", "role", "model", "smart"]
           + [name for _, name in ATA_ATTRS]
           + ["nvme_pct_used", "nvme_media_err", "nvme_spare", "io_errors"])

# Capacity thresholds. Percent first, because that is the question a person asks.
WARN_PCT, ALERT_PCT = 85.0, 95.0
# An absolute floor as well, because percentages alone mislead at both ends: 465 GB
# at 96% still has 18 GB spare, while a 20 GB root at 96% has 800 MB and is about to
# fail a write. Either rule trips, whichever comes first.
WARN_FREE_GB, ALERT_FREE_GB = 5.0, 1.0
# Below this size the absolute floor is meaningless: /boot/efi is 0.9 GB and would be
# permanently amber, which is exactly how a real warning gets trained out of a person.
SMALL_FS_GB = 20.0


def identity_storage():
    """serial -> the identity card's entry for that disk."""
    try:
        with open(IDENTITY) as f:
            d = json.load(f)
    except Exception:
        return {}
    out = {}
    for entry in d.get("storage", {}).values():
        serial = entry.get("serial")
        if serial:
            out[serial] = entry
    return out


def disk_name(entry):
    """What the records call this disk: the label if it has one, else the short role."""
    return (entry.get("label") or entry.get("role_short")
            or entry.get("status") or entry.get("role") or "?")


def identity_roles():
    """serial -> role, so the history names a disk the way the records do."""
    return {s: disk_name(e) for s, e in identity_storage().items()}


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


def _gb(n):
    try:
        return float(n) / (1024.0 ** 3)
    except (TypeError, ValueError):
        return 0.0


def capacity_level(size_bytes, avail_bytes):
    """(level, pct_used, free_gb) for one filesystem.

    Pulled out of space() so it can be tested on its own. A threshold that has only
    ever been exercised by a disk that happens to be healthy has not been tested at
    all - and "we have never been near 95%" is how a warning turns out to be wrong
    on the day it matters.
    """
    if not size_bytes or avail_bytes is None:
        return "unknown", None, None
    total = float(size_bytes)
    free_gb = _gb(avail_bytes)
    pct = 100.0 * (total - float(avail_bytes)) / total
    big = _gb(total) >= SMALL_FS_GB
    if pct >= ALERT_PCT or (big and free_gb < ALERT_FREE_GB):
        return "alert", pct, free_gb
    if pct >= WARN_PCT or (big and free_gb < WARN_FREE_GB):
        return "warn", pct, free_gb
    return "ok", pct, free_gb


def _lsblk_tree():
    """The block tree as JSON, so a serial stays attached to the filesystem it owns.

    Parsed from JSON rather than column output on purpose: the columns are for
    people, the JSON keeps the parent-child relationship the role mapping needs.
    """
    text = subprocess.run(["lsblk", "-J", "-b", "-o",
                           "NAME,TYPE,SIZE,SERIAL,MODEL,FSTYPE,MOUNTPOINTS,FSAVAIL"],
                          capture_output=True, text=True, timeout=20).stdout
    return json.loads(text).get("blockdevices", [])


def _walk(nodes, inherited=None):
    """Every node in the tree, each carrying the serial of the disk it sits on."""
    for node in nodes:
        serial = node.get("serial") or inherited
        yield node, serial
        for child, cserial in _walk(node.get("children") or [], serial):
            yield child, cserial


def space():
    """How full each filesystem is, named by role and serial.

    A disk that fills up is the one failure in this project that has no fix after
    the fact: nothing can be written, including the correction. So this reports
    before it happens, and treats a filesystem it cannot measure as a finding
    rather than as zero free or as a line quietly left out.
    """
    storage = identity_storage()
    # No spaces in a name: the console reads these lines as key=value tokens, and the
    # first version padded the numbers with spaces, which silently blanked them.
    names = {s: disk_name(e).replace(" ", "_") for s, e in storage.items()}
    try:
        tree = _lsblk_tree()
    except Exception as exc:
        print("space level=unknown note=cannot-read-block-devices (%r)" % (exc,))
        return 1
    if not storage:
        # Not fatal, and not silent: without the identity card a disk can only be
        # named by serial, and the loss of the card is itself the finding.
        print("space level=warn note=no-readable-identity-card disks-named-by-serial-only")

    rows = []
    fitted, mounted = set(), set()
    fitted_name, fitted_size = {}, {}
    filesystems = warn = alert = 0
    for node, serial in _walk(tree):
        if serial and node.get("type") == "disk":
            fitted.add(serial)
            # Measured now, not copied from the identity card: the card says what was
            # fitted when it was written, and the point of this report is now.
            fitted_name[serial] = node.get("name")
            fitted_size[serial] = _gb(node.get("size"))
        if node.get("fstype") == "swap":
            continue
        points = [p for p in (node.get("mountpoints") or []) if p]
        if not points:
            continue
        size = int(node.get("size") or 0)
        if not size:
            continue
        if serial:
            mounted.add(serial)
        avail = node.get("fsavail")
        level, pct, free_gb = capacity_level(size, avail)
        note = ""
        if level == "unknown":
            # A mounted filesystem that reported nothing is not empty and not full.
            # Calling it either would be a guess wearing a number's clothes.
            note = "mounted but reported no free space"
            alert += 1
        elif level == "alert":
            alert += 1
        elif level == "warn":
            warn += 1
        filesystems += 1
        rows.append((names.get(serial, "?"), serial or "-", node.get("name"),
                     points[0], _gb(size), free_gb, pct, level, note))

    absent = 0
    for serial, entry in sorted(storage.items()):
        if serial in mounted:
            continue
        if serial in fitted:
            # Fitted, readable, deliberately not mounted - the scratch disk. That is
            # the rule working, not a fault, and it is still worth printing because
            # "where did that disk go" deserves an answer.
            rows.append((names.get(serial, "?"), serial, fitted_name.get(serial, "-"), "-",
                         fitted_size.get(serial), None, None,
                         "unmounted", "no filesystem mounted (by rule if scratch)"))
        else:
            # On the card, not in the machine. Same rule as the history: the record
            # stays, the false alarm does not.
            absent += 1
            rows.append((names.get(serial, "?"), serial, "-", "-",
                         float(entry.get("size_gb") or 0) or None, None, None,
                         "absent", "not fitted in this machine"))  # nothing to measure

    print("CAPACITY - node-0001")
    # The thresholds are printed with the numbers they judge. A reader should not have
    # to go and find out where "amber" came from.
    print("limits warn_pct=%d alert_pct=%d warn_free_gb=%d alert_free_gb=%d small_fs_gb=%d"
          % (WARN_PCT, ALERT_PCT, WARN_FREE_GB, ALERT_FREE_GB, SMALL_FS_GB))
    # Fixed widths on the names, none on the numbers: a value containing a space is
    # two tokens to anything that reads this, and one of them is not a value.
    for role, serial, dev, mount, total, free_gb, pct, level, note in rows:
        print("disk role=%-13s serial=%-15s dev=%-9s mount=%-20s total_gb=%s free_gb=%s pct=%s level=%s%s"
              % (role, serial, dev, mount,
                 "%.1f" % total if total else "-",
                 "%.1f" % free_gb if free_gb is not None else "-",
                 "%.1f" % pct if pct is not None else "-",
                 level,
                 (" note=" + note) if note else ""))
    print("space fs=%d warn=%d alert=%d absent=%d" % (filesystems, warn, alert, absent))
    return 0


def _ping(host, wait=1):
    if not host:
        return False
    try:
        p = subprocess.run(["ping", "-c", "1", "-W", str(wait), host],
                           capture_output=True, text=True, timeout=wait + 4)
        return p.returncode == 0
    except Exception:
        return False


def _resolves(name):
    try:
        p = subprocess.run(["getent", "hosts", name], capture_output=True,
                           text=True, timeout=6)
        return p.returncode == 0 and bool(p.stdout.strip())
    except Exception:
        return False


def net():
    """Is the machine on a network, and how far does that network reach?

    Three questions, because they fail separately and a person needs to know which
    one broke: is there a link, is there a way out to the internet, and does a name
    resolve. "No internet" and "no LAN" are different problems with different
    fixes, and a single "offline" would hide that.
    """
    try:
        link = subprocess.run(["ip", "-br", "link"], capture_output=True,
                              text=True, timeout=15).stdout
        addr = subprocess.run(["ip", "-br", "addr"], capture_output=True,
                              text=True, timeout=15).stdout
        routes = subprocess.run(["ip", "route", "show", "default"], capture_output=True,
                                text=True, timeout=15).stdout
    except Exception as exc:
        print("net level=unknown note=ip-command-failed (%r)" % (exc,))
        return 1

    flags = {}
    for line in link.splitlines():
        parts = line.split(None, 2)
        if len(parts) >= 2:
            flags[parts[0]] = parts[2] if len(parts) > 2 else ""

    print("NETWORK - node-0001")
    for line in addr.splitlines():
        parts = line.split()
        if not parts or parts[0] == "lo":
            continue
        name, state = parts[0], parts[1]
        addrs = [p for p in parts[2:] if not p.startswith("link/")]
        v4 = next((a.split("/")[0] for a in addrs if ":" not in a), "-")
        carrier = 1 if "LOWER_UP" in flags.get(name, "") else 0
        speed = "-"
        try:
            with open("/sys/class/net/%s/speed" % name) as f:
                speed = f.read().strip()
        except Exception:
            pass  # wifi reports EINVAL here; that is a fact about the driver, not a fault
        print("iface name=%-9s state=%-9s carrier=%d speed_mbps=%-5s addr=%s"
              % (name, state, carrier, speed, v4))

    gw = dev = src = None
    for line in routes.splitlines():
        w = line.split()
        if w[:1] != ["default"]:
            continue
        gw = w[w.index("via") + 1] if "via" in w else None
        dev = w[w.index("dev") + 1] if "dev" in w else None
        src = w[w.index("src") + 1] if "src" in w else None
        break
    print("route default=%s dev=%s src=%s" % (gw or "-", dev or "-", src or "-"))

    # Probes are bounded and few: this runs inside a status refresh, and a check
    # that takes ten seconds has stopped being a status.
    gw_ok, inet_ok, dns_ok = _ping(gw), _ping("1.1.1.1", wait=2), _resolves("deb.debian.org")
    # The level is decided by the strongest evidence, not the loudest probe. Some
    # providers filter ICMP to 1.1.1.1 and nothing is wrong; a resolved name is proof
    # the path works whether or not a ping comes back, so DNS decides. An alert here
    # has to mean something, or the amber is trained out of the person reading it.
    if not gw_ok:
        level = "alert"
    elif dns_ok:
        level = "ok"
    else:
        level = "warn"
    print("probe gateway=%s internet=%s dns=%s level=%s"
          % ("ok" if gw_ok else "fail", "ok" if inet_ok else "fail",
             "ok" if dns_ok else "fail", level))
    return 0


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
    elif mode == "space":
        sys.exit(space())
    elif mode == "net":
        sys.exit(net())
    else:
        print(__doc__)
        sys.exit(2)
