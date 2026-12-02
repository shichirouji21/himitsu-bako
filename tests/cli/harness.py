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
log = os.environ.get('FAKE_LOG')
if log:
    open(log, 'a').write(os.path.basename(sys.argv[0]) + ' ' + ' '.join(sys.argv[1:]) + '\\n')
if os.environ.get('FAKE_FAIL_' + os.path.basename(sys.argv[0]).replace('-', '_').replace('.', '_')):
    sys.exit(1)
sys.stdout.buffer.write(open(os.environ['FAKE_CLIP'], 'rb').read())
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


def check(cond, detail):
    if not cond:
        raise CheckFailed(detail)


def scenario(name, only=None):
    """Decorator: run the function once per implementation."""

    def wrap(fn):
        SCENARIOS.append((name, fn, only))
        return fn

    return wrap


SCENARIOS = []


def per_impl(go, haskell):
    """Select an expectation for an approved difference."""
    return {"go": go, "haskell": haskell}


def note_difference(name, impl, text):
    RESULTS.append((name, impl, "DIFF", text))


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
    for raw in (b"", b"garbage", b"99\tzzz\n"):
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


@scenario("identical labels select distinct records")
def _(env):
    env.init_store()
    env.put_record("a.age", b"same\nFIRST")
    env.put_record("b.age", b"same\nSECOND")
    if env.impl == "go":
        return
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
mode = os.environ.get('FAKE_AGE_MODE', '')
real = os.environ['REAL_AGE']
if '--encrypt' in sys.argv[1:] or '-e' in sys.argv[1:]:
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


@scenario("failed or partial encryption publishes nothing and keeps prior data")
def _(env):
    env.save(b"keep", b"original value")
    before = {n: open(os.path.join(env.secrets, n), "rb").read() for n in env.records()}
    env.remove_tool("age")
    env.add_tool("age", FAKE_AGE)
    env.env["REAL_AGE"] = ARGS.age
    if env.impl == "go":
        return  # the baseline uses its own library, not the age executable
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
    ARGS = ap.parse_args()
    ARGS.impls = dict(i.split("=", 1) for i in ARGS.impl)
    preflight()
    for name, fn, only in SCENARIOS:
        if ARGS.only and ARGS.only not in name:
            continue
        if only == "interop":
            if not {"go", "haskell"} <= set(ARGS.impls):
                RESULTS.append((name, "both", "SKIP", "needs both implementations"))
                continue
            envs = {k: Env(k, v) for k, v in ARGS.impls.items()}
            run_one(name, "both", lambda: fn(envs))
            continue
        for impl, binary in impls():
            env = Env(impl, binary)
            run_one(name, impl, lambda: fn(env))
    failed = [r for r in RESULTS if r[2] == "FAIL"]
    for name, impl, status, detail in RESULTS:
        line = f"{status} [{impl}] {name}"
        if status != "PASS":
            line += f": {detail}"
        print(line)
    counts = {s: sum(1 for r in RESULTS if r[2] == s) for s in ("PASS", "FAIL", "DIFF", "SKIP")}
    print("SUMMARY " + " ".join(f"{k}={v}" for k, v in counts.items()))
    sys.exit(1 if failed else 0)


def run_one(name, impl, thunk):
    try:
        thunk()
        RESULTS.append((name, impl, "PASS", ""))
    except CheckFailed as e:
        RESULTS.append((name, impl, "FAIL", repr(e.args[0])[:1500]))
    except Exception:
        RESULTS.append((name, impl, "FAIL", traceback.format_exc()[-1500:]))


def preflight():
    """The sandbox must not expose a display server or network."""
    import socket
    problems = []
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
