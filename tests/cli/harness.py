"""Characterization and differential CLI suite for himitsu-bako.

Runs inside the sandbox built by run-isolated.sh. Every scenario uses a
fresh private directory with a synthetic store, synthetic secrets and
substitute clipboard/picker tools; nothing here can reach a real clipboard
or secret store. Expectations come from the Go 1.1.0 baseline's observed
behaviour; approved differences are stated per implementation and printed
as DIFF lines so they are reviewed separately from regressions.

Exit status: 0 when every check passed, 1 otherwise.
"""

import argparse
import json
import os
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
import traceback

ARGS = None
RESULTS = []  # (scenario, impl, status, detail)
SELF_DIR = os.path.dirname(os.path.abspath(__file__))


# --------------------------------------------------------------------------
# Environment

class Run:
    def __init__(self, code, out, err):
        self.code, self.out, self.err = code, out, err

    def __repr__(self):
        return f"Run(code={self.code}, out={self.out[:200]!r}, err={self.err[:400]!r})"


def tool_script(body):
    return f"#!{ARGS.python}\nimport os, sys\n{body}\n"


FAKE_CLIP_WRITER = """
envlog = os.environ.get('FAKE_ENV_LOG')
if envlog:
    open(envlog, 'a').write(os.path.basename(sys.argv[0]) + ' WAYLAND_SOCKET=' + os.environ.get('WAYLAND_SOCKET', '-') + '\\n')
log = os.environ.get('FAKE_LOG')
if log:
    open(log, 'a').write(os.path.basename(sys.argv[0]) + ' ' + ' '.join(sys.argv[1:]) + '\\n')
if os.environ.get('FAKE_FAIL_' + os.path.basename(sys.argv[0]).replace('-', '_').replace('.', '_')):
    sys.stdin.buffer.read(); sys.exit(1)
data = sys.stdin.buffer.read()
with open(os.environ['FAKE_CLIP'], 'wb') as f:
    f.write(data)
"""

FAKE_CLIP_READER = """
envlog = os.environ.get('FAKE_ENV_LOG')
if envlog:
    open(envlog, 'a').write(os.path.basename(sys.argv[0]) + ' WAYLAND_SOCKET=' + os.environ.get('WAYLAND_SOCKET', '-') + '\\n')
log = os.environ.get('FAKE_LOG')
if log:
    open(log, 'a').write(os.path.basename(sys.argv[0]) + ' ' + ' '.join(sys.argv[1:]) + '\\n')
if os.environ.get('FAKE_FAIL_' + os.path.basename(sys.argv[0]).replace('-', '_').replace('.', '_')):
    sys.exit(1)
sys.stdout.buffer.write(open(os.environ['FAKE_CLIP'], 'rb').read())
"""

# powershell.exe substitute: Set-Clipboard scripts write, anything else
# reads; each run is logged to FAKE_LOG (as the other tools) and recorded in
# FAKE_PS_EVENTS with its status and the bytes it read. FAKE_FAIL_powershell_exe
# fails every run, FAKE_FAIL_powershell_exe_read only reads.
FAKE_PS = """
import json
log = os.environ.get('FAKE_LOG')
if log:
    open(log, 'a').write('powershell.exe ' + ' '.join(sys.argv[1:]) + '\\n')
write = any('Set-Clipboard' in a for a in sys.argv)
fail = os.environ.get('FAKE_FAIL_powershell_exe') or (not write and os.environ.get('FAKE_FAIL_powershell_exe_read'))
out = b''
if write:
    data = sys.stdin.buffer.read()
    if not fail:
        open(os.environ['FAKE_CLIP'], 'wb').write(data)
elif not fail:
    out = open(os.environ['FAKE_CLIP'], 'rb').read()
    sys.stdout.buffer.write(out)
    sys.stdout.buffer.flush()
events = os.environ.get('FAKE_PS_EVENTS')
if events:
    open(events, 'a').write(json.dumps({'kind': 'write' if write else 'read', 'exit': 1 if fail else 0, 'out': out.hex()}) + '\\n')
sys.exit(1 if fail else 0)
"""

# fzf substitute: emulates --delimiter/--with-nth display, selects the row
# whose displayed text equals FAKE_FZF_PICK (hex), or cancels, or prints a
# raw reply. It can pause for the harness to change the store meanwhile.
FAKE_FZF = """
import time
args = sys.argv[1:]
delim, nth = None, None
for a in args:
    if a.startswith('--delimiter='): delim = a.split('=', 1)[1].encode()
    if a.startswith('--with-nth='): nth = a.split('=', 1)[1]
data = sys.stdin.buffer.read()
log = os.environ.get('FAKE_FZF_LOG')
if log:
    open(log, 'ab').write(data)
    open(log + '.args', 'a').write(' '.join(args) + '\\n')
rows = data.split(b'\\n')
if rows and rows[-1] == b'': rows.pop()
def display(row):
    if not delim or not nth: return row
    fields = row.split(delim)
    if nth.endswith('..'):
        return delim.join(fields[int(nth[:-2]) - 1:])
    return fields[int(nth) - 1] if int(nth) - 1 < len(fields) else b''
ready = os.environ.get('FAKE_FZF_READY')
if ready: open(ready, 'w').close()
wait = os.environ.get('FAKE_FZF_WAIT_FOR')
if wait:
    for _ in range(600):
        if os.path.exists(wait): break
        time.sleep(0.05)
if os.environ.get('FAKE_FZF_CANCEL'): sys.exit(130)
if os.environ.get('FAKE_FZF_RAW') is not None:
    sys.stdout.buffer.write(bytes.fromhex(os.environ['FAKE_FZF_RAW'])); sys.exit(0)
want = bytes.fromhex(os.environ.get('FAKE_FZF_PICK', ''))
index = int(os.environ.get('FAKE_FZF_INDEX', '0'))
matches = [r for r in rows if display(r) == want]
if len(matches) <= index: sys.exit(1)
sys.stdout.buffer.write(matches[index] + b'\\n')
"""


class Env:
    """One isolated scenario directory for one implementation."""

    def __init__(self, impl, binary):
        self.impl = impl
        self.binary = binary
        self.dir = tempfile.mkdtemp(prefix=f"{impl}-", dir=ARGS.scratch)
        os.chmod(self.dir, 0o700)
        self.tools = os.path.join(self.dir, "tools")
        os.mkdir(self.tools)
        self.clip = os.path.join(self.dir, "clipboard")
        self.log = os.path.join(self.dir, "tool.log")
        self.fzf_log = os.path.join(self.dir, "fzf.log")
        self.store = os.path.join(self.dir, "store")
        open(self.clip, "wb").close()
        self.env = {
            "PATH": self.tools,
            "HOME": os.path.join(self.dir, "home"),
            "SECRET_STORE_DIR": self.store,
            "FAKE_CLIP": self.clip,
            "FAKE_LOG": self.log,
            "FAKE_FZF_LOG": self.fzf_log,
            "XDG_RUNTIME_DIR": self.dir,
            "WAYLAND_DISPLAY": "hb-no-such-display",
            "LANG": "C.UTF-8",
            "TMPDIR": self.dir,
        }
        for name, target in (("age", ARGS.age), ("age-keygen", ARGS.age_keygen)):
            os.symlink(target, os.path.join(self.tools, name))
        self.add_tool("wl-copy", FAKE_CLIP_WRITER)
        self.add_tool("wl-paste", FAKE_CLIP_READER)
        self.add_tool("fzf", FAKE_FZF)

    def add_tool(self, name, body):
        path = os.path.join(self.tools, name)
        with open(path, "w") as f:
            f.write(tool_script(body))
        os.chmod(path, 0o700)

    def use_fake_age(self):
        self.remove_tool("age")
        self.add_tool("age", FAKE_AGE)
        self.env["REAL_AGE"] = ARGS.age

    def spawn(self, args, stdin=b"", extra=None):
        p = subprocess.Popen([self.binary, *args], env=dict(self.env, **(extra or {})), stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=self.dir)
        if stdin:
            p.stdin.write(stdin)
        # The input is complete: close our end and hand the process back
        # without a stdin stream, so communicate() only collects output and
        # never touches the closed pipe.
        p.stdin.close()
        p.stdin = None
        return p

    def remove_tool(self, name):
        os.unlink(os.path.join(self.tools, name))

    def use_real_fzf(self):
        self.remove_tool("fzf")
        os.symlink(ARGS.fzf, os.path.join(self.tools, "fzf"))

    def set_clip(self, data):
        with open(self.clip, "wb") as f:
            f.write(data)

    def get_clip(self):
        return open(self.clip, "rb").read()

    def tool_log(self):
        return open(self.log).read().splitlines() if os.path.exists(self.log) else []

    def run(self, args, stdin=b"", timeout=30, extra=None, unset=()):
        env = dict(self.env)
        env.update(extra or {})
        for k in unset:
            env.pop(k, None)
        p = subprocess.run([self.binary, *args], input=stdin, capture_output=True, env=env, timeout=timeout, cwd=self.dir)
        return Run(p.returncode, p.stdout, p.stderr)

    def save(self, name, value, extra=None):
        self.set_clip(value)
        return self.run(["--save"], stdin=name + b"\n", extra=extra)

    def reveal(self, name, timeout_flag="--timeout=0", extra=None):
        self.set_clip(b"")
        r = self.run([timeout_flag, os.fsdecode(name)], extra=extra)
        return r, self.get_clip()

    def pick(self, args, display, extra=None, stdin=b"", index=0):
        e = {"FAKE_FZF_PICK": display.hex(), "FAKE_FZF_INDEX": str(index)}
        e.update(extra or {})
        return self.run(args, stdin=stdin, extra=e)

    # store helpers (synthetic material only)
    @property
    def secrets(self):
        return os.path.join(self.store, "secrets")

    def records(self):
        if not os.path.isdir(self.secrets):
            return []
        return sorted(n for n in os.listdir(self.secrets) if n.endswith(".age"))

    def identity(self):
        return os.path.join(self.store, "identity.txt")

    def decrypt(self, path):
        p = subprocess.run([ARGS.age, "-d", "-i", self.identity(), path], capture_output=True)
        return p.stdout if p.returncode == 0 else None

    def recipient(self):
        ident = open(self.identity(), "rb").read()
        line = [l.strip() for l in ident.splitlines() if l.strip() and not l.strip().startswith(b"#")][0]
        return subprocess.run([ARGS.age_keygen, "-y"], input=line + b"\n", capture_output=True, check=True).stdout.strip().decode()

    def init_store(self):
        os.makedirs(self.secrets, mode=0o700)
        os.chmod(self.store, 0o700)
        key = subprocess.run([ARGS.age_keygen], capture_output=True, check=True).stdout
        line = [l for l in key.splitlines() if l.startswith(b"AGE-SECRET-KEY-1")][0]
        fd = os.open(self.identity(), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        os.write(fd, line + b"\n")
        os.close(fd)
        fd = os.open(os.path.join(self.store, "recipient.txt"), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        os.write(fd, self.recipient().encode() + b"\n")
        os.close(fd)

    def put_record(self, filename, payload, armor=False):
        args = [ARGS.age, "-e", "-r", self.recipient()] + (["-a"] if armor else [])
        ct = subprocess.run(args, input=payload, capture_output=True, check=True).stdout
        path = os.path.join(self.secrets, filename)
        with open(path, "wb") as f:
            f.write(ct)
        os.chmod(path, 0o600)
        return path

    def record_payloads(self):
        return {n: self.decrypt(os.path.join(self.secrets, n)) for n in self.records()}


def impls():
    return list(ARGS.impls.items())


# --------------------------------------------------------------------------
# Checks

class CheckFailed(Exception):
    pass


# Assertions executed by the current invocation: a scenario passes only if
# it asserted something.
CHECKS = [0]


def check(cond, detail):
    CHECKS[0] += 1
    if not cond:
        raise CheckFailed(detail)


class NotApplicable(Exception):
    """The invocation does not apply in this mode; reported as N/A with the
    reason, never as a pass."""


class Skipped(Exception):
    """An applicable invocation that could not run; reported as SKIP."""


def not_applicable(reason):
    raise NotApplicable(reason)


def scenario(name, only=None, not_for=None):
    """Decorator: run the function once per implementation. not_for maps an
    implementation to the reason the scenario does not apply to it."""

    def wrap(fn):
        SCENARIOS.append((name, fn, only, dict(not_for or {})))
        return fn

    return wrap


SCENARIOS = []


def eventually(seconds, condition):
    """Poll a condition until it holds or the time is up."""
    deadline = time.time() + seconds
    while time.time() < deadline:
        if condition():
            return True
        time.sleep(0.1)
    return condition()


def per_impl(go, haskell):
    """Select an expectation for an approved difference."""
    return {"go": go, "haskell": haskell}


def note_difference(name, impl, text):
    RESULTS.append((name, impl, "DIFF", text))


def baseline_observation_only():
    """A Go invocation that only records a difference: N/A for the gate
    unless it asserted something about the baseline."""
    if CHECKS[0] == 0:
        not_applicable("Go 1.1.0 behaviour recorded as DIFF only; nothing asserted for Go")


def is_error(r, needle=None):
    return r.code == 1 and r.out == b"" and r.err.startswith(b"") and (needle is None or needle in r.err)


# --------------------------------------------------------------------------
# Scenarios: interface

@scenario("help on stderr, no store")
def _(env):
    r = env.run(["--help"])
    check(r.code == 0 and r.out == b"" and b"Usage:" in r.err, r)
    check(not os.path.exists(env.store), "help created the store")
    r2 = env.run(["-h", "--save", "--delete"])
    check(r2.code == 0 and b"Usage:" in r2.err, r2)


@scenario("version on stdout")
def _(env):
    for flag in ("--version", "-v", "-version=true"):
        r = env.run([flag])
        check(r.code == 0 and r.out == b"himitsu-bako 1.1.0\n" and r.err == b"", (flag, r))


@scenario("conflicting actions and negative timeout")
def _(env):
    check(is_error(env.run(["--save", "--delete"]), b"choose only one action"), "conflict")
    check(is_error(env.run(["-s", "-r"]), b"choose only one action"), "conflict short")
    check(is_error(env.run(["--timeout=-1"]), b"must not be negative"), "negative")
    check(is_error(env.run(["-timeout", "-0x1"]), b"must not be negative"), "negative hex")


@scenario("undefined flag and bad values print usage and fail")
def _(env):
    for args, needle in ((["-x"], b"flag provided but not defined: -x"),
                         (["--timeout=abc"], b'invalid value "abc" for flag -timeout'),
                         (["--timeout"], b"flag needs an argument: -timeout"),
                         (["-s=maybe"], b'invalid boolean value "maybe" for -s'),
                         (["---s"], b"bad flag syntax: ---s"),
                         (["--timeout=99999999999999999999"], b"value out of range")):
        r = env.run(args)
        check(r.code == 1 and r.out == b"" and needle in r.err and b"Usage:" in r.err, (args, r))


@scenario("runtime-system-looking arguments are ordinary arguments")
def _(env):
    # The Haskell runtime must not take tokens such as +RTS or --RTS from
    # the command line, nor options from GHCRTS: Go 1.1.0 treats them as
    # ordinary names and flags (expectations taken from the baseline).
    values = {b"+RTS": b"plus", b"+RTS -N4 -RTS": b"joined", b"-RTS": b"minus", b"--RTS": b"double"}
    for name, value in values.items():
        check(env.save(name, value).code == 0, ("save", name))
    def reveal(args, extra=None):
        env.set_clip(b"")
        r = env.run(args, extra=extra)
        return r, env.get_clip()
    for args, want in ((["--timeout=0", "+RTS"], b"plus"),
                       (["--timeout=0", "+RTS", "-N4", "-RTS"], b"joined"),  # positionals are joined with spaces
                       (["--timeout=0", "+RTS -N4 -RTS"], b"joined"),
                       (["--timeout=0", "--", "+RTS"], b"plus"),
                       (["--timeout=0", "--", "-RTS"], b"minus"),
                       (["--timeout=0", "--", "--RTS"], b"double")):
        r, clip = reveal(args)
        check(r.code == 0 and clip == want and b"fzf" not in r.err, (args, r, clip))
    for flag in ("-RTS", "--RTS"):
        r, clip = reveal(["--timeout=0", flag])
        check(r.code == 1 and b"flag provided but not defined: -RTS" in r.err and clip == b"", (flag, r))
    r = env.run(["--version", "+RTS"])
    check(r.code == 0 and r.out == b"himitsu-bako 1.1.0\n", r)
    r, clip = reveal(["--timeout=0", "+RTS"], extra={"GHCRTS": "-xbogus --nonsense"})
    check(r.code == 0 and clip == b"plus", ("GHCRTS is not ours", r))


@scenario("tools found through a relative or empty PATH entry never run")
def _(env):
    # Inert tools in the working directory record any start and any input
    # they receive. Each arm puts the tools a run needs earlier in an
    # absolute directory and "." (or an empty entry) before the tool under
    # test, so the run actually reaches that tool's lookup: age itself,
    # fzf, the clipboard writer, and the clipboard reader. Go's
    # exec.LookPath refuses such a result, and so does this version, before
    # any process receives input. (The cleaner worker uses the same lookup;
    # its behaviour is covered by the shared resolver and the cleaner tests.)
    env.save(b"name", b"value")
    log = os.path.join(env.dir, "local-tools.log")
    for tool in ("age", "age-keygen", "fzf", "wl-copy", "wl-paste", "xclip"):
        with open(os.path.join(env.dir, tool), "w") as f:
            f.write("#!" + ARGS.python + "\nimport os, sys\n"
                    "data = sys.stdin.buffer.read() if not sys.stdin.isatty() else b''\n"
                    "open(" + repr(log) + ", 'a').write(os.path.basename(sys.argv[0]) + ' input=%d\\n' % len(data))\n")
        os.chmod(os.path.join(env.dir, tool), 0o700)
    tools = env.env["PATH"]
    def earlier(*names):
        d = os.path.join(env.dir, "abs-" + "-".join(names))
        os.makedirs(d, exist_ok=True)
        for n in names:
            if not os.path.lexists(os.path.join(d, n)):
                os.symlink(os.path.realpath(os.path.join(tools, n)), os.path.join(d, n))
        return d
    def no_local_start(what):
        check(not os.path.exists(log), (what, "a current-directory tool was started", open(log).read() if os.path.exists(log) else ""))
    # age: "." or an empty entry first.
    for first in (".", ""):
        env.set_clip(b"")
        r = env.run(["--timeout=0", "name"], extra={"PATH": first + ":" + tools})
        no_local_start(("age arm", first))
        if env.impl == "haskell":
            check(r.code == 1 and b"age is not installed" in r.err, ("age refused like a missing tool", first, r))
    # fzf: age and age-keygen come from an absolute directory first.
    for first in (".", ""):
        r = env.run(["--timeout=0"], extra={"PATH": earlier("age", "age-keygen") + ":" + first + ":" + tools, "FAKE_FZF_PICK": b"name".hex()})
        no_local_start(("fzf arm", first))
        check(r.code == 1 and b"fzf is not installed" in r.err, ("fzf refused like a missing tool", first, r))
    # Clipboard writer: the only Wayland writer is behind ".".
    env.set_clip(b"")
    r = env.run(["--timeout=0", "name"], extra={"PATH": earlier("age", "age-keygen") + ":.:" + tools})
    no_local_start("writer arm")
    check(r.code == 1 and env.get_clip() == b"", ("no writer is used", r))
    # Clipboard reader: the writer is absolute, the matching reader is
    # behind "."; the value is written and the clear is not scheduled.
    env.set_clip(b"")
    r = env.run(["--timeout=5", "name"], extra={"PATH": earlier("age", "age-keygen", "wl-copy") + ":.:" + tools})
    no_local_start("reader arm")
    check(r.code == 0 and env.get_clip() == b"value", ("writer still works", r))
    if env.impl == "haskell":
        check(b"will not be cleared automatically" in r.err, ("no matching reader: no clear scheduled", r))
    # Positive control: absolute directories only; the real tools run.
    r, clip = env.reveal(b"name")
    check(r.code == 0 and clip == b"value", ("absolute PATH", r))
    r = env.pick(["--timeout=0"], b"name")
    check(r.code == 0 and env.get_clip() == b"value", ("absolute PATH picker", r))
    no_local_start("controls")


@scenario("timeout bound")
def _(env):
    r = env.run(["--timeout=9223372036", "x"])
    check(is_error(r, b"no secrets saved yet"), r)
    r = env.run(["--timeout=9223372037", "x"])
    if env.impl == "go":
        check(is_error(r, b"no secrets saved yet"), r)
    else:
        check(is_error(r, b"must not exceed 9223372036"), r)
        note_difference("timeout bound", env.impl, "values above 9223372036 s are rejected before store effects (Go wraps them)")


@scenario("positional checks follow store resolution")
def _(env):
    check(is_error(env.run(["-s", "name"]), b"-s does not accept a secret name"), "save")
    check(is_error(env.run(["-d", "name"]), b"-d does not accept a secret name"), "delete")
    check(is_error(env.run(["-r", "name"]), b"-r does not accept a secret name"), "rename")
    r = env.run(["-s", "name"], unset=("SECRET_STORE_DIR", "HOME", "XDG_CONFIG_HOME"))
    check(is_error(r, b"could not resolve user config directory"), r)


@scenario("store location rules")
def _(env):
    base = {"SECRET_STORE_DIR": ""}
    r = env.run(["x"], extra=dict(base, XDG_CONFIG_HOME="relative/dir"))
    check(is_error(r, b"path in $XDG_CONFIG_HOME is relative"), r)
    xdg = os.path.join(env.dir, "xdg")
    r = env.run(["x"], extra=dict(base, XDG_CONFIG_HOME=xdg))
    check(is_error(r, b"no secrets saved yet"), r)
    # Save through HOME/.config and find the store there.
    home = os.path.join(env.dir, "home2")
    env.set_clip(b"v")
    r = env.run(["-s"], stdin=b"n\n", extra=dict(base, HOME=home, XDG_CONFIG_HOME=""))
    check(r.code == 0, r)
    check(os.path.isfile(os.path.join(home, ".config", "himitsu-bako", "identity.txt")), "HOME/.config store")


@scenario("no store")
def _(env):
    for args in ([], ["name"], ["-d"], ["-r"]):
        check(is_error(env.run(args), b"no secrets saved yet"), args)
    os.makedirs(env.secrets)
    check(is_error(env.run([]), b"no secrets saved yet"), "empty secrets dir")


# --------------------------------------------------------------------------
# Scenarios: save and reveal

@scenario("save validation leaves no record")
def _(env):
    check(is_error(env.save(b"", b"v"), b"secret name must not be empty"), "empty")
    check(is_error(env.save(b"bad\tname", b"v"), b"must not contain tabs or newlines"), "tab")
    check(is_error(env.save(b"a\rb", b"v"), b"must not contain tabs or newlines"), "cr")
    env.set_clip(b"")
    check(is_error(env.run(["-s"], stdin=b"name\n"), b"clipboard is empty"), "empty clipboard")
    check(is_error(env.run(["-s"], stdin=b""), b"secret name must not be empty"), "eof prompt")
    check(env.records() == [], env.records())


@scenario("save creates a private store; exact reveal preserves bytes")
def _(env):
    value = b"first line\n\xff\x00 binary\r\n\n"
    name = "café key".encode()
    r = env.save(name + b"\r\n", value)
    check(r.code == 0 and r.out == b"" and b"Secret name: " in r.err and b'Saved "caf\xc3\xa9 key".' in r.err, r)
    check(b"Creating local age identity at " in r.err, r)
    mode = lambda p: stat.S_IMODE(os.stat(p).st_mode)
    check(mode(env.store) == 0o700 and mode(env.secrets) == 0o700, "dir modes")
    check(mode(env.identity()) == 0o600, "identity mode")
    recs = env.records()
    check(len(recs) == 1 and recs[0].startswith("secret.") and mode(os.path.join(env.secrets, recs[0])) == 0o600, recs)
    check(env.decrypt(os.path.join(env.secrets, recs[0])) == name + b"\n" + value, "payload")
    rec_file = os.path.join(env.store, "recipient.txt")
    check(open(rec_file).read().strip() == env.recipient(), "recipient")
    r, clip = env.reveal(name)
    check(r.code == 0 and r.out == b"" and clip == value, (r, clip))
    # Names are exact: spaces significant, no normalization.
    r, _ = env.reveal(b" " + name)
    check(is_error(r, b"was not found"), r)
    r, _ = env.reveal("café key".encode())
    check(is_error(r, b"was not found"), r)
    # Arguments are joined with single spaces.
    env.save(b"two words", b"joined")
    r = env.run(["--timeout=0", "two", "words"])
    check(r.code == 0 and env.get_clip() == b"joined", r)
    r = env.run(["--timeout=0", "--", "-s"])
    check(is_error(r, b'"-s" was not found'), r)


@scenario("exact reveal rejects invalid names after store checks")
def _(env):
    env.save(b"n", b"v")
    r = env.run(["--timeout=0", ""])
    check(is_error(r, b"secret name must not be empty"), r)
    r = env.run(["--timeout=0", "a\tb"])
    check(is_error(r, b"must not contain tabs or newlines"), r)


@scenario("overwrite keeps the first match and removes duplicates")
def _(env):
    env.save(b"dup", b"one")
    first = env.records()[0]
    # Plant two later duplicates with the same name.
    env.put_record("zz-1.age", b"dup\nold-a")
    env.put_record("zz-2.age", b"dup\nold-b")
    env.put_record("other.age", b"other\nkeep")
    r = env.save(b"dup", b"new")
    check(r.code == 0, r)
    recs = env.records()
    check(first in recs and "zz-1.age" not in recs and "zz-2.age" not in recs and "other.age" in recs, recs)
    check(env.decrypt(os.path.join(env.secrets, first)) == b"dup\nnew", "overwritten")
    check(env.decrypt(os.path.join(env.secrets, "other.age")) == b"other\nkeep", "neighbor")


@scenario("legacy empty secret: one write, no cleaner")
def _(env):
    env.init_store()
    env.put_record("a.age", b"empty\n")
    env.set_clip(b"previous")
    r = env.run(["--timeout=5", "empty"])
    check(r.code == 0 and env.get_clip() == b"", r)
    writes = [l for l in env.tool_log() if l.startswith("wl-copy")]
    check(len(writes) == 1, env.tool_log())
    if env.impl == "go":
        check(b"Clipboard will be cleared in 5s." in r.err, r)
    else:
        check(r.err == b"", r)
        note_difference("legacy empty secret", env.impl, "no cleaner and no scheduling notice for an empty value")


@scenario("identity: comments, trimming and later lines")
def _(env):
    env.init_store()
    key = open(env.identity(), "rb").read().strip()
    env.put_record("a.age", b"n\nv")
    with open(env.identity(), "wb") as f:
        f.write(b"# comment\n\n  " + key + b" \r\nnot a key\n")
    r, clip = env.reveal(b"n")
    check(r.code == 0 and clip == b"v", r)
    with open(env.identity(), "wb") as f:
        f.write(b"garbage\n" + key + b"\n")
    r, _ = env.reveal(b"n")
    check(is_error(r, b"invalid age identity"), r)
    with open(env.identity(), "wb") as f:
        f.write(b"# only comments\n")
    r, _ = env.reveal(b"n")
    check(is_error(r, b"does not contain an age identity"), r)


@scenario("missing identity beside ciphertext")
def _(env):
    env.init_store()
    path = env.put_record("a.age", b"n\nv")
    before = open(path, "rb").read()
    os.rename(env.identity(), env.identity() + ".aside")
    r, _ = env.reveal(b"n")
    check(r.code == 1 and b"identity.txt" in r.err, r)
    r = env.save(b"n2", b"v2")
    if env.impl == "go":
        check(r.code == 0 and os.path.exists(env.identity()), r)
    else:
        check(is_error(r, b"is missing but encrypted secrets exist"), r)
        check(not os.path.exists(env.identity()), "identity must stay absent")
        check(env.records() == ["a.age"] and open(path, "rb").read() == before, "ciphertext preserved")
        note_difference("missing identity beside ciphertext", env.impl, "save refuses to generate a new identity")


@scenario("unreadable records: picker warns, exact skips quietly")
def _(env):
    env.init_store()
    env.put_record("b.age", b"good\nvalue")
    with open(os.path.join(env.secrets, "a.age"), "wb") as f:
        f.write(b"garbage")
    path = env.put_record("c.age", b"late\n" + b"x" * 200000)
    with open(path, "r+b") as f:
        f.truncate(os.path.getsize(path) - 100)
    env.put_record("d.age", b"armored\nv", armor=True)
    env.put_record("e.age", b"no newline")
    env.put_record("f.age", b"\nempty name")
    r, clip = env.reveal(b"good")
    check(r.code == 0 and r.err == b"" and clip == b"value", r)
    r, _ = env.reveal(b"late")
    check(is_error(r, b"was not found"), r)
    r, _ = env.reveal(b"armored")
    check(is_error(r, b"was not found"), r)
    r = env.pick(["--timeout=0"], b"good")
    check(r.code == 0 and env.get_clip() == b"value", r)
    for n in ("a.age", "c.age", "d.age", "e.age", "f.age"):
        check(f'Warning: skipping unreadable secret file "{os.path.join(env.secrets, n)}"'.encode() in r.err, (n, r.err))
    # A successful overwrite of a readable neighbor preserves them all.
    before = {n: open(os.path.join(env.secrets, n), "rb").read() for n in ("a.age", "c.age", "d.age", "e.age", "f.age")}
    check(env.save(b"good", b"new").code == 0, "overwrite")
    after = {n: open(os.path.join(env.secrets, n), "rb").read() for n in before}
    check(before == after, "unreadable records changed")


@scenario("leading-dot legacy record is discovered")
def _(env):
    env.init_store()
    env.put_record(".hidden.age", b"dotted\nvalue")
    r, clip = env.reveal(b"dotted")
    check(r.code == 0 and clip == b"value", r)


@scenario("missing tools")
def _(env):
    env.save(b"n", b"v")
    env.remove_tool("fzf")
    check(is_error(env.run([]), b"fzf is not installed"), "fzf")
    env.remove_tool("wl-copy")
    r, _ = env.reveal(b"n")
    check(is_error(r, b"no clipboard writer found"), r)
    env.remove_tool("wl-paste")
    check(is_error(env.save(b"m", b"v"), b"no clipboard reader found"), "reader")


@scenario("clipboard tool failure is an error without fallback")
def _(env):
    env.save(b"n", b"v")
    env.add_tool("xclip", FAKE_CLIP_WRITER)
    r = env.run(["--timeout=0", "n"], extra={"FAKE_FAIL_wl_copy": "1", "DISPLAY": ":99"})
    check(r.code == 1 and r.out == b"", r)
    check(not any(l.startswith("xclip") for l in env.tool_log()), env.tool_log())


@scenario("X11-only session with both tool families installed")
def _(env):
    env.save(b"n", b"v")
    env.add_tool("xclip", FAKE_CLIP_WRITER.replace("open(os.environ['FAKE_CLIP'], 'wb')", "open(os.environ['FAKE_CLIP'] + '.x11', 'wb')"))
    open(env.log, "w").close()
    r = env.run(["--timeout=0", "n"], unset=("WAYLAND_DISPLAY",), extra={"DISPLAY": ":99", "FAKE_FAIL_wl_copy": "1"})
    if env.impl == "go":
        check(r.code == 1, r)  # Go picks wl-copy regardless of session.
    else:
        check(r.code == 0 and open(env.clip + ".x11", "rb").read() == b"v", r)
        check(all(not l.startswith("wl-") for l in env.tool_log()), env.tool_log())
        note_difference("X11-only session", env.impl, "Wayland tools are only used in a Wayland session")


def ps_events(path):
    """Events recorded by a powershell.exe stand-in: one JSON object per
    run, {"kind": "read"|"write"|"other", "exit": status, "out": hex}."""
    if not os.path.exists(path):
        return []
    return [json.loads(l) for l in open(path).read().splitlines() if l]


def cleaner_running():
    """Whether a himitsu-bako cleaner worker is running (this sandbox has
    its own process namespace)."""
    for pid in os.listdir("/proc"):
        if pid.isdigit():
            try:
                if b"--internal-clipboard-cleaner" in open(f"/proc/{pid}/cmdline", "rb").read():
                    return True
            except OSError:
                pass
    return False


def settle_cleaner(path, mark, impl, seconds=40):
    """Wait, bounded, until a read was recorded after event index `mark`
    and (Haskell) no cleaner worker runs any more; then return the reads
    and writes recorded after the mark. For Go only the completed read is
    observed (its cleaner is not identified), plus one further second."""
    def done():
        reads = [e for e in ps_events(path)[mark:] if e["kind"] == "read"]
        return reads and (impl != "haskell" or not cleaner_running())
    check(eventually(seconds, done), ("the cleaner did not complete a read", ps_events(path)[mark:]))
    if impl != "haskell":
        time.sleep(1)
    after = ps_events(path)[mark:]
    return [e for e in after if e["kind"] == "read"], [e for e in after if e["kind"] == "write"]


def check_clear_decision(env, path, mark, value, changed_to, expect_clear):
    """The worker read once and successfully, the bytes it read are the
    clipboard at that time, and it wrote (cleared) exactly when expected."""
    reads, writes = settle_cleaner(path, mark, env.impl)
    seen = changed_to if changed_to is not None else value
    allowed = (seen,) if env.impl == "haskell" else (seen, seen + b"\n")
    check(len(reads) == 1 and reads[0]["exit"] == 0 and bytes.fromhex(reads[0]["out"]) in allowed,
          ("one successful cleaner read of the current clipboard", reads))
    check((len(writes) == 1 and writes[0]["exit"] == 0) if expect_clear else writes == [], ("clear writes", writes))
    check(env.get_clip() == (b"" if expect_clear else seen), ("clipboard after the decision", env.get_clip()))
    return reads[0]


PWSH_SUBSTITUTES = (
    "function Get-Clipboard { param([switch]$Raw) if ($env:FAKE_CLIP_FAIL) { throw 'clipboard unavailable' }; "
    "[System.IO.File]::ReadAllText($env:FAKE_CLIP, [System.Text.UTF8Encoding]::new($false)) }; "
    "function Set-Clipboard { param($Value) [System.IO.File]::WriteAllText($env:FAKE_CLIP, [string]$Value, "
    "[System.Text.UTF8Encoding]::new($false)) }; "
)


@scenario("PowerShell reader returns the clipboard bytes exactly (real PowerShell)")
def _(env):
    # Runs the scripts each implementation hands to powershell.exe in a real
    # PowerShell (pwsh) whose Get-Clipboard / Set-Clipboard are synthetic
    # functions over a private file. This executes the PowerShell side on
    # Linux; it says nothing about Windows PowerShell, the native clipboard
    # or WSL (deferred, #68/#71).
    if not ARGS.pwsh:
        not_applicable("runs only with --pwsh (real PowerShell; not part of the agreed gates)")
    for name in ("wl-copy", "wl-paste"):
        env.remove_tool(name)
    scripts = os.path.join(env.dir, "ps-scripts")
    events = os.path.join(env.dir, "ps-events")
    env.add_tool("powershell.exe", "import json, subprocess\n"
                 "log = os.environ.get('FAKE_LOG')\n"
                 "if log: open(log, 'a').write('powershell.exe\\n')\n"
                 "open(" + repr(scripts) + ", 'a').write(json.dumps(sys.argv[1:]) + '\\n')\n"
                 "script = sys.argv[-1]\n"
                 "kind = 'read' if 'Get-Clipboard' in script else 'write' if 'Set-Clipboard' in script else 'other'\n"
                 "env = dict(os.environ, HOME=" + repr(env.dir) + ", POWERSHELL_TELEMETRY_OPTOUT='1', DOTNET_CLI_TELEMETRY_OPTOUT='1',"
                 " DOTNET_SYSTEM_GLOBALIZATION_INVARIANT='1')\n"
                 "p = subprocess.run([" + repr(ARGS.pwsh) + ", '-NoProfile', '-NonInteractive', '-Command', "
                 + repr(PWSH_SUBSTITUTES) + " + script], env=env, stdout=subprocess.PIPE)\n"
                 "sys.stdout.buffer.write(p.stdout); sys.stdout.buffer.flush()\n"
                 "open(" + repr(events) + ", 'a').write(json.dumps({'kind': kind, 'exit': p.returncode, 'out': p.stdout.hex() if kind == 'read' else ''}) + '\\n')\n"
                 "sys.exit(p.returncode)\n")
    no_wayland = ("WAYLAND_DISPLAY",)
    fixtures = [b"example", b"example\n", b"example\r\n"]
    def stored(name):
        for n in env.records():
            payload = env.decrypt(os.path.join(env.secrets, n))
            if payload.startswith(name + b"\n"):
                return payload[len(name) + 1:]
        return None
    for i, fixture in enumerate(fixtures):
        env.set_clip(fixture)
        name = b"ps%d" % i
        r = env.run(["-s"], stdin=name + b"\n", unset=no_wayland, timeout=60)
        check(r.code == 0, ("save through PowerShell", fixture, r))
        if env.impl == "haskell":
            check(stored(name) == fixture, ("saved exactly", fixture, stored(name)))
        else:
            check(stored(name) == fixture + b"\n", ("baseline appends a line ending", fixture, stored(name)))
    if env.impl == "go":
        note_difference("PowerShell reader framing", env.impl,
                        "baseline Get-Clipboard -Raw output gains a line ending (approved difference, Operator #193)")
    else:
        used = [json.loads(l)[-1] for l in open(scripts).read().splitlines()]
        check(used and all("OpenStandardOutput()" in u for u in used if "Get-Clipboard" in u), ("revised reader script used", used[-1:]))
        env.set_clip(b"unread")
        r = env.run(["-s"], stdin=b"ps-fail\n", extra={"FAKE_CLIP_FAIL": "1"}, unset=no_wayland, timeout=60)
        check(r.code == 1 and b"Saved" not in r.err and stored(b"ps-fail") is None, ("a failed read is a failure", r))
    # The clear decision, witnessed per run: the cleaner's own read (its
    # status and bytes, recorded by the stand-in), the worker's exit
    # (Haskell), and whether a clear was written.
    value = stored(b"ps2")
    for changed in (None, b"changed meanwhile"):
        env.set_clip(b"")
        r = env.run(["--timeout=2", "ps2"], unset=no_wayland, timeout=60)
        check(r.code == 0 and env.get_clip() == value, ("reveal through PowerShell", r))
        mark = len(ps_events(events))
        if changed is not None:
            env.set_clip(changed)
        if env.impl == "haskell":
            check_clear_decision(env, events, mark, value, changed, expect_clear=changed is None)
        else:
            # Observed for Go: one completed read (exit 0) and its bytes; no
            # write in the following second. Its cleaner process is not
            # identified, so its exit is not observed.
            read = check_clear_decision(env, events, mark, value, changed, expect_clear=False)
            if changed is None:
                check(bytes.fromhex(read["out"]) == value + b"\n", ("baseline read adds a line ending", read))
                note_difference("PowerShell clear", env.impl,
                                "baseline cleaner's completed read (exit 0) returned the value plus a line ending; it wrote no clear")
    if env.impl == "haskell":
        # Negative control: when the cleaner's read fails, the witness sees
        # no successful read, nothing is written and the clipboard stays.
        env.set_clip(b"")
        r = env.run(["--timeout=2", "ps2"], unset=no_wayland, extra={"FAKE_CLIP_FAIL": "1"}, timeout=60)
        check(r.code == 0 and env.get_clip() == value, ("reveal with a failing cleaner read", r))
        mark = len(ps_events(events))
        env.set_clip(b"changed meanwhile")
        reads, writes = settle_cleaner(events, mark, env.impl)
        check(reads and all(e["exit"] != 0 for e in reads) and writes == [] and env.get_clip() == b"changed meanwhile",
              ("negative control: failed cleaner read is visible as such", reads, writes))


@scenario("backend dispatch: xclip and xsel arguments, PowerShell and clip.exe fallbacks")
def _(env):
    env.save(b"n", b"value\nwith newline\n")
    for name in ("wl-copy", "wl-paste"):
        env.remove_tool(name)
    no_wayland = ("WAYLAND_DISPLAY",)
    x11 = {"DISPLAY": ":99"}
    for tool in ("xclip", "xsel"):
        env.add_tool(tool, "import sys\nif any(a in sys.argv for a in ('-in', '--input')):\n" +
                     "\n".join("    " + l for l in FAKE_CLIP_WRITER.strip().splitlines()) +
                     "\nelse:\n" + "\n".join("    " + l for l in FAKE_CLIP_READER.strip().splitlines()))
        open(env.log, "w").close()
        env.set_clip(b"")
        r = env.run(["--timeout=0", "n"], extra=x11, unset=no_wayland)
        check(r.code == 0 and env.get_clip() == b"value\nwith newline\n", (tool, r))
        env.set_clip(b"saved through " + tool.encode())
        check(env.run(["-s"], stdin=b"x-" + tool.encode() + b"\n", extra=x11, unset=no_wayland).code == 0, tool)
        want = {"xclip": ["xclip -selection clipboard -in", "xclip -selection clipboard -out"],
                "xsel": ["xsel --clipboard --input", "xsel --clipboard --output"]}[tool]
        check(env.tool_log() == want, (tool, env.tool_log()))
        env.remove_tool(tool)
    # No local clipboard tool, no session: PowerShell is the only reader/writer.
    # The substitute records each run's kind, status and the bytes it read.
    events = os.path.join(env.dir, "ps-events")
    env.env["FAKE_PS_EVENTS"] = events
    env.add_tool("powershell.exe", FAKE_PS)
    open(env.log, "w").close()
    env.set_clip(b"")
    r = env.run(["--timeout=0", "n"], unset=no_wayland)
    check(r.code == 0 and env.get_clip() == b"value\nwith newline\n", ("powershell", r))
    env.set_clip(b"from powershell")
    check(env.run(["-s"], stdin=b"ps\n", unset=no_wayland).code == 0, "powershell save")
    check([l.split()[0] for l in env.tool_log()] == ["powershell.exe", "powershell.exe"], env.tool_log())
    if env.impl == "haskell":
        # Dispatch and cleaner with a substitute (it does not run PowerShell;
        # the script itself is exercised by the --pwsh scenario): the reader
        # is the exact-bytes script, a read failure is a failure, and the
        # clear compares the bytes the reader returns.
        check(any("-Command $ErrorActionPreference = 'Stop';" in l and "OpenStandardOutput()" in l for l in env.tool_log()),
              ("the exact-bytes reader script", env.tool_log()))
        env.set_clip(b"unread")
        r = env.run(["-s"], stdin=b"ps-fail\n", extra={"FAKE_FAIL_powershell_exe": "1"}, unset=no_wayland)
        check(r.code == 1 and b"Saved" not in r.err, ("a failed PowerShell read is a failure", r))
        for changed in (None, b"changed meanwhile"):
            env.set_clip(b"")
            r = env.run(["--timeout=1", "n"], unset=no_wayland)
            check(r.code == 0 and b"will be cleared in" in r.err, ("cleaner scheduled through PowerShell", r))
            mark = len(ps_events(events))
            if changed is not None:
                env.set_clip(changed)
            check_clear_decision(env, events, mark, b"value\nwith newline\n", changed, expect_clear=changed is None)
        # Negative control: a failing cleaner read is seen as such.
        env.set_clip(b"")
        r = env.run(["--timeout=1", "n"], unset=no_wayland, extra={"FAKE_FAIL_powershell_exe_read": "1"})
        check(r.code == 0, ("reveal with a failing cleaner read", r))
        mark = len(ps_events(events))
        env.set_clip(b"changed meanwhile")
        reads, writes = settle_cleaner(events, mark, env.impl)
        check(reads and all(e["exit"] != 0 for e in reads) and writes == [] and env.get_clip() == b"changed meanwhile",
              ("negative control: failed cleaner read is visible as such", reads, writes))
    env.remove_tool("powershell.exe")
    # clip.exe only: write-only reveal.
    env.add_tool("clip.exe", FAKE_CLIP_WRITER)
    open(env.log, "w").close()
    env.set_clip(b"")
    r = env.run(["--timeout=0", "n"], unset=no_wayland)
    check(r.code == 0 and env.get_clip() == b"value\nwith newline\n" and env.tool_log() == ["clip.exe "], ("clip.exe", r))
    r = env.run(["--timeout=5", "n"], unset=no_wayland)
    time.sleep(0.5)
    if env.impl == "haskell":
        check(r.code == 0 and b"will not be cleared automatically" in r.err and b"will be cleared in" not in r.err, r)
        check(env.tool_log() == ["clip.exe ", "clip.exe "], env.tool_log())
    r = env.run(["-s"], stdin=b"y\n", unset=no_wayland)
    check(is_error(r, b"no clipboard reader found"), r)


@scenario("named Wayland access: explicit, default socket, and both indicators",
          not_for={"go": "Go 1.1.0 has no Wayland access classification; checks the approved #100 selection"})
def _(env):
    import socket as socketlib
    env.save(b"n", b"value")
    x_writer = FAKE_CLIP_WRITER.replace("open(os.environ['FAKE_CLIP'], 'wb')", "open(os.environ['FAKE_CLIP'] + '.x11', 'wb')")
    x_reader = FAKE_CLIP_READER.replace("open(os.environ['FAKE_CLIP'], 'rb')", "open(os.environ['FAKE_CLIP'] + '.x11', 'rb')")
    check(x_reader != FAKE_CLIP_READER, "fixture: the X11 substitute reads its own selection")
    env.add_tool("xclip", "import sys\nif '-in' in sys.argv:\n" + "\n".join("    " + l for l in x_writer.strip().splitlines())
                 + "\nelse:\n" + "\n".join("    " + l for l in x_reader.strip().splitlines()))
    envlog = os.path.join(env.dir, "env.log")
    base = {"DISPLAY": ":99", "FAKE_ENV_LOG": envlog}
    # Default socket: no WAYLAND_DISPLAY, but XDG_RUNTIME_DIR/wayland-0 exists.
    sock = socketlib.socket(socketlib.AF_UNIX)
    sock.bind(os.path.join(env.dir, "wayland-0"))
    open(env.log, "w").close()
    env.set_clip(b"")
    r = env.run(["--timeout=0", "n"], extra=base, unset=("WAYLAND_DISPLAY",))
    check(r.code == 0 and env.get_clip() == b"value" and env.tool_log() == ["wl-copy "], ("default socket uses Wayland", r, env.tool_log()))
    # Both indicators: the named connection is used and the child does not
    # inherit WAYLAND_SOCKET (parent writer and the cleaner's reader/writer).
    open(env.log, "w").close()
    open(envlog, "w").close()
    env.set_clip(b"")
    r = env.run(["--timeout=1", "n"], extra=dict(base, WAYLAND_DISPLAY="wayland-1", WAYLAND_SOCKET="71"))
    check(r.code == 0 and env.get_clip() == b"value", r)
    deadline = time.time() + 10
    while time.time() < deadline and env.get_clip() != b"":
        time.sleep(0.05)
    lines = open(envlog).read().splitlines()
    check(env.get_clip() == b"" and lines == ["wl-copy WAYLAND_SOCKET=-", "wl-paste WAYLAND_SOCKET=-", "wl-copy WAYLAND_SOCKET=-"], lines)
    sock.close()
    os.unlink(os.path.join(env.dir, "wayland-0"))
    # No Wayland indicator at all: ordered fallback to X11.
    open(env.log, "w").close()
    r = env.run(["--timeout=0", "n"], extra=base, unset=("WAYLAND_DISPLAY",))
    check(r.code == 0 and open(env.clip + ".x11", "rb").read() == b"value" and env.tool_log() == ["xclip -selection clipboard -in"], r)
    # Descriptor-only Wayland (WAYLAND_SOCKET without a usable name) is not
    # eligible (Operator #100): X11 is chosen before any write, for the
    # reveal and for the cleaner.
    open(env.log, "w").close()
    env.set_clip(b"")
    open(env.clip + ".x11", "wb").close()
    r = env.run(["--timeout=1", "n"], extra=dict(base, WAYLAND_SOCKET="71"), unset=("WAYLAND_DISPLAY",))
    check(r.code == 0 and open(env.clip + ".x11", "rb").read() == b"value", ("fd-only with X11 fallback", r))
    deadline = time.time() + 10
    while time.time() < deadline and len(env.tool_log()) < 3:
        time.sleep(0.05)
    check(open(env.clip + ".x11", "rb").read() == b"", "the cleaner cleared the X11 selection")
    check(env.tool_log() == ["xclip -selection clipboard -in", "xclip -selection clipboard -out", "xclip -selection clipboard -in"],
          ("parent and cleaner use X11 only", env.tool_log()))
    # Without any alternative: refused before anything is started.
    open(env.log, "w").close()
    env.set_clip(b"before")
    r = env.run(["--timeout=0", "n"], extra={"WAYLAND_SOCKET": "71"}, unset=("WAYLAND_DISPLAY",))
    check(is_error(r, b"no clipboard writer found") and env.tool_log() == [] and env.get_clip() == b"before", ("fd-only without fallback", r))
    r = env.run(["-s"], stdin=b"m\n", extra={"WAYLAND_SOCKET": "71"}, unset=("WAYLAND_DISPLAY",))
    check(is_error(r, b"no clipboard reader found") and env.tool_log() == [], ("fd-only save without fallback", r))


# --------------------------------------------------------------------------
# Scenarios: picker, rename, delete

@scenario("picker reveal, cancel and invalid selections")
def _(env):
    env.save(b"beta", b"value-of-beta-5e1")
    env.save(b"alpha", b"value-of-alpha-77c")
    r = env.pick(["--timeout=0"], b"alpha")
    check(r.code == 0 and env.get_clip() == b"value-of-alpha-77c", r)
    rows = open(env.fzf_log, "rb").read()
    check(b"value-of" not in rows, "values reached fzf")
    names_in_order = [l for l in rows.split(b"\n") if l]
    check(b"alpha" in names_in_order[0] and b"beta" in names_in_order[1], names_in_order)
    env.set_clip(b"untouched")
    r = env.run(["--timeout=0"], extra={"FAKE_FZF_CANCEL": "1"})
    check(is_error(r, b"no secret selected") and env.get_clip() == b"untouched", r)
    r = env.run(["-d"], extra={"FAKE_FZF_CANCEL": "1"})
    check(is_error(r, b"no secret selected") and len(env.records()) == 2, r)
    for raw in (b"", b"garbage", b"99\tzzz\n", b"1\tnot-a-label\n"):
        r = env.run(["-d"], extra={"FAKE_FZF_RAW": raw.hex()})
        check(r.code == 1 and len(env.records()) == 2, (raw, r))


@scenario("delete the selected record")
def _(env):
    env.save(b"keep", b"K")
    env.save(b"drop", b"D")
    r = env.pick(["-d"], b"drop")
    check(r.code == 0 and b'Deleted "drop".' in r.err, r)
    check([env.decrypt(os.path.join(env.secrets, n)) for n in env.records()] == [b"keep\nK"], env.records())


@scenario("rename: success, same name, collision")
def _(env):
    env.save(b"old", b"value\n")
    env.save(b"taken", b"T")
    path_before = env.records()
    r = env.pick(["-r"], b"old", stdin=b"new name\n")
    check(r.code == 0 and b'Renamed "old" to "new name".' in r.err and b"New secret name: " in r.err, r)
    check(env.records() == path_before, "rename must keep the file location")
    r, clip = env.reveal(b"new name")
    check(r.code == 0 and clip == b"value\n", r)
    r = env.pick(["-r"], b"new name", stdin=b"new name\n")
    check(r.code == 0 and b'Secret is already named "new name".' in r.err, r)
    r = env.pick(["-r"], b"new name", stdin=b"taken\n")
    check(is_error(r, b'secret "taken" already exists'), r)
    r = env.pick(["-r"], b"new name", stdin=b"bad\tname\n")
    check(is_error(r, b"must not contain tabs or newlines"), r)


@scenario("legacy delimiter names and paths in the picker")
def _(env):
    env.init_store()
    env.put_record("a.age", b"tab\tname\nTAB")
    env.put_record("b.age", b"ordinary\nORD")
    env.put_record("with\nnewline.age", b"lf path\nLF")
    if env.impl == "go":
        r = env.pick(["--timeout=0"], b"tab")
        check(r.code == 1, r)
        note_difference("legacy delimiters", env.impl, "baseline cannot resolve a tab-bearing name or LF-bearing path")
        return
    r = env.pick(["--timeout=0"], b"tab\\tname")
    check(r.code == 0 and env.get_clip() == b"TAB", r)
    r = env.pick(["--timeout=0"], b"lf path")
    check(r.code == 0 and env.get_clip() == b"LF", r)
    r = env.pick(["-d"], b"lf path")
    check(r.code == 0 and sorted(env.records()) == ["a.age", "b.age"], (r, env.records()))
    note_difference("legacy delimiters", env.impl, "picker resolves legacy tab names and LF paths")


@scenario("delimiter names and their backslash spellings are shown differently",
          not_for={"go": "Go 1.1.0 picker cannot represent tab-bearing names; checks the Haskell labels"})
def _(env):
    # Raw tab / CR names next to names spelled with a literal backslash-t /
    # backslash-r: each is shown with its own label, can be picked by it,
    # and a mutation of one leaves its neighbour intact.
    env.init_store()
    pairs = [(b"a\tb", b"TAB"), (b"a\\tb", b"BACKSLASH-T"), (b"c\rd", b"CR"), (b"c\\rd", b"BACKSLASH-R")]
    files = {}
    for i, (name, value) in enumerate(pairs):
        files[name] = env.put_record(f"r{i}.age", name + b"\n" + value)
    labels = {b"a\tb": b"a\\tb", b"a\\tb": b"a\\\\tb", b"c\rd": b"c\\rd", b"c\\rd": b"c\\\\rd"}
    for name, value in pairs:
        open(env.fzf_log, "wb").close()
        r = env.pick(["--timeout=0"], labels[name])
        check(r.code == 0 and env.get_clip() == value, ("pick by its own label", name, r))
        shown = [row.split(b"\t", 1)[1] for row in open(env.fzf_log, "rb").read().split(b"\n") if row]
        check(sorted(shown) == sorted(labels.values()), ("four distinct labels offered", shown))
    # Delete the backslash-t name: the tab name stays.
    r = env.pick(["-d"], labels[b"a\\tb"])
    check(r.code == 0 and not os.path.exists(files[b"a\\tb"]) and env.decrypt(files[b"a\tb"]) == b"a\tb\nTAB", ("delete one of the pair", r))
    # Rename the CR name: the backslash-r name stays.
    r = env.pick(["-r"], labels[b"c\rd"], stdin=b"renamed\n")
    check(r.code == 0 and env.decrypt(files[b"c\\rd"]) == b"c\\rd\nBACKSLASH-R", ("rename one of the pair", r))
    r, clip = env.reveal(b"renamed")
    check(r.code == 0 and clip == b"CR", ("renamed record keeps its value", r))


@scenario("identical labels select distinct records",
          not_for={"go": "Go 1.1.0 picker resolves rows by label; checks the Haskell row identity"})
def _(env):
    env.init_store()
    env.put_record("a.age", b"same\nFIRST")
    env.put_record("b.age", b"same\nSECOND")
    r = env.pick(["--timeout=0"], b"same", index=1)
    check(r.code == 0, r)
    first = env.get_clip()
    r = env.pick(["--timeout=0"], b"same", index=0)
    check(r.code == 0 and {first, env.get_clip()} == {b"FIRST", b"SECOND"}, r)


@scenario("stale selection: same name replaced during the picker wait")
def _(env):
    env.save(b"target", b"original")
    env.save(b"other", b"O")
    path = os.path.join(env.secrets, [n for n in env.records() if env.decrypt(os.path.join(env.secrets, n)) == b"target\noriginal"][0])
    ready = os.path.join(env.dir, "ready")
    go_on = os.path.join(env.dir, "go")
    extra = {"FAKE_FZF_PICK": b"target".hex(), "FAKE_FZF_READY": ready, "FAKE_FZF_WAIT_FOR": go_on}
    p = subprocess.Popen([env.binary, "-d"], env=dict(env.env, **extra), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=env.dir)
    for _ in range(200):
        if os.path.exists(ready):
            break
        time.sleep(0.05)
    # Replace the selected entry with a same-name record holding new bytes.
    ct = subprocess.run([ARGS.age, "-e", "-r", env.recipient()], input=b"target\nreplacement", capture_output=True, check=True).stdout
    tmp = path + ".tmp"
    open(tmp, "wb").write(ct)
    os.rename(tmp, path)
    open(go_on, "w").close()
    out, err = p.communicate(timeout=30)
    if env.impl == "go":
        check(p.returncode == 0 and not os.path.exists(path), (p.returncode, err))
        note_difference("stale selection", env.impl, "baseline deletes the replacement")
    else:
        check(p.returncode == 1 and b"changed after it was selected" in err, (p.returncode, err))
        check(env.decrypt(path) == b"target\nreplacement", "replacement must stay recoverable")
        note_difference("stale selection", env.impl, "stale picker selection refused before mutation")


@scenario("real fzf in a terminal: select and cancel")
def _(env):
    import pty
    env.use_real_fzf()
    env.save(b"first", b"1")
    env.save(b"second", b"2")

    def drive(steps, args):
        """steps: list of (bytes to send, screen text to wait for first)."""
        import fcntl, select, struct, termios
        pid, fd = pty.fork()
        if pid == 0:
            fcntl.ioctl(0, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 80, 0, 0))
            os.chdir(env.dir)
            os.execve(env.binary, [env.binary, *args], dict(env.env, TERM="xterm", FZF_DEFAULT_OPTS=""))
        deadline = time.time() + 20
        pending = list(steps)
        buf = b""
        mark = 0
        while time.time() < deadline:
            try:
                rl, _, _ = select.select([fd], [], [], 0.1)
                if rl:
                    buf += os.read(fd, 4096)
                if pending and pending[0][1] in buf[mark:]:
                    keys, _ = pending.pop(0)
                    mark = len(buf)
                    os.write(fd, keys)
                done, status = os.waitpid(pid, os.WNOHANG)
                if done:
                    return os.waitstatus_to_exitcode(status), buf
            except OSError:
                # EIO: the terminal closed because the child exited.
                _, status = os.waitpid(pid, 0)
                return os.waitstatus_to_exitcode(status), buf
        os.kill(pid, signal.SIGKILL)
        _, status = os.waitpid(pid, 0)
        return None, buf

    env.set_clip(b"before")
    code, out = drive([(b"second", b"2/2"), (b"\r", b"1/2")], ["--timeout=0"])
    check(code == 0 and env.get_clip() == b"2", (code, env.get_clip(), env.tool_log(), out[-300:]))
    env.set_clip(b"before")
    code, out = drive([(b"\x1b", b"2/2")], ["--timeout=0"])
    check(code == 1 and env.get_clip() == b"before", (code, out[-300:]))


# --------------------------------------------------------------------------
# Scenarios: cleaner

@scenario("cleaner clears a match after the parent exits and keeps a change")
def _(env):
    env.save(b"n", b"secret\n")
    env.set_clip(b"")
    start = time.time()
    r = env.run(["--timeout=1", "n"])
    took = time.time() - start
    check(r.code == 0 and b"Clipboard will be cleared in 1s." in r.err and took < 1.0, (r, took))
    check(env.get_clip() == b"secret\n", "copied")
    time.sleep(2.5)
    check(env.get_clip() == b"", "cleared")
    r = env.run(["--timeout=1", "n"])
    env.set_clip(b"new contents")
    time.sleep(2.5)
    check(env.get_clip() == b"new contents", "kept")


@scenario("no plaintext staging on disk during reveal")
def _(env):
    env.save(b"n", b"distinctive-marker-91c2")
    roots = (env.dir, "/tmp")  # /tmp entries under the harness scratch are skipped
    before = snapshot_files(*roots)
    r = env.run(["--timeout=1", "n"])
    check(r.code == 0, r)
    mid = snapshot_files(*roots)
    created = sorted(set(mid) - set(before) - {env.clip, env.log})
    leaked = [p for p in mid if p not in (env.clip,) and contains(p, b"distinctive-marker-91c2")]
    time.sleep(2.0)
    if env.impl == "go":
        check(any(os.path.basename(p).startswith("himitsu-bako-clear-") for p in created), created)
        note_difference("plaintext staging", env.impl, "baseline stages the revealed value in a temporary file")
    else:
        check(created == [] and leaked == [], (created, leaked))


class CreationWatch:
    """Record every file created or moved into the watched trees (inotify),
    including files that are removed again before anyone could look."""

    IN_CREATE, IN_MOVED_TO, IN_ISDIR = 0x100, 0x80, 0x40000000

    def __init__(self, *roots):
        import ctypes
        self.libc = ctypes.CDLL(None, use_errno=True)
        self.fd = self.libc.inotify_init1(os.O_NONBLOCK | os.O_CLOEXEC)
        check(self.fd >= 0, "inotify unavailable")
        self.wds = {}
        for root in roots:
            for d, dirs, _ in os.walk(root):
                if (d + "/").startswith(ARGS.scratch.rstrip("/") + "/") and root == "/tmp":
                    continue
                self.add(d)
        self.events = []

    def add(self, d):
        wd = self.libc.inotify_add_watch(self.fd, d.encode(), self.IN_CREATE | self.IN_MOVED_TO)
        if wd >= 0:
            self.wds[wd] = d

    def collect(self):
        import struct
        while True:
            try:
                data = os.read(self.fd, 65536)
            except BlockingIOError:
                return self.events
            i = 0
            while i < len(data):
                wd, mask, _, length = struct.unpack_from("iIII", data, i)
                name = data[i + 16:i + 16 + length].rstrip(b"\0").decode(errors="replace")
                i += 16 + length
                path = os.path.join(self.wds.get(wd, "?"), name)
                self.events.append(path)
                if mask & self.IN_ISDIR:
                    self.add(path)

    def close(self):
        os.close(self.fd)


@scenario("no file is created during a reveal, its handoff, a fault or a cancellation")
def _(env):
    env.save(b"n", b"handoff-marker-4c2f")
    for f in (env.log, env.fzf_log):
        open(f, "a").close()
    allowed = set()  # every fake-tool output file exists before watching

    def watched(action):
        w = CreationWatch(env.dir, "/tmp")
        try:
            action()
            return w.collect()
        finally:
            w.close()

    # Positive control: a file created and removed before return is seen.
    def transient():
        subprocess.run([ARGS.python, "-c", (
            "import os\n"
            f"p = os.path.join({env.dir!r}, 'transient-marker')\n"
            "open(p, 'w').write('handoff-marker-4c2f')\n"
            "os.unlink(p)\n")], check=True)
    seen = watched(transient)
    check(any(p.endswith("transient-marker") for p in seen), ("detector control", seen))
    # Successful reveal through the cleaner's handoff and clear.
    def success():
        r = env.run(["--timeout=1", "n"])
        check(r.code == 0 and b"Clipboard will be cleared in 1s." in r.err, r)
        deadline = time.time() + 10
        while time.time() < deadline and env.get_clip() != b"":
            time.sleep(0.05)
        check(env.get_clip() == b"", "cleared")
    created = [p for p in watched(success) if p not in allowed]
    if env.impl == "go":
        check(any("himitsu-bako-clear-" in p for p in created), created)
        note_difference("plaintext staging (inotify)", env.impl, "baseline creates a temporary file for its cleaner")
        return
    check(created == [], ("files created during a successful reveal", created))
    # Fault: the writer fails after reading the value.
    def fault():
        r = env.run(["--timeout=5", "n"], extra={"FAKE_FAIL_wl_copy": "1"})
        check(r.code == 1, r)
    created = watched(fault)
    check(created == [], ("files created during a failed write", created))
    # Cancellation: the CLI is terminated while the value is in flight.
    env.add_tool("wl-copy", "import time\ntime.sleep(3)\n" + FAKE_CLIP_WRITER)
    def cancel():
        p = env.spawn(["--timeout=5", "n"])
        time.sleep(0.5)
        p.send_signal(signal.SIGTERM)
        p.wait(timeout=10)
        check(p.returncode == -signal.SIGTERM, p.returncode)
        time.sleep(3)
    created = watched(cancel)
    check(created == [], ("files created around a cancellation", created))


def snapshot_files(*roots):
    out = set()
    for root in roots:
        for d, _, files in os.walk(root):
            if root == "/tmp" and (d + "/").startswith(ARGS.scratch.rstrip("/") + "/"):
                continue
            out.update(os.path.join(d, f) for f in files)
    return sorted(out)


def contains(path, marker):
    try:
        return marker in open(path, "rb").read()
    except OSError:
        return False


@scenario("leak detector positive control")
def _(env):
    marker = b"distinctive-marker-91c2"
    probe = os.path.join(env.dir, "probe")
    open(probe, "wb").write(marker)
    check(contains(probe, marker), "detector must find a planted marker")


# --------------------------------------------------------------------------
# Scenarios: partial transfers, custody and interruption

PARTIAL_WRITER = """
data = os.read(0, 1)  # unbuffered: consume exactly one byte
with open(os.environ['FAKE_CLIP'], 'wb') as f:
    f.write(data)
sys.exit(0)
"""

FAKE_AGE = """
import subprocess, time
mode = os.environ.get('FAKE_AGE_MODE', '')
real = os.environ['REAL_AGE']
def hold(prefix):
    ready, go = os.environ.get(prefix + '_READY'), os.environ.get(prefix + '_GO')
    if ready and go:
        open(ready, 'a').write(str(os.getpid()) + '\\n')
        while not os.path.exists(go):
            time.sleep(0.02)
events = os.environ.get('FAKE_AGE_EVENT_LOG')
def event(text):
    if events:
        with open(events, 'a') as f:  # one O_APPEND line per event: safe under concurrency
            f.write(text + '\\n')
if '--decrypt' in sys.argv[1:]:
    target = os.path.basename(sys.argv[-1])
    if target in os.environ.get('FAKE_AGE_FAIL_PATHS', '').split(','):
        sys.stdin.buffer.read()
        event('fail ' + target)
        sys.stderr.write('age: error: read failure injected by the test\\n')
        sys.exit(1)
    if target in os.environ.get('FAKE_AGE_HOLD_PATHS', '').split(','):
        open(os.environ['FAKE_AGE_HOLD_LOG'], 'a').write(str(os.getpid()) + '\\n')
        time.sleep(60)
    tally = os.environ.get('FAKE_AGE_DECRYPT_LOG')
    if tally:
        with open(tally, 'a') as f:  # one O_APPEND line per run: safe under concurrency
            f.write('d\\n')
        if os.environ.get('FAKE_AGE_EXIT_AFTER_TALLY'):
            sys.exit(int(os.environ['FAKE_AGE_EXIT_AFTER_TALLY']))
    hold('FAKE_AGE_HOLD_DECRYPT')
    if events:
        # Run the real age as a child (same standard streams) so its result
        # can be recorded: 'ok NAME' proves a completed good read.
        event('start ' + target)
        code = subprocess.run([real] + sys.argv[1:]).returncode
        event(('ok ' if code == 0 else 'exit%d ' % code) + target)
        sys.exit(code)
if '--encrypt' in sys.argv[1:] or '-e' in sys.argv[1:]:
    event('encrypt')
    hold('FAKE_AGE_HOLD_ENCRYPT')
    if mode == 'encrypt-partial-success':
        os.read(0, 1)
        sys.stdout.buffer.write(b'age-encryption.org/v1\\n-> X25519 partial\\n')
        sys.exit(0)
    if mode == 'encrypt-garbage-success':
        sys.stdin.buffer.read()
        sys.stdout.buffer.write(b'age-encryption.org/v1\\n-> X25519 garbage\\n')
        sys.exit(0)
    if mode == 'encrypt-fail':
        sys.stdin.buffer.read()
        sys.stdout.buffer.write(b'age-encryption.org/v1\\n-> X25519 partial\\n')
        sys.exit(1)
os.execv(real, [real] + sys.argv[1:])
"""


@scenario("early-success partial clipboard writer is not a successful reveal")
def _(env):
    big = bytes(range(256)) * 8125  # 2,080,000 bytes
    env.save(b"big", big)
    env.save(b"small", b"0123456789")
    # Complete positive control first.
    r = env.run(["--timeout=5", "big"])
    check(r.code == 0 and env.get_clip() == big and b"Clipboard will be cleared" in r.err, r)
    time.sleep(0.2)
    env.add_tool("wl-copy", PARTIAL_WRITER)
    for name in (b"big", b"small"):
        open(env.log, "w").close()
        r = env.run(["--timeout=5", os.fsdecode(name)])
        if env.impl == "go":
            check(r.code == 0, r)
        else:
            check(r.code == 1 and b"Clipboard will be cleared" not in r.err, (name, r))
            check(not any(l.startswith("wl-paste") for l in env.tool_log()), env.tool_log())
    if env.impl == "go":
        note_difference("partial clipboard writer", env.impl, "baseline reports success for an incomplete transfer")


@scenario("failed or partial encryption publishes nothing and keeps prior data",
          not_for={"go": "Go 1.1.0 encrypts in process; faults are injected through the age executable"})
def _(env):
    env.save(b"keep", b"original value")
    before = {n: open(os.path.join(env.secrets, n), "rb").read() for n in env.records()}
    env.remove_tool("age")
    env.add_tool("age", FAKE_AGE)
    env.env["REAL_AGE"] = ARGS.age
    for mode in ("encrypt-fail", "encrypt-partial-success", "encrypt-garbage-success"):
        for name in (b"keep", b"new"):
            r = env.save(name, b"replacement", extra={"FAKE_AGE_MODE": mode})
            check(r.code == 1 and b"Saved" not in r.err, (mode, name, r))
            after = {n: open(os.path.join(env.secrets, n), "rb").read() for n in env.records()}
            check(after == before, (mode, name, sorted(after)))
            leftovers = [n for n in os.listdir(env.secrets) + os.listdir(env.store) if n.startswith(".himitsu-bako-")]
            check(leftovers == [], leftovers)
    r, clip = env.reveal(b"keep")
    check(r.code == 0 and clip == b"original value", r)


@scenario("stage-like names are not ours: a failed save preserves linked old data")
def _(env):
    env.init_store()
    stage_like = ".himitsu-bako-ABCDEFGH.stage"
    target = env.put_record(stage_like, b"old\nonly copy")
    os.symlink(stage_like, os.path.join(env.secrets, "link.age"))
    root_like = os.path.join(env.store, ".himitsu-bako-ZYXWVUTS.stage")
    open(root_like, "wb").write(b"unrelated")
    r, clip = env.reveal(b"old")
    check(r.code == 0 and clip == b"only copy", r)
    r = env.save(b"", b"value")
    check(r.code == 1, r)
    r = env.save(b"another", b"value")
    check(r.code == 0, r)
    check(os.path.exists(target) and os.path.exists(root_like), "stage-like entries removed")
    r, clip = env.reveal(b"old")
    check(r.code == 0 and clip == b"only copy", ("old record lost", r))


@scenario("interruption at the save prompt ends by the same signal")
def _(env):
    env.save(b"first", b"v")  # identity exists
    for sig in (signal.SIGINT, signal.SIGTERM):
        p = subprocess.Popen([env.binary, "-s"], env=env.env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=env.dir)
        deadline = time.time() + 10
        err = b""
        os.set_blocking(p.stderr.fileno(), False)
        while time.time() < deadline and b"Secret name: " not in err:
            try:
                chunk = p.stderr.read()
                if chunk:
                    err += chunk
            except BlockingIOError:
                pass
            time.sleep(0.02)
        p.send_signal(sig)
        p.wait(timeout=10)
        check(p.returncode == -sig, (sig, p.returncode, err))
    leftovers = [n for n in os.listdir(env.secrets) + os.listdir(env.store) if n.startswith(".himitsu-bako-")]
    check(leftovers == [] and len(env.records()) == 1, (leftovers, env.records()))
    r, clip = env.reveal(b"first")
    check(r.code == 0 and clip == b"v", r)


# --------------------------------------------------------------------------
# Scenarios: store safety (H3)

def wait_for(path, timeout=15):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if os.path.exists(path):
            return True
        time.sleep(0.02)
    return False


def mode_of(path):
    return stat.S_IMODE(os.stat(path).st_mode)


def go_reveal(env, name):
    """Recover a value with the pinned Go baseline, if it is part of the run."""
    go = ARGS.impls.get("go")
    if not go:
        return None
    env.set_clip(b"")
    p = subprocess.run([go, "--timeout=0", os.fsdecode(name)], env=env.env, capture_output=True, timeout=30, cwd=env.dir)
    return env.get_clip() if p.returncode == 0 else ("error", p.returncode, p.stderr)


def snapshot_store(env):
    out = {}
    for d, dirs, files in os.walk(env.store):
        for n in dirs + files:
            p = os.path.join(d, n)
            st = os.lstat(p)
            if stat.S_ISLNK(st.st_mode):
                out[p] = ("link", os.readlink(p))
            elif stat.S_ISREG(st.st_mode):
                out[p] = ("file", stat.S_IMODE(st.st_mode), open(p, "rb").read())
            elif stat.S_ISDIR(st.st_mode):
                out[p] = ("dir", stat.S_IMODE(st.st_mode))
            else:
                out[p] = ("other", stat.S_IFMT(st.st_mode))
    return out


@scenario("recipient refresh: missing and stale files are rewritten from the identity")
def _(env):
    env.save(b"a", b"1")
    rec = os.path.join(env.store, "recipient.txt")
    os.unlink(rec)
    r, clip = env.reveal(b"a")
    check(r.code == 0 and clip == b"1" and not os.path.exists(rec), "reveal must not need the recipient")
    check(env.save(b"b", b"2").code == 0, "save without recipient")
    check(open(rec).read() == env.recipient() + "\n", "recipient recreated")
    open(rec, "w").write("age1stale\n")
    check(env.save(b"c", b"3").code == 0, "save with stale recipient")
    check(open(rec).read() == env.recipient() + "\n", "stale recipient replaced")
    check(mode_of(rec) == 0o600, oct(mode_of(rec)))


@scenario("special recipient or identity entries fail safely without blocking")
def _(env):
    env.save(b"dup", b"one")
    env.put_record("zz.age", b"dup\nold")
    before = snapshot_store(env)
    rec = os.path.join(env.store, "recipient.txt")
    os.unlink(rec)
    os.mkfifo(rec, 0o600)
    r, clip = env.reveal(b"dup")
    check(r.code == 0 and clip == b"one", ("reveal with FIFO recipient", r))
    try:
        r = env.save(b"dup", b"two")
    except subprocess.TimeoutExpired:
        if env.impl == "go":
            note_difference("FIFO recipient", env.impl, "baseline save blocks opening a FIFO recipient")
            return
        raise CheckFailed("save blocked on a FIFO recipient")
    if env.impl == "go":
        note_difference("FIFO recipient", env.impl, f"baseline save exit {r.code}")
        return
    check(r.code == 1 and b"not a regular file" in r.err, r)
    after = snapshot_store(env)
    after.pop(rec)
    before.pop(rec)
    check(after == before, "nothing published or cleaned up")
    os.unlink(rec)
    ident = env.identity()
    os.rename(ident, ident + ".aside")
    os.mkfifo(ident, 0o600)
    for args, stdin in ((["--timeout=0", "dup"], b""), (["-s"], b"x\n")):
        try:
            r = env.run(args, stdin=stdin, timeout=10)
        except subprocess.TimeoutExpired:
            raise CheckFailed(f"{args} blocked on a FIFO identity")
        check(r.code == 1 and b"not a regular file" in r.err, (args, r))
    os.unlink(ident)
    os.rename(ident + ".aside", ident)


@scenario("special ciphertext entries are skipped without blocking; links to records work")
def _(env):
    env.init_store()
    os.mkfifo(os.path.join(env.secrets, "a-fifo.age"), 0o600)
    os.symlink("a-fifo.age", os.path.join(env.secrets, "b-link-to-fifo.age"))
    os.mkdir(os.path.join(env.secrets, "c-dir.age"))
    real = env.put_record("target.bin", b"linked\nL")
    os.symlink("target.bin", os.path.join(env.secrets, "d-link.age"))
    env.put_record("e.age", b"plain\nP")
    if env.impl == "go":
        note_difference("special ciphertext entries", env.impl, "baseline opens matching special files (can block)")
        baseline_observation_only()
        return
    for name, want in ((b"plain", b"P"), (b"linked", b"L")):
        r, clip = env.reveal(name)
        check(r.code == 0 and clip == want, (name, r))
    r = env.pick(["--timeout=0"], b"plain")
    check(r.code == 0 and env.get_clip() == b"P", r)
    for n in ("a-fifo.age", "b-link-to-fifo.age", "c-dir.age"):
        check(f'skipping unreadable secret file "{os.path.join(env.secrets, n)}"'.encode() in r.err, (n, r.err))
    r = env.save(b"plain", b"P2")
    check(r.code == 0, r)
    r = env.save(b"another", b"A")
    check(r.code == 0, ("lock released after scan", r))
    check(open(real, "rb").read() != b"" and env.decrypt(real) == b"linked\nL", "link target untouched")


@scenario("permissive owned directories are tightened before the first file")
def _(env):
    os.makedirs(env.secrets)
    os.chmod(env.store, 0o755)
    os.chmod(env.secrets, 0o755)
    if env.impl == "haskell":
        env.use_fake_age()
        ready, go_on = os.path.join(env.dir, "enc-ready"), os.path.join(env.dir, "enc-go")
        env.set_clip(b"v")
        p = env.spawn(["-s"], stdin=b"n\n", extra={"FAKE_AGE_HOLD_ENCRYPT_READY": ready, "FAKE_AGE_HOLD_ENCRYPT_GO": go_on})
        check(wait_for(ready), "encryption never started")
        check(mode_of(env.store) == 0o700 and mode_of(env.secrets) == 0o700, "dirs private before publication")
        stages = [n for n in os.listdir(env.secrets) if n.startswith(".himitsu-bako-")]
        check(len(stages) == 1 and mode_of(os.path.join(env.secrets, stages[0])) == 0o600, stages)
        check(mode_of(env.identity()) == 0o600, "identity private")
        open(go_on, "w").close()
        out, err = p.communicate(timeout=30)
        check(p.returncode == 0, err)
    else:
        check(env.save(b"n", b"v").code == 0, "go save")
        check(mode_of(env.store) == 0o700 and mode_of(env.secrets) == 0o700, "go chmods")
    r, clip = env.reveal(b"n")
    check(r.code == 0 and clip == b"v", r)


@scenario("a held candidate stage is invisible; a leading-dot legacy record is visible",
          not_for={"go": "Go 1.1.0 has no stage protocol"})
def _(env):
    env.save(b"existing", b"E")
    env.put_record(".legacy.age", b"legacy\nG")
    env.use_fake_age()
    ready, go_on = os.path.join(env.dir, "enc-ready"), os.path.join(env.dir, "enc-go")
    env.set_clip(b"held value")
    p = env.spawn(["-s"], stdin=b"held\n", extra={"FAKE_AGE_HOLD_ENCRYPT_READY": ready, "FAKE_AGE_HOLD_ENCRYPT_GO": go_on})
    check(wait_for(ready), "encryption never started")
    stages = [n for n in os.listdir(env.secrets) if n.startswith(".himitsu-bako-")]
    check(len(stages) == 1, stages)
    r, clip = env.reveal(b"legacy")
    check(r.code == 0 and clip == b"G", r)
    r, _ = env.reveal(b"held")
    check(is_error(r, b"was not found"), r)
    r = env.pick(["--timeout=0"], b"legacy")
    rows = open(env.fzf_log, "rb").read()
    check(r.code == 0 and b"held" not in rows and stages[0].encode() not in rows and b"legacy" in rows, (r, rows))
    go_bin = ARGS.impls.get("go")
    if go_bin:
        r2 = subprocess.run([go_bin, "--timeout=0", "legacy"], env=env.env, capture_output=True, timeout=30)
        check(r2.returncode == 0, ("Go reads the legacy dotted record", r2.stderr))
    open(go_on, "w").close()
    out, err = p.communicate(timeout=30)
    check(p.returncode == 0 and not [n for n in os.listdir(env.secrets) if n.startswith(".himitsu-bako-")], err)


@scenario("redirected managed directories: private targets used as is, permissive ones refused")
def _(env):
    for which in ("root", "secrets"):
        base = os.path.join(env.dir, which + "-target")
        for perm in (0o700, 0o755):
            target = f"{base}-{oct(perm)}"
            os.makedirs(target)
            os.chmod(target, perm)
            store = os.path.join(env.dir, f"store-{which}-{oct(perm)}")
            if which == "root":
                os.symlink(target, store)
            else:
                os.makedirs(store, mode=0o700)
                os.symlink(target, os.path.join(store, "secrets"))
                if perm == 0o700:
                    # A redirected secrets directory needs an existing private identity.
                    key = subprocess.run([ARGS.age_keygen], capture_output=True, check=True).stdout
                    fd = os.open(os.path.join(store, "identity.txt"), os.O_WRONLY | os.O_CREAT, 0o600)
                    os.write(fd, [l for l in key.splitlines() if l.startswith(b"AGE-SECRET-KEY-1")][0] + b"\n")
                    os.close(fd)
            env.set_clip(b"v")
            r = env.run(["-s"], stdin=b"n\n", extra={"SECRET_STORE_DIR": store})
            if env.impl == "go":
                continue
            check(mode_of(target) == perm, (which, oct(perm), "target mode changed"))
            if perm == 0o700:
                check(r.code == 0, (which, r))
            else:
                check(r.code == 1 and b"not private" in r.err, (which, r))
                check(os.listdir(target) == [], (which, os.listdir(target)))
    if env.impl == "go":
        note_difference("redirected permissive directory", env.impl, "baseline chmods through the redirect and saves")
        baseline_observation_only()


@scenario("case-distinct entries: a dependent alias blocks deletion, an independent one does not")
def _(env):
    env.init_store()
    env.put_record("A.age", b"upper\nU")
    os.symlink("A.age", os.path.join(env.secrets, "a.age"))
    env.put_record("B.age", b"bee\nB1")
    env.put_record("b.age", b"other bee\nB2")
    # Picker rows sort by name, then path: "A.age" comes before "a.age".
    r = env.pick(["-d"], b"upper", index=0)
    if env.impl == "go":
        note_difference("case-distinct dependent", env.impl, f"baseline delete exit {r.code}")
        baseline_observation_only()
        return
    check(r.code == 1 and b"depends on" in r.err, r)
    check(os.path.isfile(os.path.join(env.secrets, "A.age")) and os.path.islink(os.path.join(env.secrets, "a.age")), "both kept")
    r = env.pick(["-d"], b"bee")
    check(r.code == 0 and not os.path.exists(os.path.join(env.secrets, "B.age")), r)
    check(env.decrypt(os.path.join(env.secrets, "b.age")) == b"other bee\nB2", "independent case-distinct entry intact")


@scenario("managed directory spellings: a redirect is never tightened, an owned directory is",
          not_for={"go": "checks Haskell directory hardening; Go 1.1.0 behaviour is covered as DIFF by the redirected-directory scenario"})
def _(env):
    for spelling in ("", "/", "/.", "/./"):
        for perm in (0o755, 0o700):
            tag = f"{oct(perm)}{spelling.replace('/', 's').replace('.', 'd')}"
            target = os.path.join(env.dir, f"target-{tag}")
            os.makedirs(target)
            os.chmod(target, perm)
            link = os.path.join(env.dir, f"link-{tag}")
            os.symlink(target, link)
            env.set_clip(b"v")
            r = env.run(["-s"], stdin=b"n\n", extra={"SECRET_STORE_DIR": link + spelling})
            check(mode_of(target) == perm, ("redirect target mode changed", spelling, oct(perm), oct(mode_of(target))))
            if perm == 0o755:
                check(r.code == 1 and b"not private" in r.err and os.listdir(target) == [], (spelling, r))
            else:
                check(r.code == 0, ("private redirect", spelling, r))
        # A redirect followed by "..": the store is the lexical base, never
        # the physical parent of the link's target.
        base = os.path.join(env.dir, f"base-{len(spelling)}")
        phys = os.path.join(env.dir, f"phys-{len(spelling)}")
        os.makedirs(os.path.join(phys, "other"))
        os.makedirs(base)
        os.chmod(phys, 0o755)
        os.chmod(base, 0o755)
        os.symlink(os.path.join(phys, "other"), os.path.join(base, "link"))
        env.set_clip(b"v")
        r = env.run(["-s"], stdin=b"n\n", extra={"SECRET_STORE_DIR": os.path.join(base, "link", "..") + spelling})
        check(r.code == 0 and mode_of(base) == 0o700 and os.path.isfile(os.path.join(base, "identity.txt"))
              and os.path.isdir(os.path.join(base, "secrets")), ("lexical base used", spelling, r))
        check(mode_of(phys) == 0o755 and sorted(os.listdir(phys)) == ["other"] and os.listdir(os.path.join(phys, "other")) == [],
              ("physical parent untouched", spelling))
        ordinary = os.path.join(env.dir, f"ordinary-{len(spelling)}")
        os.makedirs(ordinary)
        os.chmod(ordinary, 0o755)
        env.set_clip(b"v")
        r = env.run(["-s"], stdin=b"n\n", extra={"SECRET_STORE_DIR": ordinary + spelling})
        check(r.code == 0 and mode_of(ordinary) == 0o700, ("ordinary directory hardened", spelling, r))


@scenario("a directory that cannot be made private is refused with data intact")
def _(env):
    ro = ARGS.ro_store
    check(bool(ro), "required read-only fixture missing (run through tests/cli/run-isolated.sh)")
    env.env["SECRET_STORE_DIR"] = ro
    env.store = ro
    before = snapshot_store(env)
    r, clip = env.reveal(b"fixture")
    check(r.code == 0 and clip == b"read-only fixture value", ("read access preserved", r))
    env.set_clip(b"new")
    r = env.run(["-s"], stdin=b"fixture\n")
    if env.impl == "haskell":
        check(r.code == 1 and b"not private" in r.err, r)
    else:
        check(r.code != 0, r)
    check(snapshot_store(env) == before, "store changed")


@scenario("recipient aliases: forward aliases never change the identity; reverse dependencies refused")
def _(env):
    env.save(b"old", b"recoverable")
    ident = env.identity()
    rec = os.path.join(env.store, "recipient.txt")
    key_bytes = open(ident, "rb").read()
    for kind in ("hard", "symbolic"):
        os.unlink(rec)
        if kind == "hard":
            os.link(ident, rec)
        else:
            os.symlink("identity.txt", rec)
        r = env.save(b"new-" + kind.encode(), b"x")
        if env.impl == "go":
            if open(ident, "rb").read() != key_bytes:
                note_difference("recipient alias", env.impl, f"baseline truncated the identity through a {kind} recipient alias")
                baseline_observation_only()
                return
            continue
        check(open(ident, "rb").read() == key_bytes and os.path.isfile(ident), (kind, "identity changed"))
        if env.impl == "haskell":
            check(r.code == 0 and not os.path.islink(rec) and open(rec).read() == env.recipient() + "\n", (kind, r))
            g = go_reveal(env, b"old")
            check(g in (None, b"recoverable"), ("Go recovers the old record", kind, g))
    if env.impl == "go":
        note_difference("recipient alias", env.impl, "baseline truncates through the alias (identity overwritten)")
        baseline_observation_only()
        return
    # Reverse: the identity entry depends on the recipient entry.
    os.unlink(rec)
    os.rename(ident, rec)
    os.symlink("recipient.txt", ident)
    rec_bytes = open(rec, "rb").read()
    r = env.save(b"another", b"y")
    check(r.code == 1 and b"depends on it through a link" in r.err, r)
    check(open(rec, "rb").read() == rec_bytes and os.path.islink(ident), "recipient entry preserved")
    r, clip = env.reveal(b"old")
    check(r.code == 0 and clip == b"recoverable", r)
    os.unlink(ident)
    os.rename(rec, ident)
    # Reverse: a managed ciphertext entry depends on the recipient entry.
    path = os.path.join(env.secrets, env.records()[0])
    payload = open(path, "rb").read()
    os.unlink(path)
    open(rec, "wb").write(payload)
    os.symlink(os.path.join("..", "recipient.txt"), path)
    r = env.save(b"third", b"z")
    check(r.code == 1 and b"depends on it through a link" in r.err, r)
    check(open(rec, "rb").read() == payload, "ciphertext behind the recipient entry preserved")


@scenario("symbolic dependents block rename and delete; hard links stay independent")
def _(env):
    env.init_store()
    env.put_record("a.age", b"base\nA")
    os.symlink("a.age", os.path.join(env.secrets, "b.age"))
    env.put_record("d.age", b"solo\nD")
    os.link(os.path.join(env.secrets, "d.age"), os.path.join(env.secrets, "c-hard.bak"))
    before = open(os.path.join(env.secrets, "a.age"), "rb").read()
    r = env.pick(["-r"], b"base", stdin=b"renamed\n")
    if env.impl == "go":
        note_difference("symbolic dependents", env.impl, "baseline rewrites the target and changes its dependent")
        baseline_observation_only()
        return
    check(r.code == 1 and b"depends on" in r.err, r)
    r = env.pick(["-d"], b"base")
    check(r.code == 1 and b"depends on" in r.err, r)
    check(open(os.path.join(env.secrets, "a.age"), "rb").read() == before and os.path.islink(os.path.join(env.secrets, "b.age")), "both preserved")
    r = env.pick(["-r"], b"solo", stdin=b"solo-renamed\n")
    check(r.code == 0, r)
    check(env.decrypt(os.path.join(env.secrets, "c-hard.bak")) == b"solo\nD", "independent hard link keeps old bytes")


@scenario("a dependency that cannot be observed refuses the change",
          not_for={"go": "Go 1.1.0 has no dependency scan"})
def _(env):
    # The readlink shim makes one symbolic link unreadable to the scan while
    # the file behind it stays readable. A chain that cannot be followed is
    # a failed scan, not a short chain: the change is refused and nothing is
    # written. Proven absence (a link to nothing) still allows changes.
    shim = ARGS.readlink_shim
    check(bool(shim), "required readlink shim missing (run through tests/cli/run-isolated.sh)")
    def fail_readlink(suffix):
        return {"LD_PRELOAD": shim, "HB_FAIL_READLINK": suffix}
    env.save(b"a", b"A")
    ident = env.identity()
    # Reverse identity dependency: identity.txt -> recipient.txt holding the key.
    rec = os.path.join(env.store, "recipient.txt")
    key = open(ident, "rb").read()
    os.unlink(rec)
    os.rename(ident, rec)
    os.symlink("recipient.txt", ident)
    r = env.save(b"b", b"B", extra=fail_readlink("/identity.txt"))
    check(r.code == 1 and b"dependencies are unknown" in r.err and open(rec, "rb").read() == key, ("unobservable identity chain", r))
    r = env.save(b"b", b"B")
    check(r.code == 1 and b"depends on it through a link" in r.err and open(rec, "rb").read() == key, ("control: observed chain refused", r))
    os.unlink(ident)
    os.rename(rec, ident)
    # Ciphertext dependency: link.age -> the record a save would replace.
    target = [n for n in env.records() if env.decrypt(os.path.join(env.secrets, n)) == b"a\nA"][0]
    os.symlink(target, os.path.join(env.secrets, "zz-link.age"))  # sorts after the record it depends on
    before = open(os.path.join(env.secrets, target), "rb").read()
    r = env.save(b"a", b"A2", extra=fail_readlink("/zz-link.age"))
    check(r.code == 1 and b"dependencies are unknown" in r.err and open(os.path.join(env.secrets, target), "rb").read() == before,
          ("unobservable record chain", r))
    r = env.save(b"a", b"A2")
    check(r.code == 1 and b"depends on" in r.err, ("control: observed record chain refused", r))
    os.unlink(os.path.join(env.secrets, "zz-link.age"))
    # A chain longer than the scan follows is unknown, not finished: a
    # record reaching the replaced record through 45 links refuses the save.
    chain_dir = os.path.join(env.store, "chain")
    os.makedirs(chain_dir)
    hops = 45
    for k in range(hops):
        nxt = os.path.join(chain_dir, f"l{k + 1}") if k + 1 < hops else os.path.join(env.secrets, target)
        os.symlink(nxt, os.path.join(chain_dir, f"l{k}"))
    os.symlink(os.path.join(chain_dir, "l0"), os.path.join(env.secrets, "zz-deep.age"))
    before = open(os.path.join(env.secrets, target), "rb").read()
    r = env.save(b"a", b"A3")
    check(r.code == 1 and b"dependencies are unknown" in r.err and open(os.path.join(env.secrets, target), "rb").read() == before,
          ("a chain beyond the limit", r))
    os.unlink(os.path.join(env.secrets, "zz-deep.age"))
    shutil.rmtree(chain_dir)
    # Proven absence: a link to nothing ends its chain; saves still work.
    os.symlink("missing-target.age", os.path.join(env.secrets, "dangling.age"))
    r = env.save(b"c", b"C", extra=fail_readlink("/does-not-match"))
    check(r.code == 0 and b"Saved" in r.err, ("dangling link (proven absent) does not block", r))
    r, clip = env.reveal(b"c")
    check(r.code == 0 and clip == b"C", r)


@scenario("incomplete duplicate cleanup keeps the commit and reports it",
          not_for={"go": "Go 1.1.0 has no duplicate retirement step"})
def _(env):
    env.init_store()
    env.put_record("a.age", b"dup\nfirst")
    env.put_record("b.age", b"dup\nsecond")
    os.symlink("b.age", os.path.join(env.secrets, "c.age"))
    r = env.save(b"dup", b"new")
    check(r.code == 0 and b"Saved" in r.err and b"could not be removed" in r.err, r)
    check(env.decrypt(os.path.join(env.secrets, "a.age")) == b"dup\nnew", "committed")
    check(env.decrypt(os.path.join(env.secrets, "b.age")) == b"dup\nsecond", "dependent duplicate kept")
    r, clip = env.reveal(b"dup")
    check(r.code == 0 and clip == b"new", r)


@scenario("a tool failure after earlier successful reads blocks publication and cleanup",
          not_for={"go": "Go 1.1.0 decrypts in process; faults are injected through the age executable"})
def _(env):
    env.init_store()
    env.put_record("a.age", b"dup\none")
    env.put_record("b.age", b"other\nO")
    env.put_record("c.age", b"dup\ntwo")
    env.use_fake_age()
    before = snapshot_store(env)
    events = os.path.join(env.dir, "age-events")
    open(events, "w").close()  # these exist before watching: not creations
    for f in (env.log, env.fzf_log):
        open(f, "a").close()
    # The scan reads a.age (a match), then age fails on b.age for a reason
    # that is not the record's own: the save stops there. The failure is
    # tied to b.age by name, whatever order the concurrent runs take.
    w = CreationWatch(env.dir, "/tmp")
    try:
        r = env.save(b"dup", b"new", extra={"FAKE_AGE_FAIL_PATHS": "b.age", "FAKE_AGE_EVENT_LOG": events})
        created = w.collect()
    finally:
        w.close()
    log = open(events).read().split("\n")
    check(r.code == 1 and b"Saved" not in r.err and b"age could not complete a decryption" in r.err, r)
    check("ok a.age" in log and "fail b.age" in log, ("the earlier good read and the intended failure both happened", log))
    check("encrypt" not in log, ("encryption must not start", log))
    check(created == [], ("no stage or other file may be created", created))
    check(snapshot_store(env) == before, "store changed after an infrastructure failure")
    # Control: a record-local unreadable file does not block, and the same
    # detectors see the encryption, the stage and the retired duplicate.
    open(os.path.join(env.secrets, "0-garbage.age"), "wb").write(b"garbage")
    open(events, "w").close()
    w = CreationWatch(env.dir, "/tmp")
    try:
        r = env.save(b"dup", b"new", extra={"FAKE_AGE_EVENT_LOG": events})
        created = w.collect()
    finally:
        w.close()
    log = open(events).read().split("\n")
    check(r.code == 0 and b"Saved" in r.err, r)
    check("encrypt" in log and "ok a.age" in log and "ok b.age" in log, ("control events", log))
    check(any(os.path.basename(c).startswith(".himitsu-bako-") for c in created), ("control: the stage is seen", created))
    check(not os.path.exists(os.path.join(env.secrets, "c.age")), "control: the duplicate is retired")
    r, clip = env.reveal(b"dup")
    check(r.code == 0 and clip == b"new", r)


@scenario("concurrent saves and renames serialize on the effective directory",
          not_for={"go": "Go 1.1.0 takes no store lock"})
def _(env):
    env.save(b"seed", b"S")
    shared = env.secrets
    root2 = os.path.join(env.dir, "root2")
    os.makedirs(root2, mode=0o700)
    os.symlink(shared, os.path.join(root2, "secrets"))
    shutil.copy2(env.identity(), os.path.join(root2, "identity.txt"))
    os.chmod(os.path.join(root2, "identity.txt"), 0o600)
    env.use_fake_age()
    ready, go_on = os.path.join(env.dir, "hold-ready"), os.path.join(env.dir, "hold-go")
    env.set_clip(b"first value")
    p1 = env.spawn(["-s"], stdin=b"same\n", extra={"FAKE_AGE_HOLD_ENCRYPT_READY": ready, "FAKE_AGE_HOLD_ENCRYPT_GO": go_on})
    check(wait_for(ready), "first save never reached encryption")
    env.set_clip(b"second value")
    p2 = env.spawn(["-s"], stdin=b"same\n", extra={"SECRET_STORE_DIR": root2})
    time.sleep(1.0)
    check(p2.poll() is None, "second save must wait for the lock")
    open(go_on, "w").close()
    o1, e1 = p1.communicate(timeout=30)
    o2, e2 = p2.communicate(timeout=60)
    check(p1.returncode == 0 and p2.returncode == 0, (e1, e2))
    same = [n for n in env.records() if (env.decrypt(os.path.join(shared, n)) or b"").startswith(b"same\n")]
    check(len(same) == 1 and env.decrypt(os.path.join(shared, same[0])) == b"same\nsecond value", same)
    # Competing renames to one new name: exactly one wins.
    env.save(b"r1", b"1")
    env.save(b"r2", b"2")
    procs = [env.spawn(["-r"], stdin=b"target\n", extra={"FAKE_FZF_PICK": n.hex()}) for n in (b"r1", b"r2")]
    results = [(p.wait(timeout=60), p.stderr.read()) for p in procs]
    codes = sorted(c for c, _ in results)
    check(codes == [0, 1] and any(b"already exists" in e for _, e in results), results)


@scenario("independent roots cannot create a key for a shared redirected directory",
          not_for={"go": "Go 1.1.0 has no identity custody across roots"})
def _(env):
    shared = os.path.join(env.dir, "shared-secrets")
    os.makedirs(shared, mode=0o700)
    roots = []
    for i in (1, 2):
        root = os.path.join(env.dir, f"root{i}")
        os.makedirs(root, mode=0o700)
        os.symlink(shared, os.path.join(root, "secrets"))
        roots.append(root)
    for root in roots:
        env.set_clip(b"v")
        r = env.run(["-s"], stdin=b"n\n", extra={"SECRET_STORE_DIR": root})
        check(r.code == 1 and b"is a redirect" in r.err, r)
        check(not os.path.exists(os.path.join(root, "identity.txt")), "identity created")
    check(os.listdir(shared) == [], os.listdir(shared))
    # Positive control: an existing shared private key works through both.
    key = subprocess.run([ARGS.age_keygen], capture_output=True, check=True).stdout
    line = [l for l in key.splitlines() if l.startswith(b"AGE-SECRET-KEY-1")][0] + b"\n"
    for root in roots:
        fd = os.open(os.path.join(root, "identity.txt"), os.O_WRONLY | os.O_CREAT, 0o600)
        os.write(fd, line)
        os.close(fd)
    env.set_clip(b"from one")
    check(env.run(["-s"], stdin=b"shared\n", extra={"SECRET_STORE_DIR": roots[0]}).code == 0, "root1 save")
    env.set_clip(b"")
    r = env.run(["--timeout=0", "shared"], extra={"SECRET_STORE_DIR": roots[1]})
    check(r.code == 0 and env.get_clip() == b"from one", r)


@scenario("cancelling a first save at the prompt keeps one complete key")
def _(env):
    p = subprocess.Popen([env.binary, "-s"], env=env.env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=env.dir)
    check(wait_for(env.identity()), "identity not created before the prompt")
    time.sleep(0.3)
    p.send_signal(signal.SIGINT)
    p.wait(timeout=10)
    key = open(env.identity(), "rb").read()
    check(key.startswith(b"AGE-SECRET-KEY-1") and key.endswith(b"\n"), "complete key")
    check(env.save(b"n", b"v").code == 0, "next save")
    check(open(env.identity(), "rb").read() == key, "same key used")


def make_passphrase_record(out_path, plain_path):
    """A genuine binary scrypt record made by the official age CLI, which
    reads the passphrase from its terminal."""
    import pty, select
    open(plain_path, "wb").write(b"incompatible\nscrypt fixture")
    pid, fd = pty.fork()
    if pid == 0:
        os.execv(ARGS.age, [ARGS.age, "-p", "-o", out_path, plain_path])
    buf, sent = b"", 0
    deadline = time.time() + 20
    while time.time() < deadline:
        try:
            rl, _, _ = select.select([fd], [], [], 0.1)
            if rl:
                buf += os.read(fd, 1024)
        except OSError:
            break
        if buf.count(b":") > sent and sent < 2:
            os.write(fd, b"synthetic disposable passphrase\r")
            sent += 1
        done, status = os.waitpid(pid, os.WNOHANG)
        if done:
            break
    else:
        os.kill(pid, signal.SIGKILL)
        os.waitpid(pid, 0)
    data = open(out_path, "rb").read() if os.path.exists(out_path) else b""
    check(data.startswith(b"age-encryption.org/v1\n-> scrypt "), ("scrypt fixture", buf[-200:]))


@scenario("a passphrase-encrypted record is skipped without any prompt")
def _(env):
    import pty, select
    env.init_store()
    make_passphrase_record(os.path.join(env.secrets, "0-passphrase.age"), os.path.join(env.dir, "plain"))
    env.put_record("1-readable.age", b"readable\nexact \x00 bytes\n")
    before = open(os.path.join(env.secrets, "0-passphrase.age"), "rb").read()

    def in_pty(args, stdin_text=b""):
        pid, fd = pty.fork()
        if pid == 0:
            os.chdir(env.dir)
            os.execve(env.binary, [env.binary, *args], env.env)
        out = b""
        if stdin_text:
            time.sleep(0.5)
            os.write(fd, stdin_text)
        deadline = time.time() + 20
        while time.time() < deadline:
            try:
                rl, _, _ = select.select([fd], [], [], 0.1)
                if rl:
                    out += os.read(fd, 4096)
            except OSError:
                _, status = os.waitpid(pid, 0)
                return os.waitstatus_to_exitcode(status), out
            done, status = os.waitpid(pid, os.WNOHANG)
            if done:
                return os.waitstatus_to_exitcode(status), out
        os.kill(pid, signal.SIGKILL)
        os.waitpid(pid, 0)
        return None, out

    env.set_clip(b"")
    code, out = in_pty(["--timeout=0", "readable"])
    check(code == 0 and env.get_clip() == b"exact \x00 bytes\n" and b"passphrase" not in out.lower(), (code, out))
    env.set_clip(b"overwritten")
    code, out = in_pty(["-s"], b"readable\n")
    check(code == 0 and b"passphrase" not in out.lower(), (code, out))
    check(open(os.path.join(env.secrets, "0-passphrase.age"), "rb").read() == before, "incompatible record preserved")
    g = go_reveal(env, b"readable")
    check(g in (None, b"overwritten"), ("Go reads the overwrite", g))


@scenario("non-UTF-8 names through every input path")
def _(env):
    name = b"bad-\xff-\xc3(-name"
    check(env.save(name, b"value \xfe").code == 0, "prompt save")
    r, clip = env.reveal(name)
    check(r.code == 0 and clip == b"value \xfe", r)
    env.save(b"plain", b"P")
    r = env.pick(["--timeout=0"], name)
    check(r.code == 0 and env.get_clip() == b"value \xfe", r)
    r = env.pick(["-r"], name, stdin=b"renamed-\xfe\n")
    check(r.code == 0 and b'"renamed-\\xfe"' in r.err, r)
    r, clip = env.reveal(b"renamed-\xfe")
    check(r.code == 0 and clip == b"value \xfe", r)
    r = env.pick(["-d"], b"renamed-\xfe")
    check(r.code == 0 and len(env.records()) == 1, r)


# --------------------------------------------------------------------------
# Scenarios: cleaner details (H4)

@scenario("timeout zero spawns no cleaner; empty value without a reader writes once")
def _(env):
    env.save(b"n", b"v")
    open(env.log, "w").close()
    r = env.run(["--timeout=0", "n"])
    time.sleep(0.5)
    check(r.code == 0 and r.err == b"" and env.tool_log() == ["wl-copy "], (r, env.tool_log()))
    env.put_record("e.age", b"empty\n")
    env.remove_tool("wl-paste")
    open(env.log, "w").close()
    r = env.run(["--timeout=3", "empty"])
    time.sleep(0.5)
    if env.impl == "haskell":
        check(r.code == 0 and r.err == b"" and env.tool_log() == ["wl-copy "], (r, env.tool_log()))
    r = env.run(["--timeout=3", "n"])
    if env.impl == "haskell":
        check(r.code == 0 and b"will not be cleared automatically" in r.err, r)
        note_difference("no matching reader", env.impl, "nonempty reveal warns instead of scheduling")


TWO_LIFETIME_WRITER = r"""
data = sys.stdin.buffer.read()
with open(os.environ['FAKE_CLIP'], 'wb') as f:
    f.write(data)
pid = os.fork()
if pid == 0:
    os.setsid()
    open(os.environ['FAKE_CLIP'] + '.owner', 'w').write(str(os.getpid()))
    import time
    time.sleep(4)
    os._exit(0)
sys.exit(0)
"""


@scenario("two-lifetime writer: the caller sees EOF while the owner keeps serving")
def _(env):
    env.save(b"n", b"v")
    env.add_tool("wl-copy", TWO_LIFETIME_WRITER)
    start = time.time()
    p = subprocess.Popen([env.binary, "--timeout=1", "n"], env=env.env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=env.dir)
    out, err = p.communicate(timeout=10)
    took = time.time() - start
    owner = int(open(env.clip + ".owner").read())
    alive = os.path.exists(f"/proc/{owner}") and open(f"/proc/{owner}/stat").read().split(")")[1].split()[0] != "Z"
    if env.impl == "go":
        note_difference("two-lifetime writer", env.impl, f"baseline returned after {took:.1f}s")
        baseline_observation_only()
        return
    check(p.returncode == 0 and took < 2.0 and alive, (p.returncode, took, alive, err))
    time.sleep(2.0)
    check(env.get_clip() == b"", "cleaner cleared through the matching reader")


BLOCKING_READER = r"""
import time
time.sleep(60)
"""


@scenario("a blocked reader in the cleaner is bounded and leaves the clipboard",
          not_for={"go": "checks the Haskell pipe-based cleaner; Go 1.1.0 uses a temporary file"})
def _(env):
    env.save(b"n", b"v")
    env.add_tool("wl-paste", BLOCKING_READER)
    r = env.run(["--timeout=1", "n"])
    check(r.code == 0 and b"Clipboard will be cleared in 1s." in r.err, r)
    time.sleep(24)
    check(env.get_clip() == b"v", "clipboard must stay")
    leftovers = []
    for pid in os.listdir("/proc"):
        if pid.isdigit():
            try:
                cmd = open(f"/proc/{pid}/cmdline", "rb").read()
            except OSError:
                continue
            if b"wl-paste" in cmd or b"internal-clipboard-cleaner" in cmd:
                leftovers.append(cmd)
    check(leftovers == [], leftovers)


@scenario("the revealed value appears in no process argument or environment")
def _(env):
    marker = b"proc-marker-5d0e"
    env.save(b"n", marker)
    r = env.run(["--timeout=2", "n"])
    check(r.code == 0, r)
    found, scanned = [], 0
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        for f in ("cmdline", "environ"):
            try:
                data = open(f"/proc/{pid}/{f}", "rb").read()
            except OSError:
                continue
            scanned += 1
            if marker in data:
                found.append((pid, f))
    check(scanned > 0 and found == [], (scanned, found))
    # Positive control for the detector.
    p = subprocess.Popen(["/proc/self/exe", "-c", "import time; time.sleep(2)", marker.decode()], env={"M": marker.decode()})
    time.sleep(0.2)
    hit = marker in open(f"/proc/{p.pid}/cmdline", "rb").read()
    p.kill()
    p.wait()
    check(hit, "detector control")
    time.sleep(2.2)


@scenario("store lock: a holder delays a save; holder death releases it",
          not_for={"go": "Go 1.1.0 takes no store lock"})
def _(env):
    import fcntl
    env.save(b"seed", b"S")
    holder = subprocess.Popen(["/proc/self/exe", "-c", (
        "import fcntl, os, sys, time\n"
        f"fd = os.open({env.secrets!r}, os.O_RDONLY | os.O_DIRECTORY)\n"
        "fcntl.flock(fd, fcntl.LOCK_EX)\n"
        "print('held', flush=True)\n"
        "time.sleep(120)\n")], stdout=subprocess.PIPE)
    check(holder.stdout.readline().strip() == b"held", "holder")
    env.set_clip(b"while held")
    p = env.spawn(["-s"], stdin=b"waiting\n")
    time.sleep(1.5)
    check(p.poll() is None, "save must wait while the lock is held")
    holder.kill()
    holder.wait()
    out, err = p.communicate(timeout=30)
    check(p.returncode == 0, err)
    r, clip = env.reveal(b"waiting")
    check(r.code == 0 and clip == b"while held", r)


@scenario("store lock: the wait is bounded",
          not_for={"go": "Go 1.1.0 takes no store lock"})
def _(env):
    if not ARGS.slow:
        not_applicable("runs only with --slow (it waits for the 30 s lock bound)")
    env.save(b"seed", b"S")
    holder = subprocess.Popen(["/proc/self/exe", "-c", (
        "import fcntl, os, time\n"
        f"fd = os.open({env.secrets!r}, os.O_RDONLY | os.O_DIRECTORY)\n"
        "fcntl.flock(fd, fcntl.LOCK_EX)\n"
        "print('held', flush=True)\n"
        "time.sleep(120)\n")], stdout=subprocess.PIPE)
    holder.stdout.readline()
    env.set_clip(b"x")
    start = time.time()
    r = env.run(["-s"], stdin=b"y\n", timeout=60)
    took = time.time() - start
    holder.kill()
    holder.wait()
    check(r.code == 1 and b"busy" in r.err and 29 < took < 40, (r, took))


# --------------------------------------------------------------------------
# Scenarios: ordered results of the bounded parallel scan

@scenario("parallel scan keeps sequential decisions, order and teardown",
          not_for={"go": "Go 1.1.0 decrypts in process; there are no age runs to schedule"})
def _(env):
    env.init_store()
    for i in range(12):
        env.put_record(f"r{i:02d}.age", f"name{i:02d}\nvalue{i:02d}".encode())
    env.use_fake_age()
    # An earlier infrastructure failure defeats a later match.
    r = env.run(["--timeout=0", "name05"], extra={"FAKE_AGE_FAIL_PATHS": "r02.age"})
    check(r.code == 1 and b"could not complete a decryption" in r.err, r)
    # A later failure never changes an earlier match.
    later = ",".join(f"r{i:02d}.age" for i in range(3, 12))
    r = env.run(["--timeout=0", "name01"], extra={"FAKE_AGE_FAIL_PATHS": later})
    check(r.code == 0 and env.get_clip() == b"value01", r)
    # Speculative runs still in flight at an early match are settled.
    hold_log = os.path.join(env.dir, "held.pids")
    held = ",".join(f"r{i:02d}.age" for i in range(1, 12))
    start = time.time()
    r = env.run(["--timeout=0", "name00"], extra={"FAKE_AGE_HOLD_PATHS": held, "FAKE_AGE_HOLD_LOG": hold_log})
    took = time.time() - start
    check(r.code == 0 and env.get_clip() == b"value00" and took < 5, (r, took))
    pids = [l.strip() for l in open(hold_log)] if os.path.exists(hold_log) else []
    check(pids, "the scan should have started speculative runs")
    alive = [p for p in pids if os.path.exists(f"/proc/{p}")]
    check(alive == [], ("speculative age processes left running", alive))
    # Warnings follow discovery order.
    for i in (9, 3, 6):
        open(os.path.join(env.secrets, f"r{i:02d}.age"), "wb").write(b"garbage")
    r = env.pick(["--timeout=0"], b"name00")
    warned = [l for l in r.err.split(b"\n") if l.startswith(b"Warning: skipping")]
    expected = [f'Warning: skipping unreadable secret file "{os.path.join(env.secrets, f"r{i:02d}.age")}"'.encode() for i in (3, 6, 9)]
    check(r.code == 0 and warned == expected, (r.code, warned))
    # An infrastructure failure anywhere in a picker scan stops it before fzf.
    open(env.fzf_log, "w").close()
    r = env.pick(["--timeout=0"], b"name00", extra={"FAKE_AGE_FAIL_PATHS": "r11.age"})
    check(r.code == 1 and open(env.fzf_log, "rb").read() == b"", r)


# --------------------------------------------------------------------------
# Scenarios: descriptor isolation of every launched tool and the worker

FD_REPORT = r"""
def report(tag):
    # Probe descriptor numbers with fstat (works without /proc); add the
    # targets when /proc is available.
    seen = {}
    for fd in range(0, 8192):
        try:
            os.fstat(fd)
        except OSError:
            continue
        try:
            seen[fd] = os.readlink(f"/proc/self/fd/{fd}")
        except OSError:
            seen[fd] = "?"
    with open(os.environ["FD_LOG"], "a") as f:
        f.write(repr((tag, sorted(seen.items()))) + "\n")
"""


def fd_tool(tag, body):
    return FD_REPORT + f"report({tag!r})\n" + body


def instrument_fd_tools(env):
    fd_log = os.path.join(env.dir, "fds.log")
    env.env["FD_LOG"] = fd_log
    env.add_tool("wl-copy", fd_tool("wl-copy", FAKE_CLIP_WRITER))
    env.add_tool("wl-paste", fd_tool("wl-paste", FAKE_CLIP_READER))
    env.add_tool("fzf", fd_tool("fzf", FAKE_FZF))
    if env.impl == "haskell":
        env.remove_tool("age")
        env.add_tool("age", fd_tool("age", FAKE_AGE))
        env.remove_tool("age-keygen")
        env.add_tool("age-keygen", fd_tool("age-keygen", "os.execv(os.environ['REAL_KEYGEN'], [os.environ['REAL_KEYGEN']] + sys.argv[1:])"))
        env.env["REAL_AGE"] = ARGS.age
        env.env["REAL_KEYGEN"] = ARGS.age_keygen
    return fd_log


HIGH_FD = 6144


def with_inherited_high_fd(env, args, stdin=b"", extra=None, lower_soft_limit=False):
    """Run the CLI with an inheritable descriptor at HIGH_FD; optionally
    lower the soft RLIMIT_NOFILE below it just before exec."""
    import resource
    marker = os.open(os.path.join(env.dir, "inherited-marker"), os.O_RDWR | os.O_CREAT, 0o600)
    os.dup2(marker, HIGH_FD, inheritable=True)
    os.close(marker)

    def lower():
        if lower_soft_limit:
            soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
            resource.setrlimit(resource.RLIMIT_NOFILE, (1024, hard))

    try:
        p = subprocess.run([env.binary, *args], input=stdin, capture_output=True, env=dict(env.env, **(extra or {})),
                           cwd=env.dir, timeout=30, pass_fds=(HIGH_FD,), preexec_fn=lower)
    finally:
        os.close(HIGH_FD)
    return Run(p.returncode, p.stdout, p.stderr)


def read_fd_log(fd_log):
    import ast
    return [ast.literal_eval(l) for l in open(fd_log)] if os.path.exists(fd_log) else []


@scenario("launched tools and the worker see only their standard streams")
def _(env):
    fd_log = instrument_fd_tools(env)
    shim = {"LD_PRELOAD": ARGS.close_range_shim} if ARGS.close_range_shim else {}
    if env.impl == "haskell" and ARGS.close_range_shim and ARGS.no_proc:
        # close_range fails and descriptors cannot be listed: refuse to launch.
        env.init_store()
        env.put_record("a.age", b"n\nvalue")
        env.set_clip(b"before")
        r = with_inherited_high_fd(env, ["--timeout=0", "n"], extra=shim)
        check(r.code == 1 and b"descriptor" in r.err and env.get_clip() == b"before", r)
        check(read_fd_log(fd_log) == [], ("no tool may start", read_fd_log(fd_log)))
        r = with_inherited_high_fd(env, ["-s"], stdin=b"m\n", extra=shim)
        check(r.code == 1 and len(env.records()) == 1, r)
        note_difference("isolation unavailable", env.impl, "refused to launch tools when descriptors could not be isolated")
        return
    env.save(b"n", b"value") if env.impl == "go" else None
    if env.impl == "haskell":
        env.init_store()
        for i in range(12):
            env.put_record(f"r{i:02d}.age", f"name{i:02d}\nvalue{i:02d}".encode())
    name = b"n" if env.impl == "go" else b"name00"
    env.set_clip(b"value")
    rs = with_inherited_high_fd(env, ["-s"], stdin=b"saved\n", extra=shim, lower_soft_limit=True)
    check(rs.code == 0, ("save", rs))
    r = with_inherited_high_fd(env, ["--timeout=1"], extra=dict(shim, FAKE_FZF_PICK=name.hex()), lower_soft_limit=True)
    if ARGS.no_proc:
        # Without /proc neither implementation can find its own executable
        # on Linux, so no cleaner can start (same warning as the baseline).
        revealed = b"value" if env.impl == "go" else b"value00"
        check(r.code == 0 and b"could not schedule clipboard clear" in r.err and env.get_clip() == revealed, r)
    else:
        check(r.code == 0 and b"Clipboard will be cleared" in r.err, r)
    worker_fds = None
    if not ARGS.no_proc:
        for pid in os.listdir("/proc"):
            if pid.isdigit():
                try:
                    cmd = open(f"/proc/{pid}/cmdline", "rb").read()
                except OSError:
                    continue
                if b"internal-clipboard-cleaner" in cmd:
                    worker_fds = {int(n): os.readlink(f"/proc/{pid}/fd/{n}") for n in os.listdir(f"/proc/{pid}/fd")}
    if not ARGS.no_proc:
        deadline = time.time() + 10
        while time.time() < deadline and env.get_clip() != b"":
            time.sleep(0.1)
        check(env.get_clip() == b"", "the worker cleared through its own launches")
    # Positive control: a plain inheriting child does see the descriptor.
    marker = os.open(os.path.join(env.dir, "inherited-marker"), os.O_RDWR)
    os.dup2(marker, HIGH_FD, inheritable=True)
    os.close(marker)
    try:
        ctl = subprocess.run([ARGS.python, "-c", f"import os; os.fstat({HIGH_FD}); print('seen')"],
                             capture_output=True, pass_fds=(HIGH_FD,))
    finally:
        os.close(HIGH_FD)
    check(ctl.stdout.strip() == b"seen", "control child must see the inherited descriptor")
    entries = read_fd_log(fd_log)
    tags = [t for t, _ in entries]
    if env.impl == "haskell":
        check({"age", "age-keygen", "fzf", "wl-copy", "wl-paste"} <= set(tags), tags)
        check(tags.count("age") >= 12, ("concurrent scan launches", tags.count("age")))
        launches = 1 if ARGS.no_proc else 2
        check(tags.count("wl-paste") >= launches and tags.count("wl-copy") >= launches, ("parent and worker launches", tags))
    for tag, fds in entries:
        numbers = [n for n, _ in fds]
        if env.impl == "go" and HIGH_FD in numbers:
            note_difference("descriptor isolation", env.impl, f"{tag} received an inherited descriptor")
            continue
        check(numbers == [0, 1, 2], (tag, fds))
        targets = dict(fds)
        if not ARGS.no_proc and tag == "wl-copy" and env.impl == "haskell":
            check(targets[1] == "/dev/null" and targets[2] == "/dev/null", (tag, fds))
    if env.impl == "haskell" and worker_fds is not None:
        check(HIGH_FD not in worker_fds, worker_fds)


# --------------------------------------------------------------------------
# Scenarios: the packaged wrapper over a controlled closure (H5)

@scenario("packaged wrapper: parent and cleaner use the closure's controlled tools", only="packaged")
def _(env):
    r = env.run(["--version"])
    check(r.code == 0 and r.out == b"himitsu-bako 1.1.0\n", r)
    value = b"packaged\nmultiline value\n"
    check(env.save(b"pkg", value).code == 0, "packaged save")
    check(env.tool_log() == ["packaged-wl-paste --no-newline"], env.tool_log())
    open(env.log, "w").close()
    env.set_clip(b"")
    r = env.run(["--timeout=1", "pkg"])
    check(r.code == 0 and b"Clipboard will be cleared in 1s." in r.err and env.get_clip() == value, r)
    time.sleep(2.5)
    check(env.get_clip() == b"", "cleaner cleared after the parent exited")
    check(env.tool_log() == ["packaged-wl-copy", "packaged-wl-paste --no-newline", "packaged-wl-copy"], env.tool_log())
    open(env.log, "w").close()
    env.run(["--timeout=1", "pkg"])
    env.set_clip(b"changed by the user")
    time.sleep(2.5)
    check(env.get_clip() == b"changed by the user", "a changed selection is kept")
    check(all(l.startswith("packaged-") for l in env.tool_log()), env.tool_log())


# --------------------------------------------------------------------------
# Scenarios: interoperability (both implementations required)

@scenario("Go and Haskell read and update each other's stores", only="interop")
def _(envs):
    go, hs = envs["go"], envs["haskell"]
    shared = os.path.join(ARGS.scratch, "interop-store")
    for e in (go, hs):
        e.env["SECRET_STORE_DIR"] = shared
        e.store = shared
    value = b"multi\nline\n\xff\n"
    check(go.save(b"from go", value).code == 0, "go save")
    r, clip = hs.reveal(b"from go")
    check(r.code == 0 and clip == value, ("haskell reads go", r))
    check(hs.save(b"from haskell", b"H\n").code == 0, "haskell save")
    r, clip = go.reveal(b"from haskell")
    check(r.code == 0 and clip == b"H\n", ("go reads haskell", r))
    check(hs.save(b"from go", b"updated by haskell").code == 0, "haskell overwrite")
    r, clip = go.reveal(b"from go")
    check(r.code == 0 and clip == b"updated by haskell", ("go reads overwrite", r))
    check(go.save(b"from haskell", b"updated by go").code == 0, "go overwrite")
    r, clip = hs.reveal(b"from haskell")
    check(r.code == 0 and clip == b"updated by go", ("haskell reads overwrite", r))
    r = hs.pick(["-r"], b"from go", stdin=b"renamed by haskell\n")
    check(r.code == 0, r)
    r, clip = go.reveal(b"renamed by haskell")
    check(r.code == 0 and clip == b"updated by haskell", ("go reads haskell rename", r))
    r = go.pick(["-r"], b"from haskell", stdin=b"renamed by go\n")
    check(r.code == 0, r)
    r, clip = hs.reveal(b"renamed by go")
    check(r.code == 0 and clip == b"updated by go", ("haskell reads go rename", r))
    ident = open(os.path.join(shared, "identity.txt"), "rb").read()
    check(ident.count(b"AGE-SECRET-KEY-1") == 1, "one identity")


# --------------------------------------------------------------------------
# Scenarios: Go rollback preflight (scripts/go-rollback-check)

def rollback_check(*args, path_prefix=None, extra=None):
    path = ARGS.posix_path if path_prefix is None else path_prefix + ":" + ARGS.posix_path
    p = subprocess.run(["sh", ARGS.rollback_check, *args], capture_output=True, timeout=60,
                       env=dict({"PATH": path, "LANG": "C.UTF-8"}, **(extra or {})))
    return Run(p.returncode, p.stdout, p.stderr)


def which_posix(tool):
    for d in ARGS.posix_path.split(":"):
        if os.access(os.path.join(d, tool), os.X_OK):
            return os.path.join(d, tool)
    raise CheckFailed(("tool not on the POSIX path", tool))


@scenario("Go rollback preflight accepts a Haskell store and refuses unsafe layouts", only="interop")
def _(envs):
    go, hs = envs["go"], envs["haskell"]
    base = os.path.join(ARGS.scratch, "rollback")
    os.makedirs(base)

    def use(store):
        for e in (go, hs):
            e.env["SECRET_STORE_DIR"] = store
            e.store = store

    # 1. A store made by the Haskell version passes and Go uses it.
    good = os.path.join(base, "good")
    use(good)
    check(hs.save(b"one", b"1\n").code == 0 and hs.save(b"two", b"2").code == 0, "haskell saves")
    r = rollback_check(good)
    check(r.code == 0 and b"OK:" in r.out, r)
    r, clip = go.reveal(b"one")
    check(r.code == 0 and clip == b"1\n", r)
    check(go.save(b"three", b"3").code == 0, "go save on a checked store")
    r, clip = hs.reveal(b"three")
    check(r.code == 0 and clip == b"3", r)
    # 2. A glob character in the path: Go would read a sibling's record.
    pattern = os.path.join(base, "store[1]")
    sibling = os.path.join(base, "store1")
    use(pattern)
    check(hs.save(b"shared-name", b"INTENDED VALUE").code == 0, "intended")
    # The sibling uses the same identity, so Go can decrypt what it finds there.
    os.makedirs(os.path.join(sibling, "secrets"), mode=0o700)
    os.chmod(sibling, 0o700)
    shutil.copy2(os.path.join(pattern, "identity.txt"), os.path.join(sibling, "identity.txt"))
    use(sibling)
    check(hs.save(b"shared-name", b"SIBLING VALUE").code == 0, "sibling")
    use(pattern)
    r = rollback_check(pattern)
    check(r.code == 1 and b"glob character" in r.out, r)
    r, clip = go.reveal(b"shared-name")
    check(clip == b"SIBLING VALUE", ("control: Go really reads the sibling", r, clip))
    copy = os.path.join(base, "copy-of-pattern")
    r = rollback_check(pattern, "--copy-to", copy)
    check(r.code == 0 and b"copied the identity and 1 record" in r.out, r)
    use(copy)
    r, clip = go.reveal(b"shared-name")
    check(r.code == 0 and clip == b"INTENDED VALUE", ("Go reads the intended record from the copy", r, clip))
    # 3. A FIFO and a dependent link are refused; the copy keeps the regular data.
    odd = os.path.join(base, "odd")
    use(odd)
    check(hs.save(b"plain", b"P").code == 0, "plain")
    rec = [n for n in os.listdir(os.path.join(odd, "secrets")) if n.endswith(".age")][0]
    os.mkfifo(os.path.join(odd, "secrets", "0-fifo.age"), 0o600)
    os.symlink(rec, os.path.join(odd, "secrets", "1-link.age"))
    lf = os.path.join(odd, "secrets", "2-line\nbreak.age")
    shutil.copy2(os.path.join(odd, "secrets", rec), lf)
    r = rollback_check(odd)
    check(r.code == 1 and b"0-fifo.age is missing or not a regular file" in r.out and b"1-link.age is a symbolic link" in r.out
          and b"contains a line break" in r.out, r)
    r = rollback_check(odd, "--copy-to", os.path.join(base, "refused-copy"))
    check(r.code == 1 and b"line break" in r.err and not os.path.exists(os.path.join(base, "refused-copy")), r)
    os.unlink(lf)
    copy2 = os.path.join(base, "copy-of-odd")
    r = rollback_check(odd, "--copy-to", copy2)
    check(r.code == 0 and b"skipped" in r.out, r)
    use(copy2)
    r, clip = go.reveal(b"plain")
    check(r.code == 0 and clip == b"P", r)
    # 3b. The literal name ".age" is in Go's matching set: a FIFO there is
    # refused, a valid record there is kept by the copy.
    dot = os.path.join(base, "dot")
    use(dot)
    check(hs.save(b"seed", b"S").code == 0, "dot store")
    os.mkfifo(os.path.join(dot, "secrets", ".age"), 0o600)
    r = rollback_check(dot)
    check(r.code == 1 and b"/secrets/.age is missing or not a regular file" in r.out, r)
    os.unlink(os.path.join(dot, "secrets", ".age"))
    hs.put_record(".age", b"dotted\nDOT")
    check(rollback_check(dot).code == 0, "valid .age record")
    copy3 = os.path.join(base, "copy-of-dot")
    r = rollback_check(dot, "--copy-to", copy3)
    check(r.code == 0 and os.path.exists(os.path.join(copy3, "secrets", ".age")), r)
    use(copy3)
    r, clip = go.reveal(b"dotted")
    check(r.code == 0 and clip == b"DOT", r)
    # 3c. Duplicates keep Go's first-match order in the copy.
    dup = os.path.join(base, "dup")
    use(dup)
    check(hs.save(b"seed", b"S").code == 0, "dup store")
    hs.put_record(".hidden.age", b"twin\nFROM HIDDEN")
    hs.put_record("visible.age", b"twin\nFROM VISIBLE")
    r, before = go.reveal(b"twin")
    check(before == b"FROM HIDDEN", ("control: Go picks the dotted record first", before))
    copy4 = os.path.join(base, "copy-of-dup")
    check(rollback_check(dup, "--copy-to", copy4).code == 0, "dup copy")
    use(copy4)
    r, after = go.reveal(b"twin")
    check(after == before, ("same first match after copying", before, after))
    # 3d. A copy failure after the output was opened is a failure, and
    # leaves nothing behind; an existing destination is never written.
    bad = os.path.join(base, "unreadable")
    use(bad)
    check(hs.save(b"one", b"1").code == 0, "unreadable store")
    victim = os.path.join(bad, "secrets", [n for n in os.listdir(os.path.join(bad, "secrets")) if n.endswith(".age")][0])
    os.chmod(victim, 0)
    copy5 = os.path.join(base, "copy-of-unreadable")
    r = rollback_check(bad, "--copy-to", copy5)
    check(r.code == 1 and b"cannot copy" in r.err and not os.path.exists(copy5), r)
    os.chmod(victim, 0o600)
    existing = os.path.join(base, "existing")
    os.makedirs(existing)
    open(os.path.join(existing, "keep"), "w").write("keep")
    r = rollback_check(bad, "--copy-to", existing)
    check(r.code == 1 and os.listdir(existing) == ["keep"], r)
    # 3e. Source enumeration is a completeness contract: a directory that
    # cannot be listed is never an empty store; a genuinely empty one is.
    hidden = os.path.join(base, "unlistable")
    use(hidden)
    check(hs.save(b"kept", b"K").code == 0, "unlistable store")
    os.chmod(os.path.join(hidden, "secrets"), 0o300)
    r = rollback_check(hidden)
    check(r.code == 1 and b"cannot be listed completely" in r.out, r)
    copy6 = os.path.join(base, "copy-of-unlistable")
    r = rollback_check(hidden, "--copy-to", copy6)
    check(r.code == 1 and b"cannot be listed completely" in r.err and not os.path.exists(copy6), r)
    os.chmod(os.path.join(hidden, "secrets"), 0o700)
    r = rollback_check(hidden, "--copy-to", copy6)
    check(r.code == 0 and b"1 record(s)" in r.out, ("positive control: readable source", r))
    use(copy6)
    r, clip = go.reveal(b"kept")
    check(r.code == 0 and clip == b"K", r)
    missing = os.path.join(base, "no-secrets")
    os.makedirs(missing, mode=0o700)
    shutil.copy2(os.path.join(hidden, "identity.txt"), os.path.join(missing, "identity.txt"))
    r = rollback_check(missing)
    check(r.code == 1 and b"missing or not a directory" in r.out, r)
    r = rollback_check(missing, "--copy-to", os.path.join(base, "copy-of-missing"))
    check(r.code == 1 and not os.path.exists(os.path.join(base, "copy-of-missing")), r)
    os.makedirs(os.path.join(missing, "secrets"), mode=0o700)
    r = rollback_check(missing)
    check(r.code == 0, ("an empty store passes", r))
    r = rollback_check(missing, "--copy-to", os.path.join(base, "copy-of-empty"))
    check(r.code == 0 and b"0 record(s)" in r.out, r)
    os.chmod(os.path.join(missing, "identity.txt"), 0)
    r = rollback_check(missing)
    check(r.code == 1 and b"not readable" in r.out, r)
    r = rollback_check(missing, "--copy-to", os.path.join(base, "copy-of-unreadable-identity"))
    check(r.code == 1 and not os.path.exists(os.path.join(base, "copy-of-unreadable-identity")), r)
    os.chmod(os.path.join(missing, "identity.txt"), 0o600)
    # 3f. Outside Linux the privacy check is not trusted: refuse.
    fake_bin = os.path.join(base, "fake-uname")
    os.makedirs(fake_bin)
    with open(os.path.join(fake_bin, "uname"), "w") as f:
        f.write("#!" + ARGS.python + "\nprint('Darwin')\n")
    os.chmod(os.path.join(fake_bin, "uname"), 0o700)
    r = rollback_check(good, path_prefix=fake_bin)
    check(r.code == 2 and b"only checks privacy on Linux" in r.err, r)
    # 3g. One location for every admitted operation. In L/link/.. Go reads
    # L (it cleans lexically) while the system resolves the parent of the
    # link's target. Two private stores with different contents and modes
    # sit at those two places; such spellings are refused before anything
    # is read or created, for the store, the copy source and the copy
    # destination alike.
    lexical = os.path.join(base, "lexical")
    use(lexical)
    check(hs.save(b"who", b"LEXICAL").code == 0, "lexical store")
    os.chmod(lexical, 0o755)  # would fail the privacy check if it were checked
    physical = os.path.join(base, "physical")
    use(physical)
    check(hs.save(b"who", b"PHYSICAL").code == 0, "physical store")
    os.makedirs(os.path.join(physical, "inner"), mode=0o700)
    os.symlink(os.path.join(physical, "inner"), os.path.join(lexical, "link"))
    mixed = os.path.join(lexical, "link", "..")
    use(mixed)
    r, clip = go.reveal(b"who")
    check(clip == b"LEXICAL", ("control: Go reads the lexical store for L/link/..", r, clip))
    check(os.path.samefile(mixed, physical), "control: the system resolves L/link/.. to the physical store")
    def untouched():
        return sorted(os.listdir(lexical)) == ["identity.txt", "link", "recipient.txt", "secrets"] and \
            sorted(os.listdir(physical)) == ["identity.txt", "inner", "recipient.txt", "secrets"] and \
            os.listdir(os.path.join(physical, "inner")) == []
    r = rollback_check(mixed)
    check(r.code == 2 and b"must be an absolute path" in r.err and b"OK:" not in r.out, ("direct", r))
    copy_mixed = os.path.join(base, "copy-of-mixed")
    r = rollback_check(mixed, "--copy-to", copy_mixed)
    check(r.code == 2 and not os.path.exists(copy_mixed), ("copy input", r))
    out_mixed = os.path.join(lexical, "link", "..", "new-copy")
    r = rollback_check(good, "--copy-to", out_mixed)
    check(r.code == 2 and not os.path.exists(os.path.join(lexical, "new-copy"))
          and not os.path.exists(os.path.join(physical, "new-copy")), ("copy output", r))
    check(untouched(), "neither store changed")
    for spelling in (good + "/", good + "/.", os.path.join(base, ".", "good"), base + "//good", "rollback/good"):
        r = rollback_check(spelling)
        check(r.code == 2 and b"must be an absolute path" in r.err, (spelling, r))
        r = rollback_check(good, "--copy-to", spelling.replace("good", "unplain-copy"))
        check(r.code == 2, (spelling, r))
    check(not any(n.startswith("unplain-copy") for n in os.listdir(base)), "no unplain copy created")
    # Positive controls: a symbolic link in a middle component is read the
    # same way by both, so it stays admitted, for the store and the copy.
    via = os.path.join(base, "via")
    os.symlink(base, via)
    r = rollback_check(os.path.join(via, "good"))
    check(r.code == 0 and b"OK:" in r.out, ("store through a linked component", r))
    via_copy = os.path.join(via, "copy-via")
    r = rollback_check(os.path.join(via, "good"), "--copy-to", via_copy)
    check(r.code == 0 and os.path.isdir(os.path.join(base, "copy-via", "secrets")), ("copy through a linked component", r))
    use(via_copy)
    r, clip = go.reveal(b"one")
    check(r.code == 0 and clip == b"1\n", ("Go reads the copy at the spelling given", r, clip))
    # The printed command names exactly the checked directory, even with a
    # quote in its name: run it with a stand-in that reports what it got.
    quoted = os.path.join(base, "it's a copy")
    r = rollback_check(good, "--copy-to", quoted)
    check(r.code == 0, ("copy to a name with a quote", r))
    lines = [l for l in r.out.decode().splitlines() if l.startswith("  SECRET_STORE_DIR=")]
    stand_in = os.path.join(base, "stand-in")
    os.makedirs(stand_in)
    with open(os.path.join(stand_in, "himitsu-bako"), "w") as f:
        f.write("#!/bin/sh\nprintf '%s' \"$SECRET_STORE_DIR\"\n")
    os.chmod(os.path.join(stand_in, "himitsu-bako"), 0o700)
    got = subprocess.run(["sh", "-c", lines[0] if lines else "false"], capture_output=True, timeout=10,
                         env={"PATH": stand_in + ":" + ARGS.posix_path}).stdout
    check(len(lines) == 1 and got == quoted.encode(), ("printed command", lines, got))
    r = rollback_check(good)
    check(b"SECRET_STORE_DIR='" + good.encode() + b"'" in r.out, ("direct mode names the checked store", r))
    # 3h. Picker framing: Go's picker sends "name TAB path" lines with the
    # full path, so a line break in the store path splits every row. Such a
    # store is refused even while it holds no record; copying it to a path
    # without one is the way back; a destination with one is refused.
    lf_root = os.path.join(base, "line\nbreak")
    plain_empty = os.path.join(base, "plain-empty")
    for d in (lf_root, plain_empty):
        os.makedirs(os.path.join(d, "secrets"), mode=0o700)
        os.chmod(d, 0o700)
        shutil.copy2(os.path.join(good, "identity.txt"), os.path.join(d, "identity.txt"))
    r = rollback_check(plain_empty)
    check(r.code == 0 and b"OK:" in r.out, ("control: an empty store at an ordinary path passes", r))
    r = rollback_check(lf_root)
    check(r.code == 1 and b"contains a line break" in r.out and b"OK:" not in r.out, ("empty store at a line-break path", r))
    use(lf_root)
    check(hs.save(b"framed", b"F").code == 0, "the Haskell version uses the literal path")
    r = rollback_check(lf_root)
    check(r.code == 1 and b"contains a line break" in r.out, ("populated store at a line-break path", r))
    recovered = os.path.join(base, "recovered-from-line-break")
    r = rollback_check(lf_root, "--copy-to", recovered)
    check(r.code == 0 and b"1 record(s)" in r.out, ("copy from a line-break path", r))
    use(recovered)
    r, clip = go.reveal(b"framed")
    check(r.code == 0 and clip == b"F", ("Go reads the copy", r, clip))
    lf_dest = os.path.join(base, "dest\nwith-break")
    r = rollback_check(good, "--copy-to", lf_dest)
    check(r.code == 2 and b"line break" in r.err and not os.path.exists(lf_dest), ("line-break destination", r))
    # 3i. The copy's lifetime: from the exclusive claim to certification
    # the destination is the helper's. A catchable signal during a held
    # record transfer (after the key was copied) settles it; a failed
    # removal is reported as a residual incomplete copy, keeps its marker
    # and is refused afterwards; a success leaves no marker.
    life = os.path.join(base, "life")
    use(life)
    check(hs.save(b"l1", b"one").code == 0 and hs.save(b"l2", b"two").code == 0, "life store")
    before_life = {n: open(os.path.join(life, "secrets", n), "rb").read() for n in os.listdir(os.path.join(life, "secrets"))}
    held = sorted(before_life)[-1]
    shims = os.path.join(base, "lifetime-shims")
    os.makedirs(shims)
    real_cat, real_rm = which_posix("cat"), which_posix("rm")
    with open(os.path.join(shims, "cat"), "w") as f:
        f.write("#!" + ARGS.python + """
import os, sys, time
src = sys.argv[1] if len(sys.argv) > 1 else ""
if os.environ.get("CAT_LOG"):
    with open(os.environ["CAT_LOG"], "a") as log:
        log.write(src + "\\n")
if os.environ.get("HOLD_NAME") and src.endswith("/" + os.environ["HOLD_NAME"]):
    open(os.environ["HOLD_READY"], "w").close()
    time.sleep(60)
if os.environ.get("FAIL_NAME") and src.endswith("/" + os.environ["FAIL_NAME"]):
    sys.exit(1)
os.execv(os.environ["REAL_CAT"], ["cat"] + sys.argv[1:])
""")
    with open(os.path.join(shims, "rm"), "w") as f:
        f.write("#!" + ARGS.python + """
import os, signal, subprocess, sys
args = sys.argv[1:]
marker = any(a.endswith("/.himitsu-bako-incomplete-copy") for a in args)
if os.environ.get("RM_FAILS"):
    sys.exit(1)
if marker and os.environ.get("RM_FAIL_MARKER"):
    code = 1
else:
    if os.environ.get("RM_PARTIAL") and not marker:
        # The old partial cleanup: the identity stays, one record goes.
        if any(a.endswith("/identity.txt") for a in args):
            sys.exit(1)
        dirs = [a for a in args if a.endswith("/secrets")]
        if dirs:
            names = sorted(os.listdir(dirs[0]))
            if names:
                os.unlink(os.path.join(dirs[0], names[0]))
            sys.exit(1)
    code = subprocess.run([os.environ["REAL_RM"]] + args).returncode
if marker and os.environ.get("TERM_AT_UNMARK"):
    os.kill(os.getppid(), signal.SIGTERM)
if marker and os.environ.get("UNMARK_REPORTS_FAILURE"):
    code = 1  # the marker is gone, yet rm reports failure
sys.exit(code)
""")
    real_find = which_posix("find")
    with open(os.path.join(shims, "find"), "w") as f:
        # Record whether the marker is visible during final validation,
        # and optionally fail it.
        f.write("#!" + ARGS.python + """
import os, sys
fail_perm = os.environ.get("FIND_FAIL_PERM_PATH")
if fail_perm and "-perm" in sys.argv and fail_perm in sys.argv[1:]:
    sys.exit(1)  # a failed query with no output
dest = os.environ.get("LATE_DEST")
targets = [a for a in sys.argv[1:] if dest and a.startswith(dest + "/")]
# Final validation is the only "-links" check of a destination file that
# already holds data (the pre-write checks see empty files).
if dest and "-links" in sys.argv and any(os.path.isfile(t) and os.path.getsize(t) > 0 for t in targets):
    with open(os.environ["LATE_LOG"], "a") as log:
        log.write("marker=%s\\n" % ("yes" if os.path.exists(os.path.join(dest, ".himitsu-bako-incomplete-copy")) else "no"))
    if os.environ.get("LATE_FAIL"):
        sys.exit(1)
os.execv(os.environ["REAL_FIND"], ["find"] + sys.argv[1:])
""")
    for t in ("cat", "rm", "find"):
        os.chmod(os.path.join(shims, t), 0o700)
    shim_env = {"REAL_CAT": real_cat, "REAL_RM": real_rm, "REAL_FIND": real_find}
    # Interruption after the key copy.
    dest = os.path.join(base, "life-copy-interrupted")
    ready = os.path.join(base, "life-ready")
    p = subprocess.Popen(["sh", ARGS.rollback_check, life, "--copy-to", dest], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         env=dict({"PATH": shims + ":" + ARGS.posix_path, "LANG": "C.UTF-8", "HOLD_NAME": held, "HOLD_READY": ready}, **shim_env))
    deadline = time.time() + 20
    while not os.path.exists(ready) and time.time() < deadline:
        time.sleep(0.02)
    check(os.path.exists(ready), "the record transfer was held")
    check(open(os.path.join(dest, "identity.txt"), "rb").read() == open(os.path.join(life, "identity.txt"), "rb").read(),
          "control: the key was already copied when the signal arrived")
    p.send_signal(signal.SIGTERM)
    out, err = p.communicate(timeout=20)
    check(p.returncode == 143 and b"interrupted by SIGTERM" in err and b"was removed" in err and b"OK:" not in out
          and not os.path.lexists(dest), ("SIGTERM after the key copy", p.returncode, out, err))
    check({n: open(os.path.join(life, "secrets", n), "rb").read() for n in os.listdir(os.path.join(life, "secrets"))} == before_life,
          "the source is unchanged")
    # A failed copy whose removal also fails: reported as residual, marked, refused.
    dest = os.path.join(base, "life-copy-residual")
    r = rollback_check(life, "--copy-to", dest, path_prefix=shims, extra=dict(shim_env, FAIL_NAME=held, RM_FAILS="1"))
    check(r.code == 1 and b"could not remove the incomplete copy" in r.err and b"was removed" not in r.err
          and os.path.exists(os.path.join(dest, ".himitsu-bako-incomplete-copy")), ("residual copy", r))
    r = rollback_check(dest)
    check(r.code == 1 and b"incomplete copy" in r.out and b"OK:" not in r.out, ("a marked residue is refused", r))
    from_residue = os.path.join(base, "copy-of-residue")
    r = rollback_check(dest, "--copy-to", from_residue)
    check(r.code == 1 and b"incomplete copy" in r.err and not os.path.lexists(from_residue), ("a marked residue is not a copy source", r))
    shutil.rmtree(dest)
    # Late validation fails while the marker is still visible; with a
    # failing removal both modes refuse the residue, with a working one
    # nothing is left.
    for rm_fails in (True, False):
        dest = os.path.join(base, "life-copy-late-" + ("residual" if rm_fails else "removed"))
        late_log = os.path.join(base, "late-" + os.path.basename(dest))
        extra = dict(shim_env, LATE_DEST=dest, LATE_LOG=late_log, LATE_FAIL="1")
        if rm_fails:
            extra["RM_FAILS"] = "1"
        r = rollback_check(life, "--copy-to", dest, path_prefix=shims, extra=extra)
        seen = open(late_log).read().split()
        check(r.code == 1 and b"did not pass the checks" in r.err and seen and set(seen) == {"marker=yes"}, ("late validation", rm_fails, r, seen))
        if rm_fails:
            check(b"could not remove the incomplete copy" in r.err and os.path.exists(os.path.join(dest, ".himitsu-bako-incomplete-copy")), ("late residue", r))
            r = rollback_check(dest)
            check(r.code == 1 and b"incomplete copy" in r.out, ("late residue refused directly", r))
            r = rollback_check(dest, "--copy-to", os.path.join(base, "copy-of-late-residue"))
            check(r.code == 1 and not os.path.lexists(os.path.join(base, "copy-of-late-residue")), ("late residue refused as a source", r))
            shutil.rmtree(dest)
        else:
            check(b"was removed" in r.err and not os.path.lexists(dest), ("late failure removed", r))
    # The same failure with working removal leaves nothing.
    dest = os.path.join(base, "life-copy-failed")
    r = rollback_check(life, "--copy-to", dest, path_prefix=shims, extra=dict(shim_env, FAIL_NAME=held))
    check(r.code == 1 and b"was removed" in r.err and not os.path.lexists(dest), ("failed copy removed", r))
    # Control: the ordinary copy completes, validated while marked, then
    # unmarked and byte-identical.
    dest = os.path.join(base, "life-copy-ok")
    late_log = os.path.join(base, "late-ok")
    r = rollback_check(life, "--copy-to", dest, path_prefix=shims, extra=dict(shim_env, LATE_DEST=dest, LATE_LOG=late_log))
    seen = open(late_log).read().split()
    check(seen and set(seen) == {"marker=yes"}, ("validated while marked", seen))
    check(r.code == 0 and not os.path.lexists(os.path.join(dest, ".himitsu-bako-incomplete-copy"))
          and {n: open(os.path.join(dest, "secrets", n), "rb").read() for n in os.listdir(os.path.join(dest, "secrets"))} == before_life,
          ("ordinary copy", r))
    ok_copy_out = r.out
    # 3l. The commit boundary: the marker's removal publishes the copy.
    # A signal while it is removed is recorded; once the marker is gone the
    # copy is never dismantled (even where cleanup would only partly work);
    # a failed removal keeps the copy uncommitted, marked and refused.
    for mode in ("ordinary", "partial-cleanup"):
        dest = os.path.join(base, "commit-term-" + mode)
        extra = dict(shim_env, TERM_AT_UNMARK="1")
        if mode == "partial-cleanup":
            extra["RM_PARTIAL"] = "1"
        r = rollback_check(life, "--copy-to", dest, path_prefix=shims, extra=extra)
        check(r.code == 143 and b"Interrupted after the copy was completed" in r.err and b"The incomplete copy at" not in r.err
              and not os.path.lexists(os.path.join(dest, ".himitsu-bako-incomplete-copy"))
              and os.path.isfile(os.path.join(dest, "identity.txt"))
              and {n: open(os.path.join(dest, "secrets", n), "rb").read() for n in os.listdir(os.path.join(dest, "secrets"))} == before_life,
              ("TERM at the commit", mode, r, sorted(os.listdir(dest)) if os.path.isdir(dest) else None,
               sorted(os.listdir(os.path.join(dest, "secrets"))) if os.path.isdir(os.path.join(dest, "secrets")) else None, sorted(before_life)))
        r = rollback_check(dest)
        check(r.code == 0, ("the committed copy is complete", mode, r))
    for term in (False, True):
        dest = os.path.join(base, "commit-unmark-fails" + ("-term" if term else ""))
        extra = dict(shim_env, RM_FAIL_MARKER="1")
        if term:
            extra["TERM_AT_UNMARK"] = "1"
        r = rollback_check(life, "--copy-to", dest, path_prefix=shims, extra=extra)
        want = (143, b"interrupted before the copy was completed") if term else (1, b"cannot clear the incomplete-copy marker")
        check(r.code == want[0] and want[1] in r.err and b"could not remove the incomplete copy" in r.err
              and os.path.exists(os.path.join(dest, ".himitsu-bako-incomplete-copy")), ("failed unmark", term, r))
        check(rollback_check(dest).code == 1 and rollback_check(dest, "--copy-to", dest + "-again").code == 1
              and not os.path.lexists(dest + "-again"), ("uncommitted residue refused", term))
        shutil.rmtree(dest)
    # The commit is read from the directory: a removal that happened but
    # was reported as failed still publishes the verified copy.
    dest = os.path.join(base, "commit-unmark-misreported")
    r = rollback_check(life, "--copy-to", dest, path_prefix=shims, extra=dict(shim_env, UNMARK_REPORTS_FAILURE="1"))
    check(r.code == 0 and b"OK:" in r.out and rollback_check(dest).code == 0, ("misreported unmark", r))
    # 3m. Metadata queries fail closed: a privacy query that fails without
    # output is never read as "private", in the direct check or before the
    # copy writes a key byte.
    key = os.path.join(life, "identity.txt")
    r = rollback_check(life, path_prefix=shims, extra=dict(shim_env, FIND_FAIL_PERM_PATH=key))
    check(r.code == 1 and b"cannot inspect " + key.encode() in r.out and b"OK:" not in r.out, ("failed query on a private key", r))
    os.chmod(key, 0o640)
    r = rollback_check(life)
    check(r.code == 1 and b"accessible by group or others" in r.out, ("control: a group-readable key is refused", r))
    r = rollback_check(life, path_prefix=shims, extra=dict(shim_env, FIND_FAIL_PERM_PATH=key))
    check(r.code == 1 and b"cannot inspect" in r.out and b"OK:" not in r.out, ("failed query on a group-readable key", r))
    os.chmod(key, 0o600)
    check(rollback_check(life).code == 0, "control: the private key passes")
    dest = os.path.join(base, "copy-unverifiable-key")
    cat_log = os.path.join(base, "cat-log-unverifiable")
    r = rollback_check(life, "--copy-to", dest, path_prefix=shims,
                       extra=dict(shim_env, FIND_FAIL_PERM_PATH=os.path.join(dest, "identity.txt"), CAT_LOG=cat_log))
    catted = open(cat_log).read().splitlines() if os.path.exists(cat_log) else []
    check(r.code == 1 and b"cannot copy" in r.err and key not in catted and not os.path.lexists(dest),
          ("an unverifiable destination receives no key byte", r, catted))
    # 3n. Completeness of the copy: an entry is left out only when it is
    # positively known not to be a regular file. A record reached through
    # a directory that cannot be searched stops the copy; once the
    # directory is searchable again the same source copies completely.
    linked = os.path.join(base, "linked-source")
    use(linked)
    check(hs.save(b"plain", b"P").code == 0, "linked source")
    hidden = os.path.join(base, "hidden-target")
    os.makedirs(hidden, mode=0o700)
    target = hs.put_record("moved.age", b"behind link\nBEHIND")
    os.rename(target, os.path.join(hidden, "moved.age"))
    os.symlink(os.path.join(hidden, "moved.age"), os.path.join(linked, "secrets", "via-link.age"))
    # (Its missing target is not in the copy's parent directory, which the
    # independence check would refuse whatever the name.)
    os.symlink(os.path.join(linked, "nowhere.age"), os.path.join(linked, "secrets", "dangling.age"))
    os.chmod(hidden, 0o600)  # no search permission: the link target cannot be inspected
    try:
        dest = os.path.join(base, "copy-uninspectable")
        r = rollback_check(linked, "--copy-to", dest)
        # Refused by the independence preflight (where the link leads cannot be
        # determined) before the copy's own classification would stop it.
        check(r.code == 1 and b"cannot establish that" in r.err and b"OK:" not in r.out and not os.path.lexists(dest),
              ("an uninspectable entry stops the copy", r))
    finally:
        os.chmod(hidden, 0o700)
    dest = os.path.join(base, "copy-inspectable")
    r = rollback_check(linked, "--copy-to", dest)
    check(r.code == 0 and b"copied the identity and 2 record(s)" in r.out and b"skipped " + os.path.join(linked, "secrets", "dangling.age").encode() in r.out,
          ("control: a readable link is copied, a link to nowhere is skipped", r))
    check(open(os.path.join(dest, "secrets", "via-link.age"), "rb").read() == open(os.path.join(hidden, "moved.age"), "rb").read(),
          "the linked record is copied byte for byte")
    use(dest)
    r, clip = go.reveal(b"behind link")
    check(r.code == 0 and clip == b"BEHIND", ("Go recovers the linked record from the copy", r, clip))
    # 3o. Destination names that collide (a model of a case-insensitive
    # destination: basename folds case). Each destination file is created
    # exclusively, so the second name stops the copy before any of its
    # bytes are written, and the source is untouched.
    cased = os.path.join(base, "cased-source")
    use(cased)
    check(hs.save(b"seed", b"S").code == 0, "cased source")
    hs.put_record("A.age", b"upper\nUPPER")
    hs.put_record("a.age", b"lower\nLOWER")
    before_cased = {n: open(os.path.join(cased, "secrets", n), "rb").read() for n in os.listdir(os.path.join(cased, "secrets"))}
    folding = os.path.join(base, "folding-shims")
    os.makedirs(folding)
    with open(os.path.join(folding, "basename"), "w") as f:
        f.write("#!" + ARGS.python + "\nimport os, sys\nsys.stdout.write(os.path.basename(sys.argv[1].rstrip('/')).lower() + '\\n')\n")
    os.chmod(os.path.join(folding, "basename"), 0o700)
    dest = os.path.join(base, "copy-colliding")
    r = rollback_check(cased, "--copy-to", dest, path_prefix=folding)
    check(r.code == 1 and b"cannot copy" in r.err and b"the copy holds" not in r.err and not os.path.lexists(dest),
          ("a colliding destination name stops the copy at creation", r))
    check({n: open(os.path.join(cased, "secrets", n), "rb").read() for n in os.listdir(os.path.join(cased, "secrets"))} == before_cased,
          "the source is unchanged")
    dest = os.path.join(base, "copy-cased")
    r = rollback_check(cased, "--copy-to", dest)
    check(r.code == 0 and sorted(os.listdir(os.path.join(dest, "secrets"))) == sorted(before_cased), ("control: distinct names copy", r))
    # 3p. The copy is independent of the source: a destination at a name
    # the source uses (its missing recipient.txt), the same through a
    # linked parent, and one inside the directory a redirected secrets
    # leads to are refused before anything is created; the source keeps
    # working. A sibling directory is fine.
    ovl = os.path.join(base, "ovl")
    use(ovl)
    check(hs.save(b"o1", b"ONE").code == 0, "overlap source")
    os.unlink(os.path.join(ovl, "recipient.txt"))
    os.symlink(ovl, os.path.join(base, "ovl-alias"))
    for dest in (os.path.join(ovl, "recipient.txt"), os.path.join(base, "ovl-alias", "recipient.txt")):
        r = rollback_check(ovl, "--copy-to", dest)
        check(r.code == 1 and b"would change the source store" in r.err and not os.path.lexists(os.path.join(ovl, "recipient.txt")),
              ("overlapping destination", dest, r))
    check(hs.save(b"o2", b"TWO").code == 0, "the source still saves")
    redir = os.path.join(base, "redir")
    use(redir)
    check(hs.save(b"r1", b"R").code == 0, "redirect source")
    real_secrets = os.path.join(base, "redir-real-secrets")
    os.rename(os.path.join(redir, "secrets"), real_secrets)
    os.symlink(real_secrets, os.path.join(redir, "secrets"))
    r = rollback_check(redir, "--copy-to", os.path.join(real_secrets, "copy"))
    check(r.code == 1 and b"would change the source store" in r.err and not os.path.lexists(os.path.join(real_secrets, "copy")),
          ("destination inside the redirected secrets", r))
    # A copy that would make a dangling source link lead somewhere: the
    # recipient's missing target is the new directory, or lies below it;
    # a record's missing target is a file the copy would create.
    for case, target in (("at", lambda d: d), ("below", lambda d: os.path.join(d, "x", "recipient.txt"))):
        src = os.path.join(base, "dangling-recipient-" + case)
        use(src)
        check(hs.save(b"d1", b"D").code == 0, "dangling recipient source")
        dest = os.path.join(base, "dangling-recipient-" + case + "-copy")
        os.unlink(os.path.join(src, "recipient.txt"))
        os.symlink(target(dest), os.path.join(src, "recipient.txt"))
        r = rollback_check(src, "--copy-to", dest)
        check(r.code == 1 and b"would change the source store" in r.err and not os.path.lexists(dest), ("dangling recipient", case, r))
    src = os.path.join(base, "dangling-record")
    use(src)
    check(hs.save(b"shared", b"FROM SOURCE").code == 0, "dangling record source")
    dest = os.path.join(base, "dangling-record-copy")
    first = sorted(os.listdir(os.path.join(src, "secrets")))[0]
    os.symlink(os.path.join(dest, "secrets", first), os.path.join(src, "secrets", "0-alias.age"))
    r_before, clip_before = go.reveal(b"shared")
    r = rollback_check(src, "--copy-to", dest)
    check(r.code == 1 and b"would change the source store" in r.err and not os.path.lexists(dest), ("dangling record alias", r))
    r_after, clip_after = go.reveal(b"shared")
    check(clip_after == clip_before == b"FROM SOURCE", ("the source's lookup is unchanged", clip_before, clip_after))
    # Path names ending in a line break are compared as they are: a store at
    # one, and a secrets directory redirected to one.
    lf_src = os.path.join(base, "lf-src\n")
    use(lf_src)
    check(hs.save(b"l1", b"L").code == 0, "line-break source")
    # (The destination is named through a link without a line break; a
    # destination path with one is refused earlier.)
    os.symlink(lf_src, os.path.join(base, "lf-alias"))
    r = rollback_check(lf_src, "--copy-to", os.path.join(base, "lf-alias", "nested"))
    check(r.code == 1 and b"would change the source store" in r.err and not os.path.lexists(os.path.join(lf_src, "nested")), ("inside a store whose path ends in LF", r))
    rs_src = os.path.join(base, "rs-src")
    use(rs_src)
    check(hs.save(b"s1", b"S").code == 0, "redirected secrets source")
    rs_real = os.path.join(base, "rs\n")
    os.rename(os.path.join(rs_src, "secrets"), rs_real)
    os.symlink(rs_real, os.path.join(rs_src, "secrets"))
    os.symlink(rs_real, os.path.join(base, "rs-alias"))
    r = rollback_check(rs_src, "--copy-to", os.path.join(base, "rs-alias", "copy"))
    check(r.code == 1 and b"would change the source store" in r.err and not os.path.lexists(os.path.join(rs_real, "copy")),
          ("inside a redirected secrets directory whose name ends in LF", r))
    # A bind mount shows the store under another physical name; the helper
    # runs in a private mount namespace (nested sandbox) that has the alias.
    check(bool(ARGS.bwrap), "required bwrap path missing (run through tests/cli/run-isolated.sh)")
    alias = os.path.join(base, "bind-alias")
    os.makedirs(alias)
    os.unlink(os.path.join(ovl, "recipient.txt"))  # missing again, as in the reported case
    p = subprocess.run([ARGS.bwrap, "--unshare-all", "--die-with-parent", "--ro-bind", "/nix", "/nix", "--tmpfs", "/tmp",
                        "--proc", "/proc", "--dev", "/dev", "--bind", ARGS.scratch, ARGS.scratch, "--bind", ovl, alias,
                        "--clearenv", "--setenv", "PATH", ARGS.posix_path, "--setenv", "LANG", "C.UTF-8",
                        "sh", ARGS.rollback_check, ovl, "--copy-to", os.path.join(alias, "recipient.txt")],
                       capture_output=True, timeout=60)
    check(p.returncode == 1 and b"would change the source store" in p.stderr and not os.path.lexists(os.path.join(ovl, "recipient.txt")),
          ("bind-mounted alias of the store", p.returncode, p.stdout, p.stderr))
    use(ovl)
    check(hs.save(b"o4", b"FOUR").code == 0, "the source still saves after the alias attempt")
    # Bind mounts of a directory below the store, and below the effective
    # secrets directory: the copy would land inside the source trees.
    def in_namespace(source_dir, alias_dir, *args):
        return subprocess.run([ARGS.bwrap, "--unshare-all", "--die-with-parent", "--ro-bind", "/nix", "/nix", "--tmpfs", "/tmp",
                               "--proc", "/proc", "--dev", "/dev", "--bind", ARGS.scratch, ARGS.scratch, "--bind", source_dir, alias_dir,
                               "--clearenv", "--setenv", "PATH", ARGS.posix_path, "--setenv", "LANG", "C.UTF-8",
                               "sh", ARGS.rollback_check, *args], capture_output=True, timeout=60)
    os.makedirs(os.path.join(ovl, "sub"), mode=0o700)
    os.makedirs(os.path.join(ovl, "secrets", "subdir"), mode=0o700)
    for label, inner in (("store subdirectory", os.path.join(ovl, "sub")), ("secrets subdirectory", os.path.join(ovl, "secrets", "subdir"))):
        alias_dir = os.path.join(base, "bind-" + label.replace(" ", "-"))
        os.makedirs(alias_dir)
        p = in_namespace(inner, alias_dir, ovl, "--copy-to", os.path.join(alias_dir, "copy"))
        check(p.returncode == 1 and b"would change the source store" in p.stderr and os.listdir(inner) == [],
              ("bind mount of a " + label, p.returncode, p.stdout, p.stderr))
    os.rmdir(os.path.join(ovl, "sub"))
    os.rmdir(os.path.join(ovl, "secrets", "subdir"))
    # A dangling link whose missing end is in the destination's parent under
    # another spelling: the file system might fold the names, so refused.
    # One whose missing end is in another directory does not matter.
    for case, target, expect in (("folded", os.path.join(base, "Backup-copy"), 1),
                                 ("elsewhere", os.path.join(base, "elsewhere", "recipient.txt"), 0)):
        src = os.path.join(base, "spelling-" + case)
        use(src)
        check(hs.save(b"sp", b"P").code == 0, "spelling source")
        os.makedirs(os.path.join(base, "elsewhere"), exist_ok=True)
        os.unlink(os.path.join(src, "recipient.txt"))
        os.symlink(target, os.path.join(src, "recipient.txt"))
        dest = os.path.join(base, "backup-copy" if case == "folded" else "spelling-elsewhere-copy")
        r = rollback_check(src, "--copy-to", dest)
        if expect == 1:
            check(r.code == 1 and b"might treat as the same name" in r.err and not os.path.lexists(dest), ("same parent, other spelling", r))
        else:
            check(r.code == 0 and b"OK:" in r.out, ("control: a dangling target in another directory", r))
    sibling = os.path.join(base, "ovl-sibling")
    r = rollback_check(ovl, "--copy-to", sibling)
    check(r.code == 0 and b"OK:" in r.out, ("control: a sibling copy", r))
    use(ovl)
    check(hs.save(b"o3", b"THREE").code == 0, "the source still saves after a sibling copy")
    # 3q. Store files must be distinct objects. Go truncates recipient.txt
    # in place: a recipient that is the identity or a record under another
    # name (a file bind mount, link count still one) must be refused. The
    # independent copy remains the way back and keeps the original bytes.
    fb = os.path.join(base, "file-bind")
    use(fb)
    check(hs.save(b"fb", b"FILEBIND").code == 0, "file-bind source")
    fb_ident = os.path.join(fb, "identity.txt")
    fb_rec = os.path.join(fb, "recipient.txt")
    fb_record = os.path.join(fb, "secrets", sorted(os.listdir(os.path.join(fb, "secrets")))[0])
    key_bytes = open(fb_ident, "rb").read()
    def with_file_bind(source_file, *args):
        return subprocess.run([ARGS.bwrap, "--unshare-all", "--die-with-parent", "--ro-bind", "/nix", "/nix", "--tmpfs", "/tmp",
                               "--proc", "/proc", "--dev", "/dev", "--bind", ARGS.scratch, ARGS.scratch, "--bind", source_file, fb_rec,
                               "--clearenv", "--setenv", "PATH", ARGS.posix_path, "--setenv", "LANG", "C.UTF-8",
                               "sh", ARGS.rollback_check, *args], capture_output=True, timeout=60)
    for label, source_file in (("identity", fb_ident), ("record", fb_record)):
        p = with_file_bind(source_file, fb)
        check(p.returncode == 1 and b"is the same file as another store file" in p.stdout and b"OK:" not in p.stdout,
              ("recipient bound onto the " + label, p.returncode, p.stdout))
    check(rollback_check(fb).code == 0, "control: distinct recipient file passes")
    os.unlink(fb_rec)
    check(rollback_check(fb).code == 0, "control: absent recipient passes")
    hs.save(b"fb2", b"TWO")  # recreates recipient.txt
    fb_copy = os.path.join(base, "file-bind-copy")
    p = with_file_bind(fb_ident, fb, "--copy-to", fb_copy)
    check(p.returncode == 0 and b"OK:" in p.stdout, ("copy from the aliased store", p.returncode, p.stdout, p.stderr))
    check(open(os.path.join(fb_copy, "identity.txt"), "rb").read() == key_bytes, "the copy keeps the original key bytes")
    use(fb_copy)
    r, clip = go.reveal(b"fb")
    check(r.code == 0 and clip == b"FILEBIND", ("Go reads the independent copy", r, clip))
    # 3j. What a pass certifies: exact-name use only. The helper cannot see
    # decrypted names; in Go's picker row "name TAB path" a legacy name
    # with a tab moves the split, so the picker would act on another path.
    check(b"by exact name" in ok_copy_out and b"Do not use the Go release's picker" in ok_copy_out, ("copy success text", ok_copy_out))
    legacy = os.path.join(base, "legacy-tab")
    use(legacy)
    check(hs.save(b"plain", b"PLAIN").code == 0, "legacy store")
    tab_path = hs.put_record("t.age", b"tab\tname\nTABBED")
    r = rollback_check(legacy)
    check(r.code == 0 and b"by exact name" in r.out and b"Do not use the Go release's picker" in r.out, ("direct success text", r))
    name = hs.decrypt(tab_path).split(b"\n", 1)[0]
    row = name + b"\t" + tab_path.encode()
    parsed_path = row.split(b"\t", 1)[1]  # Go: strings.Cut(line, "\t")
    check(parsed_path != tab_path.encode(), ("inert witness: Go's row parse yields another path", parsed_path))
    r, clip = go.reveal(b"plain")
    check(r.code == 0 and clip == b"PLAIN", ("control: Go's exact-name reveal in that store", r, clip))
    # 3k. The printed command ends the options before the name, so a
    # stored name that looks like a flag is revealed by the pinned Go
    # release instead of starting its picker. Both modes, run as printed.
    flaglike = os.path.join(base, "flag-like")
    use(flaglike)
    check(hs.save(b"-d", b"DASH D").code == 0, "a flag-like stored name")
    stand_in_go = os.path.join(base, "go-as-himitsu-bako")
    os.makedirs(stand_in_go)
    os.symlink(go.binary, os.path.join(stand_in_go, "himitsu-bako"))
    def run_printed(output, name, keep_dashes=True):
        lines = [l for l in output.decode().splitlines() if l.startswith("  SECRET_STORE_DIR=")]
        check(len(lines) == 1 and lines[0].endswith(" himitsu-bako --timeout=0 -- SECRET-NAME"), ("printed command", lines))
        line = lines[0].replace("SECRET-NAME", "'" + name + "'")
        if not keep_dashes:
            line = line.replace(" -- ", " ")
        if os.path.exists(go.fzf_log):
            os.unlink(go.fzf_log)
        go.set_clip(b"")
        p = subprocess.run([which_posix("sh"), "-c", line], capture_output=True, timeout=30, cwd=go.dir,
                           env=dict(go.env, PATH=stand_in_go + ":" + go.env["PATH"]))
        return p.returncode, go.get_clip(), os.path.exists(go.fzf_log)
    r = rollback_check(flaglike)
    check(r.code == 0, ("flag-like store passes", r))
    code, clip, picker = run_printed(r.out, "-d")
    check(code == 0 and clip == b"DASH D" and not picker, ("direct command reveals -d without the picker", code, clip, picker))
    code, clip, picker = run_printed(r.out, "-d", keep_dashes=False)
    check(picker and clip != b"DASH D", ("control: without -- the Go picker starts", code, clip, picker))
    flag_copy = os.path.join(base, "copy-of-flag-like")
    r = rollback_check(flaglike, "--copy-to", flag_copy)
    check(r.code == 0, ("flag-like copy", r))
    code, clip, picker = run_printed(r.out, "-d")
    check(code == 0 and clip == b"DASH D" and not picker, ("copy command reveals -d without the picker", code, clip, picker))
    # 4. Recipient and identity aliases, and permissive directories.
    for case in ("hard-recipient", "symlink-recipient", "identity-to-recipient", "permissive"):
        d = os.path.join(base, case)
        use(d)
        check(hs.save(b"k", b"v").code == 0, case)
        ident, recip = os.path.join(d, "identity.txt"), os.path.join(d, "recipient.txt")
        if case == "hard-recipient":
            os.unlink(recip)
            os.link(ident, recip)
            want = b"has other hard links"
        elif case == "symlink-recipient":
            os.unlink(recip)
            os.symlink("identity.txt", recip)
            want = b"recipient " + recip.encode() + b" is a symbolic link"
        elif case == "identity-to-recipient":
            os.unlink(recip)
            os.rename(ident, recip)
            os.symlink("recipient.txt", ident)
            want = b"identity " + ident.encode() + b" is a symbolic link"
        else:
            os.chmod(d, 0o755)
            want = b"accessible by group or others"
        r = rollback_check(d)
        check(r.code == 1 and want in r.out, (case, r))


# --------------------------------------------------------------------------

FAKE_KEYGEN_TALLY = """
tally = os.environ.get('FAKE_AGE_DECRYPT_LOG')
if tally:
    with open(tally, 'a') as f:
        f.write('k\\n')
os.execv(os.environ['REAL_KEYGEN'], [os.environ['REAL_KEYGEN']] + sys.argv[1:])
"""


def measure():
    """Responsiveness: exact reveal (match last and first in discovery
    order) and picker (full scan, substitute fzf choosing the first row) on
    synthetic stores of several sizes, sequential, warm, median of N
    samples. Every run that contributes a time or a count (warm-up, samples,
    the instrumented run) must exit 0 and leave exactly the expected value
    on the clipboard; otherwise the measurement fails and prints no row."""
    import statistics
    sizes = [int(x) for x in ARGS.measure.split(",")]
    samples = 7

    def validated(env, args, extra, want, what):
        env.set_clip(b"")
        t0 = time.perf_counter()
        r = env.run(args, extra=extra)
        elapsed = (time.perf_counter() - t0) * 1000
        got = env.get_clip()
        check(r.code == 0 and got == want, (env.impl, what, r.code, r.err[-300:], len(got)))
        return elapsed

    def instrumented(env, args, extra, want, what):
        """Count the age and age-keygen processes started by one validated
        run, through wrappers that record each start (both observed)."""
        tally = os.path.join(env.dir, "tally")
        env.use_fake_age()
        env.remove_tool("age-keygen")
        env.add_tool("age-keygen", FAKE_KEYGEN_TALLY)
        env.env["REAL_KEYGEN"] = ARGS.age_keygen
        if os.path.exists(tally):
            os.unlink(tally)
        try:
            validated(env, args, dict(extra, FAKE_AGE_DECRYPT_LOG=tally), want, what)
            lines = open(tally).read().splitlines()
            return lines.count("d"), lines.count("k")
        finally:
            for tool, real in (("age", ARGS.age), ("age-keygen", ARGS.age_keygen)):
                env.remove_tool(tool)
                os.symlink(real, os.path.join(env.tools, tool))

    controlled = False
    for size in sizes:
        envs = {k: Env(k, v) for k, v in ARGS.impls.items() if k in ("go", "haskell")}
        for env in envs.values():
            env.init_store()
            for i in range(size):
                env.put_record(f"secret.{i:05d}.age", f"name-{i:05d}\nvalue-{i}".encode())
        last = f"name-{size - 1:05d}"
        ops = (("exact-last", ["--timeout=0", last], {}, f"value-{size - 1}".encode()),
               ("exact-first", ["--timeout=0", "name-00000"], {}, b"value-0"),
               ("picker", ["--timeout=0"], {"FAKE_FZF_PICK": b"name-00000".hex()}, b"value-0"))
        if "haskell" in envs and not controlled:
            # Control: a failure injected only into the instrumented run,
            # after its first count is recorded, must be rejected.
            env = envs["haskell"]
            for label, args, extra, want in ops:
                try:
                    instrumented(env, args, dict(extra, FAKE_AGE_EXIT_AFTER_TALLY="41"), want, "control")
                except CheckFailed:
                    print(f"MEASURE-CONTROL size={size} op={label} instrumented failure rejected", flush=True)
                else:
                    raise CheckFailed(("instrumented failure control was accepted", label))
            controlled = True
        for impl, env in envs.items():
            for label, args, extra, want in ops:
                validated(env, args, extra, want, (label, "warm-up"))
                times = [validated(env, args, extra, want, (label, "sample")) for _ in range(samples)]
                agep = "n/a (library)"
                if impl == "haskell":
                    decrypts, keygens = instrumented(env, args, extra, want, (label, "instrumented"))
                    agep = f"observed {decrypts} age started + {keygens} age-keygen started (one validated instrumented run)"
                print(f"MEASURE size={size} impl={impl} op={label} samples={samples} median_ms={statistics.median(times):.1f} "
                      f"min_ms={min(times):.1f} max_ms={max(times):.1f} processes={agep}", flush=True)


def main():
    global ARGS
    ap = argparse.ArgumentParser()
    ap.add_argument("--scratch", required=True)
    ap.add_argument("--python", required=True)
    ap.add_argument("--age", required=True)
    ap.add_argument("--age-keygen", required=True)
    ap.add_argument("--fzf", required=True)
    ap.add_argument("--impl", action="append", default=[])
    ap.add_argument("-k", "--only", default="")
    ap.add_argument("--ro-store", default="")
    ap.add_argument("--scrypt-fixture", default="")
    ap.add_argument("--slow", action="store_true")
    ap.add_argument("--measure", default="")
    ap.add_argument("--no-proc", action="store_true")
    ap.add_argument("--posix-path", default="")
    ap.add_argument("--rollback-check", default="")
    ap.add_argument("--close-range-shim", default="")
    ap.add_argument("--readlink-shim", default="")
    ap.add_argument("--pwsh", default="")
    ap.add_argument("--bwrap", default="")
    ARGS = ap.parse_args()
    ARGS.impls = dict(i.split("=", 1) for i in ARGS.impl)
    preflight()
    if ARGS.measure:
        measure()
        return
    packaged_mode = set(ARGS.impls) == {"packaged"}
    for name, fn, only, not_for in SCENARIOS:
        if ARGS.only and ARGS.only not in name:
            continue
        if only == "interop":
            if packaged_mode:
                RESULTS.append((name, "both", "N/A", "packaged mode runs only the packaged wrapper; interop needs --haskell and --go"))
                continue
            missing = {"go", "haskell"} - set(ARGS.impls)
            if missing:
                RESULTS.append((name, "both", "SKIP", "needs both implementations; missing " + ", ".join(sorted(missing))))
                continue
            envs = {k: Env(k, v) for k, v in ARGS.impls.items() if k in ("go", "haskell")}
            run_one(name, "both", lambda: fn(envs))
            continue
        if only == "packaged" and "packaged" not in ARGS.impls:
            RESULTS.append((name, "packaged", "N/A", "needs --packaged"))
            continue
        for impl, binary in impls():
            if (only == "packaged") != (impl == "packaged"):
                RESULTS.append((name, impl, "N/A", "scenario runs against --haskell/--go" if impl == "packaged" else "packaged-only scenario"))
                continue
            if impl in not_for:
                RESULTS.append((name, impl, "N/A", not_for[impl]))
                continue
            env = Env(impl, binary)
            run_one(name, impl, lambda: fn(env))
    failed = [r for r in RESULTS if r[2] == "FAIL"]
    for name, impl, status, detail in RESULTS:
        line = f"{status} [{impl}] {name}"
        if status != "PASS":
            line += f": {detail}"
        print(line)
    counts = {s: sum(1 for r in RESULTS if r[2] == s) for s in ("PASS", "FAIL", "DIFF", "SKIP", "N/A")}
    print("SUMMARY " + " ".join(f"{k.replace('/', '')}={v}" for k, v in counts.items()))
    sys.exit(1 if failed else 0)


def run_one(name, impl, thunk):
    CHECKS[0] = 0
    try:
        thunk()
    except NotApplicable as e:
        status, detail = ("N/A", str(e)) if CHECKS[0] == 0 else ("FAIL", "declared not applicable after asserting: " + str(e))
    except Skipped as e:
        status, detail = "SKIP", str(e)
    except CheckFailed as e:
        status, detail = "FAIL", repr(e.args[0])[:1500]
    except Exception:
        status, detail = "FAIL", traceback.format_exc()[-1500:]
    else:
        status, detail = ("PASS", "") if CHECKS[0] > 0 else ("FAIL", "no assertion executed")
    RESULTS.append((name, impl, status, detail))


def preflight():
    """The sandbox must not expose a display server or network."""
    import socket
    problems = []
    if ARGS.no_proc and os.path.exists("/proc/self"):
        problems.append("/proc is mounted in a --no-proc run")
    if os.path.exists("/tmp/.X11-unix"):
        problems.append("/tmp/.X11-unix is visible")
    for k in ("DISPLAY", "WAYLAND_DISPLAY", "WAYLAND_SOCKET", "DBUS_SESSION_BUS_ADDRESS"):
        if k in os.environ:
            problems.append(f"{k} is set")
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        s.connect("\0/tmp/.X11-unix/X0")
        problems.append("abstract X11 socket reachable")
    except OSError:
        pass
    finally:
        s.close()
    try:
        socket.create_connection(("1.1.1.1", 53), timeout=1).close()
        problems.append("network reachable")
    except OSError:
        pass
    if problems:
        print("PREFLIGHT FAILED: " + "; ".join(problems))
        sys.exit(2)
    print("PREFLIGHT OK: no display sockets, no network, cleared environment")


if __name__ == "__main__":
    main()
