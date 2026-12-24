"""BICKIRON console - a human desk for node-0001.

Runs on this PC. Talks to the node over the same SSH key everything else uses:
no ports opened, nothing exposed, and the key is the only credential involved.

What it gives a person:
  * the machine's state at a glance - uptime, model, drive verdicts
  * a box to ask the resident model, with the option to have the answer spoken
    aloud by the node itself
  * the three things we keep doing by hand: run the BICKIRON test, read the drive
    health, read the audit tail
  * a log of everything it did, so the console is part of the record and not a
    thing that happens off the record
"""

import os
import queue
import subprocess
import threading
import time
import tkinter as tk
from tkinter import ttk

SSH = r"C:\Windows\System32\OpenSSH\ssh.exe"
KEY = os.path.expanduser(r"~\.ssh\anvil_node")
HOST = "root@node.modem"
LOG = os.path.expanduser(r"~\BICKIRON\console.log")

SSH_OPTS = ["-i", KEY, "-o", "StrictHostKeyChecking=accept-new",
            "-o", "BatchMode=yes", "-o", "ConnectTimeout=5"]


def ssh(command, stdin_text=None, timeout=600):
    """Run one command on the node. Returns (ok, output)."""
    try:
        p = subprocess.run([SSH] + SSH_OPTS + [HOST, command],
                           input=stdin_text, capture_output=True, text=True,
                           timeout=timeout)
        out = (p.stdout or "") + (p.stderr or "")
        return p.returncode == 0, out.strip()
    except subprocess.TimeoutExpired:
        return False, "timed out after %d s" % timeout
    except Exception as exc:
        return False, repr(exc)


class Console(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("BICKIRON console - node-0001")
        self.geometry("980x720")
        self.results = queue.Queue()
        self.status_results = queue.Queue()
        self.busy = False
        self.status_running = False

        self._build()
        self.log("console started")
        self.refresh_status()
        self.after(500, self._drain)

    # ---------------------------------------------------------------- layout
    def _build(self):
        pad = {"padx": 6, "pady": 4}

        top = ttk.LabelFrame(self, text="node-0001  (192.168.0.233)")
        top.pack(fill="x", **pad)
        # The lights, as a legend, with the one that is lit right now marked. The
        # machine already publishes its state to /run/anvil-lamps/state, so this is
        # a readout rather than a guess at what the colours might mean.
        legend = ttk.Frame(top)
        legend.pack(fill="x", padx=4, pady=(0, 2))
        ttk.Label(legend, text="case lights:").pack(side="left")
        self.chips = {}
        for state, bg, fg, label in (
                ("standby", "#0060ff", "white", "standby"),
                ("working", "#00c000", "black", "working"),
                ("waiting", "#ffa000", "black", "waiting for you"),
                ("alert",   "#ff0000", "white", "alert"),
                ("security", "#b00000", "white", "security"),
                ("asleep",  "#2a1a10", "#ffd9a0", "asleep")):
            chip = tk.Label(legend, text=" " + label + " ", bg=bg, fg=fg,
                            font=("Segoe UI", 9), bd=1, relief="flat")
            chip.pack(side="left", padx=3)
            self.chips[state] = chip

        ttk.Button(top, text="Refresh", command=self.refresh_status).pack(anchor="e", padx=4, pady=2)
        self.status = tk.Text(top, height=9, wrap="word", font=("Consolas", 9))
        self.status.pack(fill="x", padx=4, pady=4)
        self.status.configure(state="disabled")

        ask = ttk.LabelFrame(self, text="ask the resident model")
        ask.pack(fill="x", **pad)
        self.prompt = tk.Entry(ask, font=("Segoe UI", 10))
        self.prompt.pack(fill="x", padx=4, pady=4)
        self.prompt.bind("<Return>", lambda _e: self.ask(speak=False))
        row = ttk.Frame(ask)
        row.pack(fill="x", padx=4, pady=2)
        self.ask_btn = ttk.Button(row, text="Ask", command=lambda: self.ask(False))
        self.ask_btn.pack(side="left")
        self.ask_speak_btn = ttk.Button(row, text="Ask and speak", command=lambda: self.ask(True))
        self.ask_speak_btn.pack(side="left", padx=6)
        ttk.Button(row, text="Speak this text", command=self.speak_typed).pack(side="left")

        actions = ttk.LabelFrame(self, text="the things we keep doing by hand")
        actions.pack(fill="x", **pad)
        arow = ttk.Frame(actions)
        arow.pack(fill="x", padx=4, pady=4)
        self.test_btn = ttk.Button(arow, text="Run BICKIRON test", command=self.run_test)
        self.test_btn.pack(side="left")
        self.health_btn = ttk.Button(arow, text="Drive health", command=self.health)
        self.health_btn.pack(side="left", padx=6)
        self.audit_btn = ttk.Button(arow, text="Audit tail", command=self.audit)
        self.audit_btn.pack(side="left")

        # Copying text out of a window should not require knowing a keyboard
        # shortcut. These put the whole pane on the clipboard in one click, and the
        # right-click menus handle selections.
        ttk.Button(arow, text="Copy output", command=lambda: self.copy_text(self.output, "output")).pack(side="right")
        ttk.Button(arow, text="Copy status", command=lambda: self.copy_text(self.status, "status")).pack(side="right", padx=6)

        out = ttk.LabelFrame(self, text="output")
        out.pack(fill="both", expand=True, **pad)
        self.output = tk.Text(out, wrap="word", font=("Consolas", 9))
        self.output.pack(fill="both", expand=True, padx=4, pady=4)
        sb = ttk.Scrollbar(self.output, command=self.output.yview)
        sb.pack(side="right", fill="y")
        self.output.configure(yscrollcommand=sb.set)

        self.state = ttk.Label(self, text="idle", anchor="w")
        self.state.pack(fill="x", padx=8, pady=(0, 6))

        self._menus()

    def _menus(self):
        """Right-click menus: copy a selection, copy everything, paste, clear."""
        def menu_for(widget, paste=False):
            m = tk.Menu(widget, tearoff=0)
            m.add_command(label="Copy selection", command=lambda: self.copy_selection(widget))
            m.add_command(label="Copy everything", command=lambda: self.copy_text(widget, widget.winfo_name()))
            if paste:
                m.add_command(label="Paste", command=lambda: self.paste_into(widget))
            m.add_separator()
            if paste:
                m.add_command(label="Clear", command=lambda: widget.delete(0, "end"))
            else:
                m.add_command(label="Clear", command=lambda: self.clear_pane(widget))

            def show(event):
                try:
                    m.tk_popup(event.x_root, event.y_root)
                finally:
                    m.grab_release()
            return show

        self.output.bind("<Button-3>", menu_for(self.output))
        self.status.bind("<Button-3>", menu_for(self.status))
        self.prompt.bind("<Button-3>", menu_for(self.prompt, paste=True))

        # Ctrl+C and Ctrl+V explicitly, in every text area.
        for w in (self.output, self.status):
            w.bind("<Control-c>", lambda _e, w=w: self.copy_selection(w))
        self.prompt.bind("<Control-v>", lambda _e: self.paste_into(self.prompt))

    def copy_selection(self, widget):
        try:
            text = widget.get("sel.first", "sel.last")
        except tk.TclError:
            text = ""
        if not text:
            self.set_state("nothing selected - use Copy everything, or right-click")
            return
        self.clipboard_clear()
        self.clipboard_append(text)
        self.set_state("copied %d characters to the clipboard" % len(text))

    def copy_text(self, widget, label="pane"):
        text = widget.get("1.0", "end").strip()
        if not text:
            self.set_state("%s is empty" % label)
            return
        self.clipboard_clear()
        self.clipboard_append(text)
        self.set_state("copied %s (%d characters) to the clipboard" % (label, len(text)))

    def paste_into(self, widget):
        try:
            text = self.clipboard_get()
        except tk.TclError:
            self.set_state("clipboard is empty")
            return
        widget.insert("end", text)
        self.set_state("pasted %d characters" % len(text))

    def clear_pane(self, widget):
        # The status pane is read-only; editing it needs the lock lifted first, and
        # putting it back afterwards. A widget that can be cleared but not
        # refilled would be worse than one that refuses.
        was = str(widget.cget("state"))
        try:
            widget.configure(state="normal")
            widget.delete("1.0", "end")
        finally:
            widget.configure(state=was)

    # ----------------------------------------------------------------- utils
    def log(self, text):
        try:
            os.makedirs(os.path.dirname(LOG), exist_ok=True)
            with open(LOG, "a", encoding="utf-8") as f:
                f.write("%s  %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), text))
        except Exception:
            pass

    def show(self, text):
        self.output.delete("1.0", "end")
        self.output.insert("end", text + "\n")

    def set_state(self, text):
        self.state.configure(text=text)

    def set_busy(self, busy):
        self.busy = busy
        for b in (self.ask_btn, self.ask_speak_btn, self.test_btn,
                  self.health_btn, self.audit_btn):
            b.configure(state="disabled" if busy else "normal")

    def run_async(self, label, fn):
        if self.busy:
            return
        self.set_busy(True)
        self.set_state(label)
        self.show(label + " ...")

        def worker():
            try:
                ok, out = fn()
            except Exception as exc:
                ok, out = False, repr(exc)
            self.results.put((label, ok, out))

        threading.Thread(target=worker, daemon=True).start()

    def _drain(self):
        try:
            while True:
                ok, out = self.status_results.get_nowait()
                self.status_running = False
                self._show_status(ok, out)
        except queue.Empty:
            pass
        try:
            while True:
                label, ok, out = self.results.get_nowait()
                self.show(("OK: " if ok else "FAILED: ") + label + "\n\n" + out)
                self.set_state(("done: " if ok else "failed: ") + label)
                self.set_busy(False)
                self.log(label + (" ok" if ok else " failed"))
        except queue.Empty:
            pass
        self.after(300, self._drain)

    # --------------------------------------------------------------- actions
    def refresh_status(self):
        """Read the node's state in the background.

        This used to run ssh on the UI thread, which froze the window for the whole
        connection timeout whenever the node was off - a hang that looked like the
        console being broken rather than the machine being down. Everything that
        touches the network now runs on a thread and comes back through a queue.
        """
        if self.status_running:
            self.after(5000, self.refresh_status)
            return
        self.status_running = True
        # The node reports; this side formats. Asking awk to do it meant nesting
        # quotes through bash, ssh, Python and awk, and the first attempt was a
        # syntax error four layers deep. Parsing here costs three lines and cannot
        # be mis-quoted.
        cmd = ('echo "--lights--"; cat /run/anvil-lamps/state 2>/dev/null || echo "unknown"; '
               'echo "--up--"; uptime -p; '
               'echo "--model--"; systemctl is-active llama-server; '
               'echo "--lampsvc--"; systemctl is-active anvil-lamps; '
               'echo "--disk--"; df -h / | tail -1; '
               'echo "--report--"; anvil-health report')

        def worker():
            ok, out = ssh(cmd, timeout=40)
            self.status_results.put((ok, out))

        threading.Thread(target=worker, daemon=True).start()
        self.after(20000, self.refresh_status)

    @staticmethod
    def format_status(out):
        """Turn the node's labelled output into a compact panel.

        One line per disk: a status panel that cuts off after the first of four
        drives is worse than none, which is what the first version did.
        """
        import re
        sections, current = {}, "head"
        for line in out.splitlines():
            m = re.match(r"^--(\w+)--$", line.strip())
            if m:
                current = m.group(1)
                sections.setdefault(current, [])
                continue
            sections.setdefault(current, []).append(line)

        # the lit one, published by the lamps service
        lamp_state = " "
        for line in sections.get("lights", []):
            parts = line.split()
            if parts:
                lamp_state = parts[0]
                break

        lines = []
        up = " ".join(sections.get("up", [])).strip()
        if up:
            lines.append("up:     " + up)
        for key, label in (("model", "model"), ("lampsvc", "lights")):
            v = " ".join(sections.get(key, [])).strip()
            if v:
                lines.append("%-7s %s" % (label + ":", "running" if v == "active" else v))
        disk = " ".join(sections.get("disk", [])).strip().split()
        if len(disk) >= 4:
            lines.append("root:   %s used of %s (%s free)" % (disk[2], disk[1], disk[3]))

        serial, verdicts = None, []
        for line in sections.get("report", []):
            s = line.strip()
            m = re.match(r"^([A-Za-z0-9\-]{6,})\s+\(", s)
            if m:
                serial = m.group(1)
                continue
            if s.startswith("verdict") and serial:
                verdicts.append((serial, s.split(":", 1)[1].strip() if ":" in s else s))
                serial = None
        if verdicts:
            lines.append("drives:")
            for serial, verdict in verdicts:
                lines.append("  %-18s %s" % (serial, verdict))
        return ("\n".join(lines) if lines else out), lamp_state

    def mark_lamp(self, lit):
        """Mark which legend entry is lit: raised and bold, the rest flat."""
        for state, chip in self.chips.items():
            if state == lit:
                chip.configure(relief="sunken", bd=2, font=("Segoe UI", 9, "bold"))
            else:
                chip.configure(relief="flat", bd=1, font=("Segoe UI", 9))

    def _show_status(self, ok, out):
        self.status.configure(state="normal")
        self.status.delete("1.0", "end")
        if ok:
            text, lit = self.format_status(out)
            self.status.insert("end", text)
            self.mark_lamp(lit)
            if not self.state.cget("text").startswith("working"):
                self.set_state("connected")
        else:
            self.status.insert("end", "node unreachable - is it powered on?\n")
            self.set_state("node unreachable (retrying every 20 s)")
        self.status.configure(state="disabled")
        self.log("status: " + ("ok" if ok else "unreachable"))

    def ask(self, speak):
        text = self.prompt.get().strip()
        if not text:
            self.set_state("type a question first")
            return
        cmd = "anvil-ask" + (" --speak" if speak else "")
        self.run_async(("ask and speak: " if speak else "ask: ") + text[:60],
                       lambda: ssh(cmd, stdin_text=text + "\n", timeout=900))

    def speak_typed(self):
        text = self.prompt.get().strip()
        if not text:
            self.set_state("type something to speak first")
            return
        self.run_async("speak: " + text[:60],
                       lambda: ssh('anvil-say "$(cat)"', stdin_text=text + "\n", timeout=300))

    def run_test(self):
        self.run_async("BICKIRON test on the node",
                       lambda: ssh("cd /home/kevin/OS && sh test.sh > /tmp/console-test.log 2>&1; "
                                   "echo \"exit=$?\"; tail -12 /tmp/console-test.log", timeout=900))

    def health(self):
        self.run_async("drive health", lambda: ssh("anvil-health report", timeout=180))

    def audit(self):
        self.run_async("audit tail",
                       lambda: ssh('grep -a "type=EXECVE" /var/log/audit/audit.log | tail -25', timeout=120))


if __name__ == "__main__":
    Console().mainloop()
