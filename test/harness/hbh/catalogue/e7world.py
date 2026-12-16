"""E7 (1): the read-only world. Each reveal, for each backend, both reveal
routes and both a short and a 1 MiB value, runs once in the ordinary world
and once, as a non-root user, with the store, HOME, TMPDIR and
XDG_RUNTIME_DIR not writable (the substitutes' files live elsewhere, under
sub/). The two runs must behave the same apart from D15, which then does not
apply. Save and rename run again with everything but the existing store not
writable. The baseline is the control: with a positive timeout it needs
$TMPDIR for its staged copy, so its second run differs.

Each reveal also runs with --timeout=1: the cleaner, which needs nothing
writable, clears in both worlds, and D15 never applies to its clear. The
same matrix runs traced in class I (traces.py, EV-9)."""

import os

from . import scenario
from ..core import Call
from .. import expect as E

AGE = ("age", "age-keygen")
BACKENDS = [
    ("pb", ("pbcopy", "pbpaste"), "pbcopy"),
    ("wl", ("wl-copy", "wl-paste"), "wl-copy"),
    ("xclip", ("xclip",), "xclip"),
    ("xsel", ("xsel",), "xsel"),
]


def pick(name):
    return {"fzf": {"default": {"do": "select_name", "name_hex": name.hex()}}}


def big(ctx):
    unit = ctx.canary + b"-big-"
    return (unit * (2 ** 20 // len(unit) + 1))[: 2 ** 20]


def lock(ctx, store_too=True):
    """Take write permission away: the store (directories and files), HOME,
    TMPDIR and XDG_RUNTIME_DIR. The harness restores modes at teardown."""
    def act():
        if store_too:
            for dirpath, dirnames, filenames in os.walk(ctx.store):
                for f in filenames:
                    os.chmod(os.path.join(dirpath, f), 0o400)
            os.chmod(ctx.secrets, 0o500)
            os.chmod(ctx.store, 0o500)
        for d in ("home", "tmp", "run"):
            os.chmod(ctx.path(d), 0o500)
    return act


def non_root(ctx):
    if os.geteuid() == 0:
        ctx.fail("the read-only world needs a non-root user")


def kids(o):
    return [c for c in o["children"] if c["tool"] not in AGE]


def same(ctx, a, b, d15_tool=None):
    """The two runs behave the same: status, streams, clipboard, the tools,
    their arguments, stdio and environment (D15 aside)."""
    for f in ("status", "stdout", "stderr", "clipboard_writes"):
        if a[f] != b[f]:
            ctx.fail("read-only world: %s differs: %r vs %r" % (f, a[f], b[f]))
    ka, kb = kids(a), kids(b)
    view = lambda k: (k["tool"], k["args"], k["stdin"], k["stdout"], k["stderr"], k["extra_fds"], k["session"])
    if [view(k) for k in ka] != [view(k) for k in kb]:
        ctx.fail("read-only world: tools differ: %r vs %r" % ([view(k) for k in ka], [view(k) for k in kb]))
    for x, y in zip(ka, kb):
        dx, dy = x["env_delta"], y["env_delta"]
        if x["tool"] == d15_tool and ctx.side == "port" and x["parent_is_binary"]:
            # D15 applies in the ordinary world and not in the read-only one.
            if dx != ["~TMPDIR"] or dy != []:
                ctx.fail("D15: %s environment %r then %r, expected ['~TMPDIR'] then []" % (x["tool"], dx, dy))
        elif dx != dy or dx:
            ctx.fail("%s environment %r then %r" % (x["tool"], dx, dy))


def reveal(label, subst, writer, route, size, timeout=0):
    def setup(ctx):
        non_root(ctx)
        ctx.make_store(ctx.ident.file_bytes)
        value = big(ctx) if size == "1mib" else ctx.value(b"alpha")
        ctx.secret(b"alpha", value, "Fixt0001")
        ctx.notes["value"] = value

    def calls(ctx):
        t = b"--timeout=%d" % timeout
        argv, tools = ([t, b"alpha"], {}) if route == "name" else ([t], pick(b"alpha"))
        names = subst + (("fzf",) if route == "fzf" else ()) + AGE
        settle = timeout + 12 if timeout else 0
        return [Call(argv, subst=names, tools=tools, deadline=60, settle=settle),
                Call(argv, subst=names, tools=tools, before=lock(ctx), deadline=60, settle=settle)]

    def expect(ctx, obs):
        a, b = obs
        for i, o in enumerate(obs):
            E.exit_ok(ctx, o, i)
            E.clipboard(ctx, o, b"" if timeout else ctx.notes["value"], i)
            E.clipboard_writes(ctx, o, [ctx.notes["value"]] + ([b""] if timeout else []), i)
            E.unchanged(ctx, o, i)
            if not any(k["tool"] == writer for k in kids(o)):
                ctx.fail("call %d: %s did not run" % (i, writer))
            if timeout and not any(not k["parent_is_binary"] for k in kids(o)):
                ctx.fail("call %d: no tool of the cleaner ran" % i)
        same(ctx, a, b, d15_tool="wl-copy")

    # With a positive timeout the baseline is the control of its own scenario
    # (e7-world-control-baseline-timeout: it cannot stage its copy), so these run on the port.
    suffix = "-cleaner" if timeout else ""
    scenario("e7-world-reveal-%s-%s-%s%s" % (label, route, size, suffix), setup=setup, calls=calls, expect=expect,
             tags=("E7",), sides=("port",) if timeout else ("baseline", "port"))


for label, subst, writer in BACKENDS:
    for route in ("name", "fzf"):
        for size in ("short", "1mib"):
            for timeout in (0, 1):
                reveal(label, subst, writer, route, size, timeout)


def writes_elsewhere_locked(command):
    """Save and rename with everything but the existing store not writable."""
    def setup(ctx):
        non_root(ctx)
        ctx.standard_store()
        ctx.clipboard(ctx.canary + b"-new")

    def calls(ctx):
        names = ("pbcopy", "pbpaste", "fzf") + AGE
        if command == "save":
            return [Call([b"-s"], stdin=b"one\n", subst=names),
                    Call([b"-s"], stdin=b"two\n", subst=names, before=lock(ctx, store_too=False))]
        return [Call([b"-r"], stdin=b"gamma\n", subst=names, tools=pick(b"alpha")),
                Call([b"-r"], stdin=b"delta\n", subst=names, tools=pick(b"bravo"), before=lock(ctx, store_too=False))]

    def expect(ctx, obs):
        a, b = obs
        E.exit_ok(ctx, a, 0)
        E.exit_ok(ctx, b, 1)
        if command == "save":
            E.stderr(ctx, a, b'Secret name: Saved "one".\n', 0)
            E.stderr(ctx, b, b'Secret name: Saved "two".\n', 1)
            E.records(ctx, b, {b"alpha": ctx.value(b"alpha"), b"bravo": ctx.value(b"bravo"),
                               b"one": ctx.canary + b"-new", b"two": ctx.canary + b"-new"}, 1)
        else:
            E.stderr(ctx, a, b'New secret name: Renamed "alpha" to "gamma".\n', 0)
            E.stderr(ctx, b, b'New secret name: Renamed "bravo" to "delta".\n', 1)
            E.records(ctx, b, {b"gamma": ctx.value(b"alpha"), b"delta": ctx.value(b"bravo")}, 1)
        va = [(k["tool"], k["args"], k["env_delta"]) for k in kids(a)]
        vb = [(k["tool"], k["args"], k["env_delta"]) for k in kids(b)]
        if va != vb:
            ctx.fail("read-only world: tools differ: %r vs %r" % (va, vb))

    scenario("e7-world-%s-store-only-writable" % command, setup=setup, calls=calls, expect=expect, tags=("E7",))


writes_elsewhere_locked("save")
writes_elsewhere_locked("rename")


def baseline_control():
    """The baseline stages the revealed value in $TMPDIR for its cleaner: in
    the read-only world it cannot, and says so. The comparison must see it."""
    def setup(ctx):
        ctx.standard_store(names=(b"alpha",))

    def calls(ctx):
        return [Call([b"--timeout=1", b"alpha"], settle=2.5),
                Call([b"--timeout=1", b"alpha"], before=lock(ctx), settle=2.5)]

    def expect(ctx, obs):
        a, b = obs
        if a["stderr"] == b["stderr"]:
            ctx.fail("control: the baseline behaved the same in the read-only world: %r" % b["stderr"])

    scenario("e7-world-control-baseline-timeout", setup=setup, calls=calls, expect=expect, sides=("baseline",),
             tags=("E7", "control", "allow_secret_hits", "allow_leftovers"))


baseline_control()
