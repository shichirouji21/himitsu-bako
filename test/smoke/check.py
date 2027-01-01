"""The smoke checklist (docs/smoke-checklist.md) as its reader runs it, with substitutes.

  python3 -I -B test/smoke/check.py --binary BIN --shell zsh=PATH --shell bash=PATH
      --variants macos,wayland,x11 --tools DIR [--tools DIR ...] --age-dir A --fzf-dir F --work DIR
      [--transcripts DIR] [--class-i] [--control mismatch|as-built]

Every session's output (the main window, step 8's second window, the clean-up sessions, a refused
session) is kept as a transcript, one file per session, under --transcripts (default: the work
directory).

Each block is taken from the document itself and pasted whole into an interactive shell on a
pseudo-terminal this check made (as a bracketed paste when the shell asks for one), after the
clipboard has been set to the block's text, as copying it from the document does; then Enter. Where
a step says to pick a name, the name is typed into the real (pinned) fzf; at the rename prompt the
new name is typed. A variant is the setup's choice of clipboard tools (macOS, Wayland, X11): its
substitutes carry that system's tool names, so the binary picks the same family by its own rules.

Class S, or class I with --class-i (SAFE-9 first). The environment is built from nothing. PATH is one
directory this check made, holding: the variant's clipboard substitutes over a clipboard file; the
pinned age, age-keygen and fzf; the utilities the blocks use, each linked by name from a --tools
directory. The binary under test is reached as ./result/bin/himitsu-bako from the directory the
shell starts in, as the setup expects. HOME, TMPDIR, XDG_RUNTIME_DIR and the shells' start-up
directory are inside the work directory, and no start-up file of the user is read.

The tripwire (SAFE-4 where the binary is started): the first line typed into every session, with
builtins only, before any external command and any line of the checklist, prints the working
directory, PATH, HOME, XDG_CONFIG_HOME, XDG_RUNTIME_DIR, TMPDIR, SECRET_STORE_DIR, DISPLAY and
WAYLAND_DISPLAY, and the shell's own lookup (bash `type -P`, zsh `whence -p`) of every clipboard tool
name, fzf, age, age-keygen, himitsu-bako and every utility the checklist calls. Each must be what
this check built: the variables exactly (the display ones unset), each name in this check's own
directory or not found. Any difference: nothing more is typed, the window is closed, and the check
fails with the difference. A shell whose start-up files change the environment it was given (the
nixpkgs zsh on NixOS sources /etc/set-environment) is refused there. A second guard, also builtins
only, is typed right after the setup block and before the tools block and step 1: the setup's
HB_SMOKE_DIR and SECRET_STORE_DIR must lie inside the run's TMPDIR (BSD mktemp without a template
ignores TMPDIR), or nothing more is typed, the window is closed and the check fails. The one run of
the binary before that guard is the setup's `--version`, which prints the version line before any
store location is resolved (C1's precedence) and so opens no store path. --control runs a guard
alone: "mismatch" the tripwire with a planted wrong PATH expectation, "as-built" the tripwire with the
expectation as built, "old-setup" the setup block of an older checklist (--old-doc, taken from the
repository's history) followed by the second guard, which must refuse where that block's bare
`mktemp -d` leaves TMPDIR (macOS) and is reported "not applicable" where it follows TMPDIR (GNU); in
no case is a step of the checklist typed. What that old block itself creates outside the run's root
(one empty directory and its stamp file) is removed again, and nothing else. Every process the run causes carries a marker in its
environment and is accounted for at the end.

Asserted: every expected line of every step, as the lines just before the step's own last line. After
fzf, a line may begin with what fzf left on the terminal (this check does not emulate cursor movement):
there the expected text must end the line.
Beyond the steps: step 8's second window is a second terminal that is closed after the reveal;
step 11 ends with a FIFO and a socket in TMPDIR, and lists a planted file that holds a made-up value
(its control); the clean-up with its variable unset, and with it empty, removes nothing and says so.
"""

import argparse
import fcntl
import os
import pty
import re
import select
import shlex
import signal
import socket
import struct
import sys
import termios
import time
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(ROOT, "test", "harness"))
from hbh import procs, sandbox  # noqa: E402

DOC = os.path.join(ROOT, "docs", "smoke-checklist.md")
CLIPBOARD_TOOLS = ("pbcopy", "pbpaste", "wl-copy", "wl-paste", "xclip", "xsel")
UTILS = ("mktemp", "mkdir", "touch", "grep", "ls", "sleep", "find", "rm", "cat")
FENCE = re.compile(r"^( *)```bash ([a-z0-9-]+)\n(.*?)^\1```", re.M | re.S)
ANSI = re.compile(rb"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[()][A-Za-z0-9]|\x1b[=>78DEHMc]")
NOT_SET = "HB_SMOKE_DIR: is not set in this terminal: nothing was removed"
TRIP_VARS = ("PATH", "HOME", "XDG_CONFIG_HOME", "XDG_RUNTIME_DIR", "TMPDIR", "SECRET_STORE_DIR", "DISPLAY",
             "WAYLAND_DISPLAY")

# Clipboard substitutes, as bash bodies: COPY reads stdin into the clipboard file, PASTE prints it.
COPY, PASTE = "copy", "paste"
XCLIP = "xclip"
VARIANTS = {
    "macos": ("tools-macos", "tools: pbcopy and pbpaste", {"pbcopy": COPY, "pbpaste": PASTE}),
    "wayland": ("tools-wayland", "tools: wl-copy and wl-paste", {"wl-copy": COPY, "wl-paste": PASTE}),
    "x11": ("tools-x11", "tools: xclip", {"xclip": XCLIP}),
}

# The step's own last line, and the lines that must come just before it (regular expressions).
EXPECT = {
    "setup": ("OK: testing himitsu-bako 2.0.3", []),
    "store-macos": ("store: with an identity.txt", []),
    "step-1": ("step 1 done", [r"Creating local age identity at .*/store/identity\.txt", r'Secret name: Saved "alpha"\.',
                               r"identity\.txt", r"recipient\.txt", r"secrets"]),
    "step-2": ("step 2 done", [r'Secret name: Saved "beta"\.', r'Secret name: Saved "gamma"\.']),
    "step-3": ("step 3 done", [r"smoke-alpha-1"]),
    "step-4": ("step 4 done", [r"ひみつ-ü-✓"]),
    "step-5": ("step 5 done", [r"smoke-beta-2"]),
    "step-6": ("step 6 done", [r"Clipboard will be cleared in 5s\.", r"smoke-alpha-1", r""]),
    "step-7": ("step 7 done", [r"Clipboard will be cleared in 5s\.", r"mine"]),
    "step-8": ("step 8 done", [r""]),
    "step-9-rename": ("step 9 renamed", [r'Renamed "beta" to "delta"\.']),
    "step-9-check": ("step 9 done", [r"smoke-beta-2", r'Error: secret "beta" was not found']),
    "step-10": ("step 10 done", [r'Deleted "delta"\.', r'Error: secret "delta" was not found']),
    "step-11": ("step 11 done", [r"step 11 list:"]),
    "cleanup": ("removed the smoke directory", []),
}
for _block, _last, _ in VARIANTS.values():
    EXPECT[_block] = (_last, [])


def blocks(doc=DOC):
    out = {}
    for m in FENCE.finditer(open(doc, encoding="utf-8").read()):
        indent, name, body = m.group(1), m.group(2), m.group(3)
        out[name] = "\n".join(l[len(indent):] if l.startswith(indent) else l for l in body.split("\n")).rstrip("\n")
    return out


def lines(raw: bytes) -> list[str]:
    """What a reader sees, line by line: escape sequences dropped, each line as last drawn."""
    text = ANSI.sub(b"", raw).replace(b"\x00", b"")
    out = []
    for line in text.split(b"\n"):
        line = line.rstrip(b"\r")
        if b"\r" in line:
            line = line.rsplit(b"\r", 1)[1]
        out.append(line.decode("utf-8", "replace").rstrip())
    return out


class Term:
    """An interactive shell on a pseudo-terminal: the reader's terminal window."""

    def __init__(self, argv, env, cwd, save_to=None):
        self.save_to = save_to
        pid, fd = pty.fork()
        if pid == 0:
            try:
                fcntl.ioctl(0, termios.TIOCSWINSZ, struct.pack("HHHH", 40, 200, 0, 0))
                os.chdir(cwd)
                os.execve(argv[0], argv, env)
            finally:
                os._exit(127)
        self.pid, self.fd, self.buf, self.closed = pid, fd, bytearray(), False
        self.settle(1.0, 10)

    def pump(self, timeout):
        if self.closed:
            return False
        r, _, _ = select.select([self.fd], [], [], timeout)
        if not r:
            return False
        try:
            data = os.read(self.fd, 65536)
        except OSError:
            data = b""
        if not data:
            self.closed = True
            return False
        self.buf += data
        return True

    def settle(self, quiet, limit):
        """Read until nothing has come for `quiet` seconds (the prompt is drawn)."""
        end = time.monotonic() + limit
        while time.monotonic() < end and self.pump(quiet):
            pass

    def send(self, data: bytes):
        os.write(self.fd, data)

    def paste(self, text: str):
        data = text.encode("utf-8")
        if b"\x1b[?2004h" in self.buf:
            self.send(b"\x1b[200~" + data + b"\x1b[201~")
        else:
            self.send(data.replace(b"\n", b"\r"))
        time.sleep(0.2)
        self.send(b"\r")

    def wait(self, pattern: bytes, start: int, timeout: float) -> bool:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if re.search(pattern, bytes(self.buf[start:])):
                return True
            self.pump(0.2)
        return re.search(pattern, bytes(self.buf[start:])) is not None

    def wait_line(self, regex: str, start: int, timeout: float):
        end = time.monotonic() + timeout
        while True:
            ls = lines(bytes(self.buf[start:]))
            hits = [i for i, l in enumerate(ls) if re.fullmatch(regex, l)]
            if hits or time.monotonic() > end:
                return ls, (hits[-1] if hits else None)
            self.pump(0.2)

    def close(self):
        """Close the window: the terminal hangs up on the shell. Its transcript is kept."""
        if self.save_to:
            with open(self.save_to, "w", encoding="utf-8") as f:
                f.write("\n".join(lines(bytes(self.buf))) + "\n")
            self.save_to = None
        if not self.closed:
            os.close(self.fd)
            self.closed = True
        end = time.monotonic() + 10
        while time.monotonic() < end:
            try:
                done, _ = os.waitpid(self.pid, os.WNOHANG)
            except ChildProcessError:  # already reaped by an earlier close
                return True
            if done:
                return True
            time.sleep(0.1)
        return False


class Refused(Exception):
    pass


class Run:
    def __init__(self, a, shell_name, shell_path, bash_path, variant):
        self.a, self.name, self.shell, self.variant = a, shell_name, shell_path, variant
        self.label = "%s/%s" % (shell_name, variant)
        # The product on macOS: a first save there asks on the terminal, and then macOS asks.
        with open(a.binary, "rb") as f:
            self.protects = b"/LocalAuthentication.framework/" in f.read()
        self.fails = []
        self.work = os.path.join(os.path.abspath(a.work), "%s-%s-%d" % (shell_name, variant, os.getpid()))
        for d in ("bin", "home", "tmp", "run", "zdot", "checkout/result/bin", "canary"):
            os.makedirs(os.path.join(self.work, d), exist_ok=True)
        os.chmod(os.path.join(self.work, "run"), 0o700)
        self.bin = os.path.join(self.work, "bin")
        self.clip = os.path.join(self.work, "clipboard")
        self.marker = "HB_SMOKE_RUN=%s" % uuid.uuid4().hex
        self.transcripts = os.path.abspath(a.transcripts or self.work)
        os.makedirs(self.transcripts, exist_ok=True)
        self.sessions = 0
        self.guard_seen = {}
        self.make_bin(bash_path)
        self.env = {
            "PATH": self.bin, "HOME": os.path.join(self.work, "home"), "TMPDIR": os.path.join(self.work, "tmp"),
            "XDG_RUNTIME_DIR": os.path.join(self.work, "run"), "ZDOTDIR": os.path.join(self.work, "zdot"),
            "TERM": "xterm", "LANG": "en_US.UTF-8" if sys.platform == "darwin" else "C.UTF-8",
            self.marker.split("=")[0]: self.marker.split("=")[1],
        }
        self.cwd = os.path.join(self.work, "checkout")

    def make_bin(self, bash):
        q = shlex.quote
        cat = self.find_util("cat")
        bodies = {
            COPY: "exec %s > %s\n" % (q(cat), q(self.clip)),
            PASTE: "if test -f %s; then exec %s %s; fi\nexit 0\n" % (q(self.clip), q(cat), q(self.clip)),
            XCLIP: ('case " $* " in\n  *" -out "*|*" -o "*) if test -f %s; then exec %s %s; fi; exit 0 ;;\n'
                    '  *) exec %s > %s ;;\nesac\n') % (q(self.clip), q(cat), q(self.clip), q(cat), q(self.clip)),
        }
        tools = VARIANTS[self.variant][2]
        for n, kind in tools.items():
            with open(os.path.join(self.bin, n), "w") as f:
                f.write("#!%s\n%s" % (bash, bodies[kind]))
            os.chmod(os.path.join(self.bin, n), 0o755)
        for n in UTILS:
            os.symlink(self.find_util(n), os.path.join(self.bin, n))
        for d, names in ((self.a.age_dir, ("age", "age-keygen")), (self.a.fzf_dir, ("fzf",))):
            for n in names:
                os.symlink(os.path.join(d, n), os.path.join(self.bin, n))
        os.symlink(os.path.abspath(self.a.binary), os.path.join(self.work, "checkout/result/bin/himitsu-bako"))
        # SAFE-4 for this run: PATH is this one directory; a clipboard tool name is the variant's substitute or absent.
        for n in os.listdir(self.bin):
            p = os.path.join(self.bin, n)
            if n in CLIPBOARD_TOOLS and (n not in tools or os.path.islink(p)):
                raise Refused("%s is on PATH and is not this variant's substitute" % p)
            if os.path.basename(os.path.realpath(p)) in CLIPBOARD_TOOLS and n not in tools:
                raise Refused("%s leads to a clipboard tool" % p)

    def find_util(self, name):
        for d in self.a.tools:
            p = os.path.join(d, name)
            if os.path.isfile(p) and os.access(p, os.X_OK) and name not in CLIPBOARD_TOOLS:
                return p
        raise SystemExit("no %s in %s" % (name, self.a.tools))

    def flags(self):
        return ["-f"] if self.name == "zsh" else ["--noprofile", "--norc"]

    def tripwire_line(self) -> str:
        """Builtins only: printf, and the shell's own path lookup."""
        look = "type -P" if self.name == "bash" else "whence -p"
        parts = ["printf 'hb-trip-pwd=%s\\n' \"$PWD\""]
        for v in TRIP_VARS:
            parts.append("printf 'hb-trip-var %%s=%%s%%s\\n' %s \"${%s+set:}\" \"${%s-}\"" % (v, v, v))
        for n in self.trip_names():
            parts.append("printf 'hb-trip-which %s='; %s %s; printf '\\n'" % (n, look, n))
        parts.append("printf 'hb-trip-end\\n'")
        return "; ".join(parts)

    def trip_names(self):
        return list(CLIPBOARD_TOOLS) + ["fzf", "age", "age-keygen", "himitsu-bako"] + [u for u in UTILS if u != "cat"]

    def trip_expected(self, cwd, plant=False):
        tools = VARIANTS[self.variant][2]
        exp = {"pwd": os.path.realpath(cwd)}
        built = {"PATH": self.bin, "HOME": self.env["HOME"], "XDG_RUNTIME_DIR": self.env["XDG_RUNTIME_DIR"],
                 "TMPDIR": self.env["TMPDIR"]}
        if plant:
            built["PATH"] = self.bin + ":/planted-mismatch"
        for v in TRIP_VARS:
            exp["var " + v] = ("set:" + built[v]) if v in built else ""
        for n in self.trip_names():
            here = n in tools or n in ("fzf", "age", "age-keygen") or n in UTILS
            exp["which " + n] = os.path.join(self.bin, n) if here else ""
        return exp

    def tripwire(self, t, cwd, plant=False):
        """Run in the session that will receive the paste, before anything else; None or the differences."""
        start = len(t.buf)
        t.paste(self.tripwire_line())
        ls, i = t.wait_line(r"hb-trip-end", start, 20)
        if i is None:
            return ["the tripwire did not finish: %r" % ls[-4:]]
        got = {}
        for l in ls[:i]:
            m = re.fullmatch(r"hb-trip-(pwd)=(.*)|hb-trip-(var|which) (\S+?)=(.*)", l)
            if m and m.group(1):
                got["pwd"] = os.path.realpath(m.group(2))
            elif m:
                got["%s %s" % (m.group(3), m.group(4))] = m.group(5)
        exp = self.trip_expected(cwd, plant)
        diffs = ["%s: %r, built %r" % (k, got.get(k), v) for k, v in exp.items() if got.get(k) != v]
        return diffs or None

    def session_file(self, role):
        self.sessions += 1
        return os.path.join(self.transcripts, "%s-%s-%02d-%s.txt" % (self.name, self.variant, self.sessions, role))

    def term(self, cwd=None, plant=False, role="window"):
        cwd = cwd or self.cwd
        t = Term([self.shell] + self.flags() + ["-i"], self.env, cwd, save_to=self.session_file(role))
        diffs = self.tripwire(t, cwd, plant)
        if diffs:
            t.close()
            raise Refused("the %s session differs from what this check built; nothing was typed after the "
                          "tripwire: %s" % (self.name, "; ".join(diffs)))
        t.settle(0.5, 5)
        return t

    def fail(self, step, msg):
        self.fails.append("%s %s: %s" % (self.label, step, msg))
        print("FAIL %-13s %-14s %s" % (self.label, step, msg))

    def ok(self, step, msg=""):
        print("ok   %-13s %-14s %s" % (self.label, step, msg))

    def set_clipboard(self, text: str):
        with open(self.clip, "w", encoding="utf-8") as f:
            f.write(text)

    def step(self, t, name, block, timeout=60, interact=None, skip=0):
        """Copy the block (the clipboard holds it), paste it whole, press Enter, check the lines (without the first `skip`)."""
        last, before = EXPECT[name]
        before = before[skip:]
        if interact is not None:
            before = [r".*?" + r if r else r for r in before]
        self.set_clipboard(block)
        start = len(t.buf)
        t.paste(block)
        if interact:
            interact(t, start)
        ls, i = t.wait_line(re.escape(last), start, timeout)
        if i is None:
            self.fail(name, "no line %r within %d s; last lines: %r" % (last, timeout, ls[-6:]))
            return ls, None
        got = ls[max(0, i - len(before)):i]
        if len(got) != len(before) or not all(re.fullmatch(r, l) for r, l in zip(before, got)):
            self.fail(name, "lines before %r: %r, expected %r" % (last, got, before))
        else:
            self.ok(name, " | ".join(got + [last]))
        t.settle(0.5, 5)
        return ls, i

    def pick(self, word: bytes, then: bytes = b""):
        def interact(t, start):
            if not t.wait(rb"3/3", start, 20):
                return
            t.send(word)
            if t.wait(rb"1/3", start, 10):
                t.send(b"\r")
            if then and t.wait(rb"New secret name: ", start, 10):
                t.send(then)
        return interact

    def main_run(self, b):
        t = self.term(role="main")
        try:
            self.steps(t, b)
        finally:
            t.close()  # also when a step raises: the transcript is kept

    def store_guard(self, t):
        """After the setup, before step 1: the store the setup chose lies inside the run's TMPDIR."""
        start = len(t.buf)
        t.paste("printf 'hb-guard %s=%s\\n' HB_SMOKE_DIR \"${HB_SMOKE_DIR-}\" SECRET_STORE_DIR \"${SECRET_STORE_DIR-}\"; "
                "printf 'hb-guard-end\\n'")
        ls, i = t.wait_line(r"hb-guard-end", start, 20)
        got = dict(re.fullmatch(r"hb-guard (\w+)=(.*)", l).groups() for l in (ls[:i] if i is not None else [])
                   if re.fullmatch(r"hb-guard (\w+)=(.*)", l))
        self.guard_seen = got
        root = os.path.realpath(self.env["TMPDIR"]) + os.sep
        bad = ["%s=%r" % (k, got.get(k)) for k in ("HB_SMOKE_DIR", "SECRET_STORE_DIR")
               if not got.get(k) or not os.path.realpath(got[k]).startswith(root)]
        if bad:
            raise Refused("the setup chose a store outside the run's TMPDIR %s; nothing was typed after the "
                          "setup: %s" % (root, ", ".join(bad)))
        t.settle(0.5, 5)

    def undo_old_setup(self):
        """Remove what an old setup block made outside the run's root: its directory, if it holds
        nothing but the stamp file `started`. Anything else is left and reported."""
        d = self.guard_seen.get("HB_SMOKE_DIR", "")
        root = os.path.realpath(self.env["TMPDIR"]) + os.sep
        if not d or os.path.realpath(d).startswith(root) or not os.path.isdir(d):
            return "nothing (%r)" % d
        entries = os.listdir(d)
        if entries not in ([], ["started"]):
            return "nothing: %s holds %r" % (d, entries)
        if entries:
            os.remove(os.path.join(d, "started"))
        os.rmdir(d)
        return "%s and its stamp file" % d

    def steps(self, t, b):
        self.step(t, "setup", b["setup"])
        self.store_guard(t)
        self.step(t, VARIANTS[self.variant][0], b[VARIANTS[self.variant][0]])
        if self.protects:
            self.step(t, "store-macos", b["store-macos"])
        # Where the store has its identity already, step 1 creates none.
        self.step(t, "step-1", b["step-1"], skip=1 if self.protects else 0)
        for n in ("step-2", "step-3", "step-4"):
            self.step(t, n, b[n])
        self.step(t, "step-5", b["step-5"], interact=self.pick(b"beta"))
        self.step(t, "step-6", b["step-6"])
        self.step(t, "step-7", b["step-7"])
        self.step8(t, b["step-8"])
        self.step(t, "step-9-rename", b["step-9-rename"], interact=self.pick(b"beta", b"delta\r"))
        self.step(t, "step-9-check", b["step-9-check"])
        self.step(t, "step-10", b["step-10"], interact=self.pick(b"delta"))
        self.step11(t, b["step-11"])
        smoke = self.smoke_dirs()
        self.step(t, "cleanup", b["cleanup"])
        if not smoke:
            self.fail("cleanup", "no smoke directory was found to check")
        elif any(os.path.exists(d) for d in smoke):
            self.fail("cleanup", "the smoke directory is still there: %r" % smoke)
        else:
            self.ok("cleanup", "the setup's directory is gone")

    def smoke_dirs(self):
        tmp = self.env["TMPDIR"]
        return [os.path.join(tmp, d) for d in os.listdir(tmp) if os.path.isdir(os.path.join(tmp, d, "store"))]

    def step8(self, t, block):
        """The printed line goes to a second window, which is closed after the reveal."""
        def interact(t1, start):
            ls, i = t1.wait_line(r"SECRET_STORE_DIR=\S+ \S+ --timeout=10 beta", start, 20)
            if i is None:
                self.fail("step-8", "no command line printed")
                return
            line = ls[i]
            self.set_clipboard(line)  # the reader copies the printed line
            t2 = self.term(role="step8-second-window")
            try:
                s2 = len(t2.buf)
                t2.paste(line)
                _, j = t2.wait_line(r"Clipboard will be cleared in 10s\.", s2, 20)
                if j is None:
                    self.fail("step-8", "the second window did not reveal: %r" % lines(bytes(t2.buf[s2:]))[-4:])
            finally:
                closed = t2.close()
            if not closed:
                self.fail("step-8", "the second window's shell did not end when its terminal closed")
            elif j is not None:
                self.ok("step-8", "the second window revealed and was closed at once")
        self.step(t, "step-8", block, timeout=120, interact=interact)

    def step11(self, t, block):
        tmp = self.env["TMPDIR"]
        os.mkfifo(os.path.join(tmp, "hb-fifo"))
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        here = os.getcwd()
        os.chdir(tmp)  # bound by a relative name: a socket's path is limited to about 100 bytes
        try:
            sock.bind("hb-sock")
        finally:
            os.chdir(here)
        sock.listen(1)
        try:
            self.step(t, "step-11", block, timeout=60)
            # Its control: a plain file holding a made-up value, changed after the setup, is listed.
            leak = os.path.join(tmp, "hb-leak.txt")
            with open(leak, "w") as f:
                f.write("smoke-leak\n")
            self.set_clipboard(block)
            start = len(t.buf)
            t.paste(block)
            ls, i = t.wait_line(r"step 11 done", start, 60)
            got = ls[max(0, i - 2):i] if i is not None else ls[-3:]
            if i is not None and len(got) == 2 and got[0] == "step 11 list:" and got[1].endswith("/hb-leak.txt"):
                self.ok("step-11-ctrl", "a planted file with a made-up value is listed")
            else:
                self.fail("step-11-ctrl", "the planted file was not listed: %r" % got)
            os.remove(leak)
            t.settle(0.5, 5)
        finally:
            sock.close()

    def cleanup_unset(self, block):
        """The clean-up in a terminal without the variable, and with it empty: nothing is removed."""
        canary = os.path.join(self.work, "canary")
        with open(os.path.join(canary, "keep"), "w") as f:
            f.write("keep\n")
        for case, prefix in (("unset", None), ("empty", "HB_SMOKE_DIR=''")):
            t = self.term(cwd=canary, role="cleanup-%s" % case)
            try:
                self.cleanup_case(t, case, prefix, block, canary)
            finally:
                t.close()

    def cleanup_case(self, t, case, prefix, block, canary):
        if prefix:
            t.paste(prefix)
            t.settle(0.5, 5)
        self.set_clipboard(block)
        start = len(t.buf)
        t.paste(block)
        _, i = t.wait_line(r".*" + re.escape(NOT_SET), start, 20)
        t.settle(1.0, 5)
        ls = lines(bytes(t.buf[start:]))
        removed_said = any(l == "removed the smoke directory" for l in ls)
        kept = os.path.isfile(os.path.join(canary, "keep"))
        if i is not None and not removed_said and kept:
            self.ok("cleanup-%s" % case, "nothing removed, and it says so")
        else:
            self.fail("cleanup-%s" % case, "message %s, 'removed' said %s, canary kept %s"
                      % (i is not None, removed_said, kept))

    def account(self):
        """Every process this run caused has ended (cleaners end after their deadline)."""
        mark = self.marker.encode()
        end = time.monotonic() + 30
        left = procs.marked([mark])
        while left and time.monotonic() < end:
            time.sleep(0.5)
            left = procs.marked([mark])
        if left:
            self.fail("accounting", "still running: %r" % [(p.pid, p.argv[:2]) for p in left])
            for p in left:
                again = procs.info(p.pid)
                if again is not None and mark in again.env:
                    os.kill(p.pid, signal.SIGKILL)
        else:
            self.ok("accounting", "no process of this run is left")


def control(a, shells, variants):
    """The tripwire alone: the session starts, the builtin line runs, and the check refuses or accepts.
    Nothing else is typed in either case: no line of the checklist, so neither the binary nor any
    external command is started by this check (the session is closed right after the tripwire)."""
    out = []
    for name in ("zsh", "bash"):
        if name not in shells:
            continue
        r = Run(a, name, shells[name], shells["bash"], variants[0])
        t = Term([r.shell] + r.flags() + ["-i"], r.env, r.cwd, save_to=r.session_file("control-" + a.control))
        diffs = r.tripwire(t, r.cwd, plant=(a.control == "mismatch"))
        if a.control == "old-setup" and not diffs:
            old = blocks(a.old_doc)["setup"]
            r.set_clipboard(old)
            start = len(t.buf)
            t.paste(old)
            t.wait_line(r"(OK|STOP): .*", start, 20)
            t.settle(0.5, 5)
            try:
                r.store_guard(t)
                diffs = None
                print("%-8s %-5s not applicable: here the old setup's directory lies inside TMPDIR "
                      "(GNU mktemp follows TMPDIR)" % (a.control, name))
            except Refused as e:
                diffs = [str(e)]
                print("%-8s %-5s removed what the old setup made outside: %s" % (a.control, name, r.undo_old_setup()))
        # Typed after the tripwire: nothing, or, for old-setup, the old setup block and the store guard.
        typed_after = ("the old setup block, then the store guard" if a.control == "old-setup" and r.guard_seen
                       else "nothing")
        t.close()
        r.account()
        verdict = "refused" if diffs else "accepted"
        guard = "tripwire and store guard" if a.control == "old-setup" else "tripwire"
        print("%-8s %-5s %s %s%s" % (a.control, name, guard, verdict, (": " + "; ".join(diffs)) if diffs else ""))
        print("%-8s %-5s typed after the tripwire: %s; steps of the checklist typed: 0" % (a.control, name, typed_after))
        out.append((name, verdict, r.fails))
    bad = [n for n, v, f in out if f]
    if a.control == "mismatch":
        bad += [n for n, v, _ in out if v != "refused"]
    if a.control == "old-setup" and sys.platform == "darwin":
        bad += [n for n, v, _ in out if v != "refused"]
    print("tripwire control %s: %d shells, %d not as required" % (a.control, len(out), len(bad)))
    return 1 if bad or not out else 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--binary", required=True)
    ap.add_argument("--shell", action="append", required=True, help="NAME=PATH, NAME zsh or bash")
    ap.add_argument("--variants", default="macos", help="comma-separated: macos, wayland, x11")
    ap.add_argument("--tools", action="append", required=True)
    ap.add_argument("--age-dir", required=True)
    ap.add_argument("--fzf-dir", required=True)
    ap.add_argument("--work", required=True)
    ap.add_argument("--transcripts", help="where every session's transcript is kept (default: the work directory)")
    ap.add_argument("--class-i", action="store_true", help="isolated build: SAFE-9 first")
    ap.add_argument("--control", choices=("mismatch", "as-built", "old-setup"),
                    help="a guard alone, in each shell: the tripwire with a planted wrong PATH or as built, "
                         "or an older checklist's setup block (--old-doc) and the guard that follows it")
    ap.add_argument("--old-doc", help="an older smoke checklist, for --control old-setup")
    a = ap.parse_args()
    if a.class_i:
        sandbox.safe9_check()
    shells = dict(s.split("=", 1) for s in a.shell)
    if "bash" not in shells:
        raise SystemExit("--shell bash=PATH is needed (the substitutes are bash scripts)")
    variants = [v for v in a.variants.split(",") if v]
    unknown = [v for v in variants if v not in VARIANTS]
    if unknown:
        raise SystemExit("unknown variants: %r" % unknown)
    b = blocks()
    differ = sorted(set(EXPECT) ^ set(b))
    if differ:
        raise SystemExit("the document's blocks and this check's expectations differ: %r" % differ)
    if a.control:
        return control(a, shells, variants)
    fails, refused, runs = [], [], 0
    for name in ("zsh", "bash"):
        if name not in shells:
            continue
        for variant in variants:
            r = None
            try:
                r = Run(a, name, shells[name], shells["bash"], variant)
                runs += 1
                r.main_run(b)
                r.cleanup_unset(b["cleanup"])
            except Refused as e:
                refused.append("%s/%s: %s" % (name, variant, e))
                print("REFUSED %s/%s: %s" % (name, variant, e))
            finally:
                if r is not None:
                    r.account()
                    fails += r.fails
    print("smoke checklist: %d runs, %d refused, %d failures" % (runs, len(refused), len(fails)))
    return 1 if fails or refused or runs == 0 else 0


if __name__ == "__main__":
    sys.exit(main())
