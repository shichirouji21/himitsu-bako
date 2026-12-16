"""System-call traces, class I (the Linux sandbox): the shapes of W1 (E5)
and W2 (E6), and E7 (3): apart from clipboard tools and substitutes, no
process of the tree creates or opens for writing anything but the files
W1-W3 name, the directories of C7 and the null device, anonymous files
included, and nothing but the null device during a reveal.

age is the pinned tool itself here (no recording substitute), so its own
system calls are in the trace. The baseline serves as a control: its first
save writes identity.txt in place, and with a positive timeout it stages the
secret in $TMPDIR; both must show."""

import glob
import os
import re

from . import scenario
from ..core import Call
from .. import expect as E
from .. import trace as T

SUBST = ("pbcopy", "pbpaste", "wl-copy", "wl-paste", "xclip", "xsel", "fzf")
TAGS = ("class_i", "trace")
OPEN = ("open", "openat", "openat2", "creat")
RENAME = ("rename", "renameat", "renameat2")
LINK = ("link", "linkat")
UNLINK = ("unlink", "unlinkat")


def staged(ctx) -> bytes:
    exe = glob.glob(ctx.root.p("sub", "exe", "*"))
    return os.fsencode(exe[0])


def progs(ctx) -> set:
    return {staged(ctx), os.fsencode(ctx.tools.real_age()), os.fsencode(ctx.tools.real_age_keygen())}


def allowed_for(ctx, kind):
    store = ctx.root.pb("store")
    secrets = store + b"/secrets"
    tmp = re.compile(re.escape(secrets) + rb"/\.hb-new-[A-Za-z0-9]{16}")
    ident_tmp = re.compile(re.escape(store) + rb"/\.hb-identity-[A-Za-z0-9]{16}")
    record = re.compile(re.escape(secrets) + rb"/secret\.[A-Za-z0-9]+\.age")

    def allowed(call, p):
        if p == b"/dev/null":
            return True
        if kind == "reveal":
            return False
        if call in ("mkdir", "mkdirat") and p in (store, secrets):
            return True
        if tmp.fullmatch(p):
            return call in OPEN + RENAME + UNLINK
        if record.fullmatch(p):
            return call in RENAME or (kind == "delete" and call in UNLINK)
        if kind in ("save", "first-save") and p == store + b"/recipient.txt":
            return call in OPEN
        if kind == "first-save":
            if ident_tmp.fullmatch(p):
                return call in OPEN + LINK + UNLINK
            if p == store + b"/identity.txt":
                return call in LINK
        return False

    return allowed


def check(ctx, o, kind, w1_target=None, w2=False):
    ev = o["_trace"]
    if not any(e["prog"] == staged(ctx) for e in ev):
        ctx.fail("the trace holds no event of the binary under test")
        return
    # The trace must show the tools at work: a scenario that decrypts has age events.
    age_events = [e for e in ev if e["prog"] == os.fsencode(ctx.tools.real_age())]
    if not age_events:
        ctx.fail("the trace holds no event of age although the scenario decrypts")
    if kind == "first-save" and not any(e["prog"] == os.fsencode(ctx.tools.real_age_keygen()) for e in ev):
        ctx.fail("the trace holds no event of age-keygen although the scenario makes an identity")
    probs = T.e7_problems(ev, progs(ctx), allowed_for(ctx, kind))
    if w1_target is not None:
        probs += T.w1_problems(ev, staged(ctx), w1_target)
    if w2:
        probs += T.w2_problems(ev, staged(ctx), ctx.root.pb("store", "identity.txt"))
    for p in probs:
        ctx.fail(p)


def store_ab(ctx):
    ctx.standard_store()
    ctx.clipboard(ctx.canary + b"-new")


def pick(name):
    return {"fzf": {"default": {"do": "select_name", "name_hex": name.hex()}}}


def traced(name, setup, call, expect, sides=("port",), tags=()):
    call.subst, call.trace = SUBST, True
    scenario(name, setup=setup, calls=[call], expect=expect, sides=sides, tags=TAGS + tags)


def fixt1(ctx):
    return ctx.root.pb("store", "secrets", "secret.Fixt0001.age")


traced("trace-save-overwrite", store_ab, Call([b"-s"], stdin=b"alpha\n"),
       lambda ctx, obs: (E.exit_ok(ctx, obs[0]), check(ctx, obs[0], "save", w1_target=fixt1(ctx))))


def new_record(ctx, o):
    added = [p for p in o["diff"]["added"] if p.startswith(b"store/secrets/secret.")]
    return ctx.root.pb(added[0].decode()) if len(added) == 1 else b"<no single new record>"


traced("trace-save-new", store_ab, Call([b"-s"], stdin=b"charlie\n"),
       lambda ctx, obs: (E.exit_ok(ctx, obs[0]), check(ctx, obs[0], "save", w1_target=new_record(ctx, obs[0]))))
traced("trace-rename", store_ab, Call([b"-r"], stdin=b"gamma\n", tools=pick(b"alpha")),
       lambda ctx, obs: (E.exit_ok(ctx, obs[0]), check(ctx, obs[0], "rename", w1_target=fixt1(ctx))))
traced("trace-first-save", lambda ctx: ctx.clipboard(ctx.canary), Call([b"-s"], stdin=b"first\n"),
       lambda ctx, obs: (E.exit_ok(ctx, obs[0]),
                         check(ctx, obs[0], "first-save", w1_target=new_record(ctx, obs[0]), w2=True)))
traced("trace-reveal-name", store_ab, Call([b"--timeout=0", b"alpha"]),
       lambda ctx, obs: (E.exit_ok(ctx, obs[0]), check(ctx, obs[0], "reveal")))
traced("trace-reveal-fzf", store_ab, Call([b"--timeout=0"], tools=pick(b"bravo")),
       lambda ctx, obs: (E.exit_ok(ctx, obs[0]), check(ctx, obs[0], "reveal")))
traced("trace-delete", store_ab, Call([b"-d"], tools=pick(b"bravo")),
       lambda ctx, obs: (E.exit_ok(ctx, obs[0]), check(ctx, obs[0], "delete")))


# ------------------------------------------------------------ E7: the traced shapes over the e7world matrix

def e7_matrix():
    """The reveals E7 (1) names (e7world), traced in the ordinary writable
    world: each backend, both routes, a short and a 1 MiB value, without and
    with the cleaner (whose process is in the same trace, under the same
    rule: nothing but the null device). Save and rename as E7 (1) runs them."""
    from .e7world import BACKENDS, big

    for label, subst, _writer in BACKENDS:
        for route in ("name", "fzf"):
            for size in ("short", "1mib"):
                for timeout in (0, 1):
                    def setup(ctx, size=size):
                        ctx.make_store(ctx.ident.file_bytes)
                        value = big(ctx) if size == "1mib" else ctx.value(b"alpha")
                        ctx.secret(b"alpha", value, "Fixt0001")
                        ctx.notes["value"] = value

                    def expect(ctx, obs, timeout=timeout):
                        o = obs[0]
                        E.exit_ok(ctx, o)
                        E.clipboard_writes(ctx, o, [ctx.notes["value"]] + ([b""] if timeout else []))
                        check(ctx, o, "reveal")
                        started = [e for e in o["_trace"] if e["call"] == "execve" and e["ret"] == 0
                                   and b"--internal-clipboard-cleaner" in e["strings"]]
                        if timeout and not started:
                            ctx.fail("the trace holds no start of the cleaner")

                    t = b"--timeout=%d" % timeout
                    argv, tools = ([t, b"alpha"], {}) if route == "name" else ([t], pick(b"alpha"))
                    call = Call(argv, tools=tools, settle=timeout + 12 if timeout else 0, deadline=60)
                    scenario("trace-e7-reveal-%s-%s-%s%s" % (label, route, size, "-cleaner" if timeout else ""),
                             setup=setup, calls=[call], expect=expect, sides=("port",), tags=TAGS + ("E7",))
                    call.subst, call.trace = subst + (("fzf",) if route == "fzf" else ()), True


e7_matrix()

# ------------------------------------------------------------ controls on the baseline

def expect_red(kind, pattern, w2=False):
    def expect(ctx, obs):
        o = obs[0]
        E.exit_ok(ctx, o)
        probs = T.e7_problems(o["_trace"], progs(ctx), allowed_for(ctx, kind))
        if w2:
            probs += T.w2_problems(o["_trace"], staged(ctx), ctx.root.pb("store", "identity.txt"))
        if not any(re.search(pattern, p) for p in probs):
            ctx.fail("control: the trace check did not see %r in the baseline; it reported %r" % (pattern, probs[:5]))
    return expect


# The baseline writes identity.txt with a truncating open (W2 red).
traced("trace-control-baseline-first-save", lambda ctx: ctx.clipboard(ctx.canary), Call([b"-s"], stdin=b"first\n"),
       expect_red("first-save", r"W2: openat touches identity\.txt", w2=True), sides=("baseline",), tags=("control",))
# The baseline stages the revealed secret in $TMPDIR for its cleaner (E7 (3) red).
traced("trace-control-baseline-reveal-staging", store_ab, Call([b"--timeout=1", b"alpha"], settle=3),
       expect_red("reveal", r"himitsu-bako-clear-"), sides=("baseline",),
       tags=("control", "allow_secret_hits", "allow_leftovers"))


# ------------------------------------------------------------ C2: the reset before the command's final wait


def exit_reset(name, argv, status):
    def expect(ctx, obs):
        o = obs[0]
        if o["status"] != ["exit", status]:
            ctx.fail("status %r, expected exit %d" % (o["status"], status))
        for p in T.exit_reset_problems(o["_trace"], staged(ctx)):
            ctx.fail(p)

    call = Call(argv)
    call.trace_calls = T.EXIT_CALLS
    traced(name, lambda ctx: None, call, expect, tags=("C2",))


exit_reset("trace-exit-reset-help", [b"-h"], 0)
exit_reset("trace-exit-reset-usage-error", [b"-no-such-flag"], 1)
