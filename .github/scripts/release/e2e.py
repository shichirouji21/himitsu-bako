"""End-to-end workflows of an installed himitsu-bako release, with made-up secrets in a throwaway store.

  python3 e2e.py --launcher BIN --os macos|linux --backend NAME --version X.Y.Z --work DIR

BIN is the installed bin/himitsu-bako (the launcher). Every command of the program runs through it, in
an environment built from nothing: HOME, TMPDIR, SECRET_STORE_DIR and XDG_RUNTIME_DIR inside DIR, and
PATH = a directory of decoys, then /usr/bin:/bin. The decoys carry the names of the bundled tools (age,
age-keygen, fzf and the Linux clipboard tools) and only record that they ran: the launcher must put the
bundled copies first, so a decoy that runs is a failure. Nothing of the real user's store is read: the
store is always SECRET_STORE_DIR.

Backends (the clipboard the program meets):
  macos      the real pasteboard through /usr/bin/pbcopy and pbpaste;
  x11        a private Xvfb display; the program uses the bundled xclip (the X11 tool wins, since no
             Wayland socket exists); the test reads and writes the clipboard with the system's xsel;
  wayland    a private headless sway; the program uses the bundled wl-copy and wl-paste; the test uses
             the system's wl-clipboard;
  substitute pbcopy and pbpaste that keep the clipboard in a file: the flows run, the clipboard
             integration does not.
Every backend but the last is refused unless this runs on a hosted runner of GitHub Actions, a machine that
is thrown away afterwards: on any other machine a mistake here could reach somebody's clipboard.

On macOS a program with the native part makes protected identities. Nobody can answer macOS's own question on a hosted
machine, so none is asked here: the test shows that a first save is refused without a terminal, and ends at the
unanswered question about the backup, each before a key is made; then it goes on with a store whose identity.txt
the bundled age-keygen made, as an older version would have.

The workflows: first save (identity created, ciphertext checked with the bundled age), more saves with a
non-ASCII value, reveal by name, reveal through the bundled fzf on a pseudo-terminal, the detached
cleaner (its process, its environment, the clear within the bound, a changed clipboard kept), rename
and delete through fzf, a reveal and a save with PATH unset, no plaintext left in files, no decoy run.
"""

import argparse
import os
import pty
import re
import select
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import termios
import fcntl
import time
import uuid

ANSI = re.compile(rb"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[()][A-Za-z0-9]|\x1b[=>78DEHMc]")
CLEANER_ARG = "--internal-clipboard-cleaner"
DECOYS = ("age", "age-keygen", "fzf", "wl-copy", "wl-paste", "xclip", "xsel")

failures = []


def check(ok, what, detail=""):
    print("%-4s %s%s" % ("ok" if ok else "FAIL", what, (": " + detail) if detail else ""), flush=True)
    if not ok:
        failures.append(what)
    return ok


def info(text):
    print("     " + text, flush=True)


def refusal(backend, environment):
    """Why this backend must not be used here, or None. A hosted runner says so in its environment."""
    if backend == "substitute":
        return None
    if environment.get("GITHUB_ACTIONS") == "true" and environment.get("RUNNER_ENVIRONMENT") == "github-hosted":
        return None
    return "the %s backend uses a real clipboard and runs only on a hosted runner; use substitute here" % backend


class Clipboard:
    """The test's own access to the clipboard, independent of the program."""

    def __init__(self, backend, work):
        self.backend = backend
        self.work = work
        self.procs = []
        self.env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": os.path.join(work, "display-home")}
        os.makedirs(self.env["HOME"], exist_ok=True)
        self.app_env = {}
        if backend == "macos":
            self.copy_cmd, self.paste_cmd = ["/usr/bin/pbcopy"], ["/usr/bin/pbpaste"]
        elif backend == "substitute":
            self.file = os.path.join(work, "substitute-clipboard")
            sub = os.path.join(work, "substitute-bin")
            os.makedirs(sub)
            for name, body in (("pbcopy", 'cat > "%s.tmp" && mv "%s.tmp" "%s"' % ((self.file,) * 3)),
                               ("pbpaste", 'cat "%s" 2>/dev/null; exit 0' % self.file)):
                with open(os.path.join(sub, name), "w") as f:
                    f.write("#!/bin/sh\n%s\n" % body)
                os.chmod(os.path.join(sub, name), 0o755)
            self.app_path_prefix = sub
        elif backend == "x11":
            self.start_xvfb()
            xsel = shutil.which("xsel", path=self.env["PATH"])
            if not xsel:
                raise SystemExit("the x11 backend needs the system's xsel")
            self.copy_cmd = [xsel, "--clipboard", "--input"]
            self.paste_cmd = [xsel, "--clipboard", "--output"]
        elif backend == "wayland":
            self.start_sway()
            wl_copy = shutil.which("wl-copy", path=self.env["PATH"])
            wl_paste = shutil.which("wl-paste", path=self.env["PATH"])
            if not (wl_copy and wl_paste):
                raise SystemExit("the wayland backend needs the system's wl-clipboard")
            self.copy_cmd, self.paste_cmd = [wl_copy], [wl_paste, "--no-newline"]
        else:
            raise SystemExit("unknown backend " + backend)

    def start_xvfb(self):
        xvfb = shutil.which("Xvfb", path=self.env["PATH"])
        if not xvfb:
            raise SystemExit("the x11 backend needs Xvfb")
        r, w = os.pipe()
        p = subprocess.Popen([xvfb, "-displayfd", str(w), "-nolisten", "tcp", "-screen", "0", "320x240x24"],
                             env=self.env, pass_fds=(w,), stdout=subprocess.DEVNULL,
                             stderr=open(os.path.join(self.work, "xvfb.log"), "wb"))
        os.close(w)
        self.procs.append(p)
        num = b""
        deadline = time.time() + 20
        while time.time() < deadline and not num.endswith(b"\n"):
            ready, _, _ = select.select([r], [], [], 0.5)
            if ready:
                chunk = os.read(r, 16)
                if not chunk:
                    break
                num += chunk
        os.close(r)
        if not num.strip():
            raise SystemExit("Xvfb did not start")
        display = ":" + num.decode().strip()
        runtime = os.path.join(self.work, "run-x11")
        os.makedirs(runtime, mode=0o700)
        self.env["DISPLAY"] = display
        self.app_env = {"DISPLAY": display, "XDG_RUNTIME_DIR": runtime}
        info("Xvfb on %s" % display)

    def start_sway(self):
        sway = shutil.which("sway", path=self.env["PATH"])
        if not sway:
            raise SystemExit("the wayland backend needs sway")
        runtime = os.path.join(self.work, "run-wl")
        os.makedirs(runtime, mode=0o700)
        conf = os.path.join(self.work, "sway.conf")
        with open(conf, "w") as f:
            f.write("xwayland disable\n")
        env = dict(self.env, XDG_RUNTIME_DIR=runtime, WLR_BACKENDS="headless", WLR_LIBINPUT_NO_DEVICES="1",
                   WLR_RENDERER="pixman")
        p = subprocess.Popen([sway, "-c", conf], env=env, stdout=subprocess.DEVNULL,
                             stderr=open(os.path.join(self.work, "sway.log"), "wb"))
        self.procs.append(p)
        sock = None
        deadline = time.time() + 20
        while time.time() < deadline and sock is None and p.poll() is None:
            for n in sorted(os.listdir(runtime)):
                if n.startswith("wayland-") and not n.endswith(".lock"):
                    sock = n
            time.sleep(0.2)
        if sock is None:
            with open(os.path.join(self.work, "sway.log"), "rb") as f:
                sys.stdout.write(f.read()[-3000:].decode("utf-8", "replace"))
            raise SystemExit("sway did not start")
        time.sleep(1)
        self.env.update(XDG_RUNTIME_DIR=runtime, WAYLAND_DISPLAY=sock)
        self.app_env = {"WAYLAND_DISPLAY": sock, "XDG_RUNTIME_DIR": runtime}
        info("headless sway, WAYLAND_DISPLAY=%s" % sock)

    def set(self, data):
        if self.backend == "substitute":
            with open(self.file, "wb") as f:
                f.write(data)
            return
        subprocess.run(self.copy_cmd, input=data, env=self.env, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, check=True, timeout=20)
        time.sleep(0.3)

    def get(self):
        if self.backend == "substitute":
            try:
                with open(self.file, "rb") as f:
                    return f.read()
            except FileNotFoundError:
                return b""
        p = subprocess.run(self.paste_cmd, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                           timeout=20)
        return p.stdout if p.returncode == 0 else b""

    def stop(self):
        for p in reversed(self.procs):
            if p.poll() is None:
                p.terminate()
                try:
                    p.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    p.kill()


class Run:
    def __init__(self, a):
        self.a = a
        self.work = os.path.abspath(a.work)
        if os.path.exists(self.work) and os.listdir(self.work):
            raise SystemExit("work directory %s is not empty" % self.work)
        os.makedirs(self.work, exist_ok=True)
        self.launcher = os.path.abspath(a.launcher)
        root = os.path.dirname(os.path.dirname(os.path.realpath(self.launcher)))
        self.program = os.path.join(root, "libexec", "himitsu-bako", "himitsu-bako")
        self.tools = os.path.join(root, "libexec", "himitsu-bako", "tools")
        for d in ("home", "tmp", "decoys"):
            os.makedirs(os.path.join(self.work, d))
        self.store = os.path.join(self.work, "store")
        self.marker = os.path.join(self.work, "decoy-ran")
        for name in DECOYS:
            path = os.path.join(self.work, "decoys", name)
            with open(path, "w") as f:
                f.write('#!/bin/sh\necho "$0 $*" >> "%s"\nexit 97\n' % self.marker)
            os.chmod(path, 0o755)
        self.clip = Clipboard(a.backend, self.work)
        tag = uuid.uuid4().hex[:10]
        self.values = {
            "alpha": ("e2e-alpha-" + tag).encode(),
            "beta": ("e2e-beta-" + tag).encode(),
            "gamma": ("e2e-ひみつ-ü-✓-" + tag).encode(),
        }
        self.canaries = [v for v in self.values.values()]

    def env(self, path=True):
        e = {
            "HOME": os.path.join(self.work, "home"),
            "TMPDIR": os.path.join(self.work, "tmp"),
            "SECRET_STORE_DIR": self.store,
            "TERM": "xterm-256color",
            "LANG": "C.UTF-8",
        }
        if self.a.os == "macos":
            e.pop("LANG")
        e.update(self.clip.app_env)
        if path:
            dirs = [os.path.join(self.work, "decoys")]
            if self.a.backend == "substitute":
                dirs.insert(0, self.clip.app_path_prefix)
            e["PATH"] = ":".join(dirs + ["/usr/bin", "/bin"])
        return e

    def hb(self, args, stdin=b"", path=True, timeout=60):
        # Into files, not pipes: xclip and wl-copy stay behind as the clipboard's owner and keep the
        # command's output open, so a pipe would not end when the command does.
        with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
            p = subprocess.run([self.launcher] + args, input=stdin, env=self.env(path), stdout=out, stderr=err,
                               timeout=timeout, cwd=self.work)
            texts = []
            for f in (out, err):
                f.seek(0)
                texts.append(f.read().decode("utf-8", "replace"))
        return p.returncode, texts[0], texts[1]

    def hb_pty(self, args, steps, timeout=60):
        """Run on a pseudo-terminal, as a user at a terminal would: from a shell with job control, which
        leads the session and gives the command a process group of its own. (Were the command the
        session's leader, its end would hang up on xclip, which stays behind in its group.)

        steps: ("fzf", query, n): once fzf shows all n names (its counter n/n), type the query a key
        at a time, wait until fzf has narrowed the list to one name (1/n), press Enter;
        ("line", prompt, text): once the prompt is shown, type the text and Enter.
        Returns (exit status or None, the screen text without escape sequences, steps not done)."""
        pid, fd = pty.fork()
        if pid == 0:
            try:
                os.chdir(self.work)
                shell = ["/bin/bash", "-c", 'set -m; "$@"; exit $?', "bash"]
                os.execve(shell[0], shell + [self.launcher] + args, self.env())
            finally:
                os._exit(127)
        fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 100, 0, 0))
        out = b""
        deadline = time.time() + timeout
        pending = list(steps)
        mark = 0      # screen text before this offset belongs to earlier steps
        phase = "wait"
        code = None
        # Until the command ends, not until the terminal closes: on Linux the clipboard's owner stays
        # behind and may keep the terminal open. What the command wrote before it ended is still read.
        while time.time() < deadline:
            if code is None:
                done, status = os.waitpid(pid, os.WNOHANG)
                if done:
                    code = os.waitstatus_to_exitcode(status)
            r, _, _ = select.select([fd], [], [], 0.1)
            if not r and code is not None:
                break
            if r:
                try:
                    chunk = os.read(fd, 65536)
                except OSError:
                    chunk = b""
                if not chunk:
                    if code is not None:
                        break
                    time.sleep(0.05)
                    continue
                out += chunk
            if not pending:
                continue
            kind, a, b = pending[0]
            seen = ANSI.sub(b"", out[mark:])
            if kind == "line":
                if a.encode() in seen:
                    time.sleep(0.2)
                    os.write(fd, b.encode() + b"\r")
                    pending.pop(0)
                    mark = len(out)
            elif phase == "wait" and ("%d/%d" % (b, b)).encode() in seen:
                for ch in a.encode():
                    os.write(fd, bytes([ch]))
                    time.sleep(0.1)
                phase, mark = "typed", len(out)
            elif phase == "typed" and ("1/%d" % b).encode() in seen:
                time.sleep(0.2)
                os.write(fd, b"\r")
                pending.pop(0)
                phase, mark = "wait", len(out)
        if code is None:
            os.kill(pid, signal.SIGKILL)
            os.waitpid(pid, 0)
        os.close(fd)
        return code, ANSI.sub(b"", out).decode("utf-8", "replace"), pending

    def cleaners(self):
        p = subprocess.run(["ps", "-A", "-o", "pid=,ppid=,args="], stdout=subprocess.PIPE, text=True,
                           env={"PATH": "/usr/bin:/bin"})
        found = {}
        for ln in p.stdout.splitlines():
            parts = ln.split(None, 2)
            if len(parts) == 3 and parts[2].endswith(" " + CLEANER_ARG):
                found[int(parts[0])] = (int(parts[1]), parts[2])
        return found

    def wait_gone(self, pids, seconds):
        deadline = time.time() + seconds
        while time.time() < deadline:
            if not (set(pids) & set(self.cleaners())):
                return True
            time.sleep(0.25)
        return False

    # ------------------------------------------------------------ workflows

    def save(self, name, first=False, path=True):
        self.clip.set(self.values[name])
        rc, out, err = self.hb(["-s"], stdin=(name + "\n").encode(), path=path)
        text = out + err
        ok = rc == 0 and ('Saved "%s".' % name) in text
        if first:
            ok = ok and "Creating local age identity at " in text
        elif os.listdir(os.path.join(self.store, "secrets")) == []:
            ok = False
        return check(ok, "save %s%s" % (name, " (PATH unset)" if not path else ""), repr((rc, text.strip()[-200:])))

    def reveal(self, name, timeout=0, path=True):
        rc, out, err = self.hb(["--timeout=%d" % timeout, name], path=path)
        got = self.clip.get()
        return check(rc == 0 and got == self.values[name],
                     "reveal %s by name%s: the clipboard holds its value" % (name, " (PATH unset)" if not path else ""),
                     repr((rc, (out + err).strip()[-200:], got[:60])))

    def refused_first_saves(self, ident):
        """A new store on macOS, up to the question that nobody answers; then an identity.txt as older versions make it."""
        def nothing_made(what, rc, text, words):
            left = sorted(n for n in os.listdir(self.store) if n != "secrets") + os.listdir(os.path.join(self.store, "secrets"))
            check(rc == 1 and words in text and not left, what, repr((rc, text.strip()[-200:], left)))
        self.clip.set(self.values["alpha"])
        rc, out, err = self.hb(["-s"], stdin=b"skip\nalpha\n")
        nothing_made("a first save without a terminal is refused, whatever the pipe holds", rc, out + err, "this needs a terminal")
        code, text, pending = self.hb_pty(["-s"], [("line", "or skip to go on without one: ", "")])
        nothing_made("a first save ends at the unanswered question about the backup", code, text if not pending else "", 'neither "backup" nor "skip" was answered')
        p = subprocess.run([os.path.join(self.tools, "age-keygen"), "-o", ident], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, env={"PATH": "/usr/bin:/bin"})
        check(p.returncode == 0 and os.stat(ident).st_mode & 0o777 == 0o600, "the bundled age-keygen makes an identity.txt", p.stderr.decode("utf-8", "replace")[:100])

    def run_all(self):
        a = self.a
        print("== versions", flush=True)
        rc, out, err = self.hb(["--version"])
        check(rc == 0 and out.strip() == "himitsu-bako %s" % a.version, "--version through the launcher", out.strip())

        print("== save", flush=True)
        ident = os.path.join(self.store, "identity.txt")
        with open(self.program, "rb") as f:
            protects = b"/LocalAuthentication.framework/" in f.read()
        if protects:
            self.refused_first_saves(ident)
        self.save("alpha", first=not protects)
        with open(ident, "rb") as f:
            id_text = f.read()
        check(b"AGE-SECRET-KEY-1" in id_text, "identity.txt holds an age identity (made by the bundled age-keygen)")
        with open(os.path.join(self.store, "recipient.txt"), "rb") as f:
            check(f.read().startswith(b"age1"), "recipient.txt holds the age recipient")
        records = sorted(os.listdir(os.path.join(self.store, "secrets")))
        check(len(records) == 1 and records[0].endswith(".age"), "one record in secrets/", " ".join(records))
        rec = os.path.join(self.store, "secrets", records[0])
        with open(rec, "rb") as f:
            check(f.read().startswith(b"age-encryption.org/v1\n"), "the record is age ciphertext")
        p = subprocess.run([os.path.join(self.tools, "age"), "-d", "-i", ident, rec], stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, env={"PATH": "/usr/bin:/bin"})
        check(p.returncode == 0 and self.values["alpha"] in p.stdout, "the bundled age decrypts the record to the value")
        self.save("beta")
        self.save("gamma")

        print("== reveal", flush=True)
        self.reveal("alpha")
        self.reveal("gamma")
        self.clip.set(b"before-fzf")
        code, text, pending = self.hb_pty(["--timeout=0"], [("fzf", "beta", 3)])
        got = self.clip.get()
        check(code == 0 and not pending and got == self.values["beta"],
              "reveal through the bundled fzf (typed 'beta', Enter)", repr((code, pending, text.strip()[-200:], got[:60])))

        print("== cleaner", flush=True)
        before = set(self.cleaners())
        rc, out, err = self.hb(["--timeout=3", "alpha"])
        t0 = time.time()
        check(rc == 0 and "Clipboard will be cleared in 3s." in out + err, "reveal with --timeout=3",
              repr((rc, (out + err).strip())))
        check(self.clip.get() == self.values["alpha"], "the clipboard holds the value right after")
        mine = {pid: v for pid, v in self.cleaners().items() if pid not in before}
        check(len(mine) == 1, "one detached cleaner process outlives the command", repr(mine))
        for pid, (ppid, args) in mine.items():
            exe = args[: -len(CLEANER_ARG) - 1]
            check(os.path.realpath(exe) == os.path.realpath(self.program),
                  "the cleaner is the bundled program itself", exe)
            if a.os == "linux":
                try:
                    with open("/proc/%d/environ" % pid, "rb") as f:
                        envs = dict(x.split(b"=", 1) for x in f.read().split(b"\0") if b"=" in x)
                    path0 = envs.get(b"PATH", b"").split(b":")[0].decode()
                    check(os.path.realpath(path0) == os.path.realpath(self.tools),
                          "the cleaner's PATH starts with the bundled tools", path0)
                    with open("/proc/%d/stat" % pid) as f:
                        fields = f.read().rsplit(")", 1)[1].split()
                    check(int(fields[3]) == pid, "the cleaner leads a session of its own", "session %s" % fields[3])
                except OSError as e:
                    check(False, "the cleaner's environment is readable", str(e))
        cleared = False
        while time.time() - t0 < 3 + 12:
            if self.clip.get() == b"":
                cleared = True
                break
            time.sleep(0.25)
        elapsed = time.time() - t0
        check(cleared and elapsed >= 2.9, "the cleaner cleared the clipboard after the delay",
              "%.1f s after the reveal" % elapsed)
        check(self.wait_gone(list(mine), 10), "the cleaner ended")

        before = set(self.cleaners())
        rc, out, err = self.hb(["--timeout=3", "alpha"])
        check(rc == 0, "reveal with --timeout=3 again")
        other = ("mine-" + uuid.uuid4().hex[:8]).encode()
        self.clip.set(other)
        mine = [pid for pid in self.cleaners() if pid not in before]
        check(self.wait_gone(mine, 3 + 12), "that cleaner ended")
        check(self.clip.get() == other, "a clipboard changed meanwhile is kept", repr(self.clip.get()[:40]))

        print("== rename and delete", flush=True)
        code, text, pending = self.hb_pty(["-r"], [("fzf", "beta", 3), ("line", "New secret name: ", "delta")])
        check(code == 0 and not pending and 'Renamed "beta" to "delta".' in text, "rename beta to delta through fzf",
              repr((code, pending, text.strip()[-200:])))
        self.values["delta"] = self.values["beta"]
        self.reveal("delta")
        rc, out, err = self.hb(["--timeout=0", "beta"])
        check(rc == 1 and 'secret "beta" was not found' in err, "beta is gone", repr((rc, err.strip())))
        code, text, pending = self.hb_pty(["-d"], [("fzf", "delta", 3)])
        check(code == 0 and not pending and 'Deleted "delta".' in text, "delete delta through fzf",
              repr((code, pending, text.strip()[-200:])))
        rc, out, err = self.hb(["--timeout=0", "delta"])
        check(rc == 1 and 'secret "delta" was not found' in err, "delta is gone", repr((rc, err.strip())))

        print("== PATH unset", flush=True)
        if a.backend == "substitute":
            info("skipped: the substitute clipboard is only reachable through PATH")
        else:
            self.reveal("alpha", path=False)
            self.values["epsilon"] = ("e2e-epsilon-" + uuid.uuid4().hex[:8]).encode()
            self.canaries.append(self.values["epsilon"])
            if self.save("epsilon", path=False):
                self.reveal("epsilon", path=False)

        print("== leftovers", flush=True)
        self.clip.set(b"")
        hits = []
        for dirpath, _, filenames in os.walk(self.work):
            for n in filenames:
                full = os.path.join(dirpath, n)
                if not os.path.isfile(full) or os.path.islink(full) or n == "substitute-clipboard":
                    continue
                try:
                    with open(full, "rb") as f:
                        data = f.read()
                except OSError:
                    continue
                hits += [os.path.relpath(full, self.work) for c in self.canaries if c in data]
        check(not hits, "no file holds a secret value in plain text", " ".join(sorted(set(hits))))
        ran = open(self.marker).read() if os.path.exists(self.marker) else ""
        check(not ran, "no decoy ran: the bundled tools came first", ran.strip())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--launcher", required=True)
    ap.add_argument("--os", required=True, choices=("macos", "linux"))
    ap.add_argument("--backend", required=True, choices=("macos", "x11", "wayland", "substitute"))
    ap.add_argument("--version", required=True)
    ap.add_argument("--work", required=True)
    a = ap.parse_args()
    refused = refusal(a.backend, os.environ)
    if refused:
        raise SystemExit("e2e: refused: " + refused)
    print("e2e: %s, backend %s" % (a.launcher, a.backend), flush=True)
    r = Run(a)
    try:
        r.run_all()
    finally:
        r.clip.stop()
    print("e2e (%s): %d failed" % (a.backend, len(failures)), flush=True)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
