"""Scenarios with explicit expectations for what only the Haskell version can
meet (E3): age unavailable (D9) or failing (A5), faults at each step of a
write (E5, W1, P1), signals while a tool is held at each step (E5, A7),
first saves that race (E6, W2, D4), a duplicate renamed while the save is
held before its second look (D16), and completions in another order (A6).

The age substitute picks its behaviour by the port's step: decrypt, verify
(a decrypt of the port's temporary file), encrypt; for age-keygen generate
and recipient. Each step numbers its own calls."""

import glob
import os
import re
import signal

from . import scenario
from ..core import Call, run_aside, sha
from ..runner import Step
from .. import expect as E

PORT = ("port",)
AGE_MISSING = E.err(b"age is not installed. Install age, for example: brew install age, apt install age, or dnf install age")


def age(**steps):
    """Substitute behaviour for age by step: decrypt=, verify=, encrypt=."""
    return {"age": {"steps": {k: v for k, v in steps.items()}}}


def keygen(**steps):
    return {"age-keygen": {"steps": {k: v for k, v in steps.items()}}}


def every(action):
    return {"default": action}


def pick(name):
    return {"fzf": {"default": {"do": "select_name", "name_hex": name.hex()}}}


def store_ab(ctx):
    ctx.standard_store()
    ctx.clipboard(ctx.canary + b"-new")


def intact(ctx, o, call=0):
    """The store as set up: both records with their values, nothing added."""
    E.records(ctx, o, {b"alpha": ctx.value(b"alpha"), b"bravo": ctx.value(b"bravo")}, call)
    E.unchanged(ctx, o, call)


# ------------------------------------------------------------ D9: age unavailable

def d9_missing(label, argv, stdin=b"", setup=store_ab, tools=None, expect_tree=None):
    def expect(ctx, obs):
        o = obs[0]
        E.exit_fail(ctx, o)
        E.stdout(ctx, o, b"")
        E.stderr(ctx, o, AGE_MISSING)
        if expect_tree:
            expect_tree(ctx, o)
        else:
            intact(ctx, o)
        E.no_children(ctx, o)
        E.clipboard_writes(ctx, o, [])

    scenario("d9-age-missing-" + label, setup=setup,
             calls=[Call(argv, stdin=stdin, with_age=False, tools=tools or {})],
             expect=expect, sides=PORT, tags=("d-row", "D9"))


d9_missing("save", [b"-s"], stdin=b"newone\n")
d9_missing("reveal-name", [b"alpha"])
d9_missing("reveal-fzf", [], tools=pick(b"alpha"))
d9_missing("delete", [b"-d"], tools=pick(b"alpha"))
d9_missing("rename", [b"-r"], stdin=b"gamma\n", tools=pick(b"alpha"))
d9_missing("first-save", [b"-s"], stdin=b"newone\n",
           setup=lambda ctx: ctx.clipboard(ctx.canary),
           # The directory step of C7 runs first, as for every save; no identity is created.
           expect_tree=lambda ctx, o: E.tree_changes(ctx, o, added=[rb"store", rb"store/secrets"]))


def d9_unneeded(label, argv, setup, want):
    """Commands that need no age call behave as before without age (both sides)."""
    def expect(ctx, obs):
        o = obs[0]
        status, out, err = want(ctx)
        E.status(ctx, o, *status)
        E.stdout(ctx, o, out)
        E.stderr(ctx, o, err)
        E.unchanged(ctx, o)
        E.no_children(ctx, o)

    scenario("d9-no-age-" + label, setup=setup, calls=[Call(argv, with_age=False)], expect=expect,
             tags=("d-row", "D9"))


VERSION = {"baseline": b"himitsu-bako 1.1.0\n", "port": b"himitsu-bako 2.0.3\n"}
d9_unneeded("help", [b"-h"], lambda ctx: None, lambda ctx: (("exit", 0), b"", E.usage(ctx.side)))
d9_unneeded("version", [b"--version"], lambda ctx: None, lambda ctx: (("exit", 0), VERSION[ctx.side], b""))
d9_unneeded("flag-error", [b"--bogus"], lambda ctx: None,
            lambda ctx: (("exit", 1), b"", E.flag_error(ctx.side, b"flag provided but not defined: -bogus")))
d9_unneeded("empty-store-name", [b"alpha"], lambda ctx: ctx.make_store(ctx.ident.file_bytes),
            lambda ctx: (("exit", 1), b"", E.err(b"no secrets saved yet")))
d9_unneeded("empty-store-fzf", [], lambda ctx: ctx.make_store(ctx.ident.file_bytes),
            lambda ctx: (("exit", 1), b"", E.err(b"no secrets saved yet")))
d9_unneeded("bad-name", [b"a\tb"], lambda ctx: ctx.standard_store(),
            lambda ctx: (("exit", 1), b"", E.err(b"secret name must not contain tabs or newlines")))


# ------------------------------------------------------------ C2: no garbage collection while the command waits

# After the collection that GHC's runtime does by default when the program has been idle for 0.3 s, a signal can be
# without effect on macOS (docs/maintainer.md, the runtime's options). It happens in one of about 1,000 signals, so
# no single run shows it; what can be shown is that the program under test was built with the option that turns that
# collection off. The linker puts the options into the executable as a string of their own.


def without_idle_collection(ctx, obs):
    E.exit_ok(ctx, obs[0])
    with open(glob.glob(ctx.path("sub", "exe", "*"))[0], "rb") as f:
        data = f.read()
    # A string among strings: the four bytes alone can also come about in a symbol table.
    everywhere = len(re.findall(rb"(?<=\x00)-I0(?=\x00)", data))
    found = len(re.findall(rb"(?<=[\x20-\x7e]\x00)-I0(?=\x00)|(?<=\x00)-I0(?=\x00[\x20-\x7e]{3})", data))
    if found != 1 and everywhere != 1:
        ctx.fail("the program does not carry the runtime option -I0 (found %d times)" % found)


scenario("c2-no-collection-while-waiting", setup=lambda ctx: None, calls=[Call([b"--version"])], expect=without_idle_collection,
         sides=("port",), tags=("C2",))


# ------------------------------------------------------------ A5: age failing during discovery

DISCOVERY_COMMANDS = [
    ("name", [b"alpha"], b"", {}),
    ("fzf", [], b"", pick(b"alpha")),
    ("delete", [b"-d"], b"", pick(b"alpha")),
    ("rename", [b"-r"], b"gamma\n", pick(b"alpha")),
    ("save", [b"-s"], b"alpha\n", {}),
]
DISCOVERY_FAULTS = [
    ("exit2", {"do": "exit", "code": 2}, b"age failed: exit status 2"),
    ("exit127", {"do": "exit", "code": 127}, b"age failed: exit status 127"),
    ("killed", {"do": "signal", "sig": int(signal.SIGKILL)}, b"age failed: signal: killed"),
    ("terminated", {"do": "signal", "sig": int(signal.SIGTERM)}, b"age failed: signal: terminated"),
]

for label, argv, stdin, tools in DISCOVERY_COMMANDS:
    for fault, action, text in DISCOVERY_FAULTS:
        def expect(ctx, obs, label=label, text=text):
            o = obs[0]
            E.exit_fail(ctx, o)
            E.stdout(ctx, o, b"")
            E.stderr(ctx, o, (b"Secret name: " if label == "save" else b"") + E.err(text))
            intact(ctx, o)
            # Discovery comes before fzf (C9) and, in a save, after the clipboard read.
            E.children(ctx, o, ["pbpaste"] if label == "save" else [])
            E.clipboard_writes(ctx, o, [])

        scenario("a5-discovery-%s-%s" % (fault, label), setup=store_ab,
                 calls=[Call(argv, stdin=stdin, tools=dict(tools, **age(decrypt=every(action))))],
                 expect=expect, sides=PORT, tags=("A5",))


# ------------------------------------------------------------ E5: faults at each step of a write

def save_call(tools):
    return Call([b"-s"], stdin=b"alpha\n", tools=tools)


def rename_call(tools):
    return Call([b"-r"], stdin=b"gamma\n", tools=dict(pick(b"alpha"), **tools))


WRITE_FAULTS = [
    # label, substitute tools, the cause the port reports
    ("encrypt-fails", age(encrypt=every({"do": "exit", "code": 1})), rb"age failed: exit status 1"),
    ("encrypt-killed", age(encrypt=every({"do": "signal", "sig": int(signal.SIGKILL)})), rb"age failed: signal: killed"),
    ("encrypt-garbage", age(encrypt=every({"do": "exit0_garbage"})), rb"the new ciphertext does not decrypt: .+"),
    # P1: a valid ciphertext of the same name with the secret one byte short.
    ("encrypt-other-payload", age(encrypt=every({"do": "exit0_other_payload"})),
     rb"the new ciphertext does not decrypt to the intended payload"),
    ("verify-unreadable", age(verify=every({"do": "exit", "code": 1})), rb"the new ciphertext does not decrypt: age failed"),
    ("verify-fails", age(verify=every({"do": "exit", "code": 2})), rb"age failed: exit status 2"),
    ("verify-killed", age(verify=every({"do": "signal", "sig": int(signal.SIGKILL)})), rb"age failed: signal: killed"),
    ("recipient-fails", keygen(recipient=every({"do": "exit", "code": 2})), rb"age failed: exit status 2"),
]

for label, tools, cause in WRITE_FAULTS:
    def expect_save(ctx, obs, label=label, cause=cause):
        o = obs[0]
        E.exit_fail(ctx, o)
        prompt = b"" if label == "recipient-fails" else b"Secret name: "
        E.stderr_re(ctx, o, prompt.replace(b" ", rb"\ ") + rb"Error: " + cause + rb"\n")
        intact(ctx, o)  # the prior file's hash is unchanged; no temporary file is left

    def expect_rename(ctx, obs, label=label, cause=cause):
        o = obs[0]
        E.exit_fail(ctx, o)
        if label == "recipient-fails":
            want = rb"New\ secret\ name:\ Error: " + cause + rb"\n"
        else:
            want = rb'New\ secret\ name:\ Error: failed to rename "alpha": ' + cause + rb"\n"
        E.stderr_re(ctx, o, want)
        intact(ctx, o)

    scenario("e5-save-" + label, setup=store_ab, calls=[save_call(tools)], expect=expect_save, sides=PORT, tags=("E5",))
    scenario("e5-rename-" + label, setup=store_ab, calls=[rename_call(tools)], expect=expect_rename, sides=PORT,
             tags=("E5",))


def expect_saved(ctx, obs):
    o = obs[0]
    E.exit_ok(ctx, o)
    E.stderr(ctx, o, b'Secret name: Saved "alpha".\n')
    E.records(ctx, o, {b"alpha": ctx.canary + b"-new", b"bravo": ctx.value(b"bravo")})
    E.tree_changes(ctx, o, changed=[rb"store/secrets/secret\.Fixt0001\.age"])


def expect_renamed(ctx, obs):
    o = obs[0]
    E.exit_ok(ctx, o)
    E.stderr(ctx, o, b'New secret name: Renamed "alpha" to "gamma".\n')
    E.records(ctx, o, {b"gamma": ctx.value(b"alpha"), b"bravo": ctx.value(b"bravo")})
    E.tree_changes(ctx, o, changed=[rb"store/secrets/secret\.Fixt0001\.age"])


# The controls: the same writes without a fault change the file (through the recording substitutes).
scenario("e5-control-save-no-fault", setup=store_ab, calls=[save_call({})], expect=expect_saved, sides=PORT,
         tags=("E5", "control"))
scenario("e5-control-rename-no-fault", setup=store_ab, calls=[rename_call({})], expect=expect_renamed, sides=PORT,
         tags=("E5", "control"))

# The rename's second discovery, after the prompt (C14), meets a tool failure.
scenario("e5-rename-second-discovery-fails", setup=store_ab,
         calls=[rename_call(age(decrypt={"calls": {"3": {"do": "exit", "code": 2}, "4": {"do": "exit", "code": 2}}}))],
         expect=lambda ctx, obs: (E.exit_fail(ctx, obs[0]),
                                  E.stderr(ctx, obs[0], b"New secret name: " + E.err(b"age failed: exit status 2")),
                                  intact(ctx, obs[0])),
         sides=PORT, tags=("E5", "A5"))


# ------------------------------------------------------------ E5: signals while a tool is held

HELD_SAVE_STEPS = [
    ("recipient", keygen, b""),
    ("decrypt", age, b"Secret name: "),
    ("encrypt", age, b"Secret name: "),
    ("verify", age, b"Secret name: "),
]
HELD_RENAME_STEPS = [
    ("decrypt", age, b""),  # the first discovery, before fzf
    ("encrypt", age, b"New secret name: "),
    ("verify", age, b"New secret name: "),
]


def release_after_exit(ctx, call, label):
    """After SIGKILL: once the binary is gone, the harness releases the
    orphaned child, which then runs on; the store must still be as stated."""
    def release():
        with open(os.path.join(ctx.root.sub, "release", label), "wb"):
            pass
    call.after_exit = release
    call.settle = 2.0


def held_scenario(command, step, maker, prompt, sig):
    killed = sig == signal.SIGKILL

    def calls(ctx):
        hold = maker(**{step: every({"hold": "held"})})
        call = save_call(hold) if command == "save" else rename_call(hold)
        call.steps = [Step("wait_hold", "held", timeout=20), Step("signal", int(sig))]
        if killed:
            release_after_exit(ctx, call, "held")
        return [call]

    def expect(ctx, obs):
        o = obs[0]
        E.status(ctx, o, "signal", int(sig))
        E.stdout(ctx, o, b"")
        E.stderr(ctx, o, prompt)
        E.records(ctx, o, {b"alpha": ctx.value(b"alpha"), b"bravo": ctx.value(b"bravo")})
        d = o["diff"]
        temps = [p for p in d["added"] if os.path.basename(p).startswith(b".hb-new-")]
        if d["removed"] or d["changed"] or len(temps) != len(d["added"]):
            ctx.fail("store changed: %r" % d)
        if temps and not (killed and step == "verify"):
            # A catchable signal removes the temporary file (W1); after SIGKILL
            # only the verification step can leave one behind.
            ctx.fail("temporary files left: %r" % temps)
        if not killed:
            E.no_pending(ctx, o)
        E.clipboard_writes(ctx, o, [])

    scenario("e5-%s-%s-held-at-%s" % (command, sig.name.lower(), step), setup=store_ab, calls=calls, expect=expect,
             sides=PORT, tags=("E5", "A7") + (("allow_leftovers",) if killed else ()))


for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGKILL):
    for step, maker, prompt in HELD_SAVE_STEPS:
        held_scenario("save", step, maker, prompt, sig)
    for step, maker, prompt in HELD_RENAME_STEPS:
        held_scenario("rename", step, maker, prompt, sig)


def first_save_held(sig):
    """SIGTERM/SIGINT/SIGKILL while age-keygen generates the first identity:
    afterwards the store holds nothing but its directories (E6)."""
    killed = sig == signal.SIGKILL

    def calls(ctx):
        call = Call([b"-s"], stdin=b"x\n", tools=keygen(generate=every({"hold": "held"})),
                    steps=[Step("wait_hold", "held", timeout=20), Step("signal", int(sig))])
        if killed:
            release_after_exit(ctx, call, "held")
        return [call]

    def expect(ctx, obs):
        o = obs[0]
        E.status(ctx, o, "signal", int(sig))
        E.stderr(ctx, o, b"Creating local age identity at " + ctx.root.pb("store", "identity.txt") + b"\n")
        E.tree_changes(ctx, o, added=[rb"store", rb"store/secrets"])
        if not killed:
            E.no_pending(ctx, o)

    scenario("e6-first-save-%s-held-at-generate" % sig.name.lower(), setup=lambda ctx: ctx.clipboard(ctx.canary),
             calls=calls, expect=expect, sides=PORT, tags=("E6",) + (("allow_leftovers",) if killed else ()),
             machines=("linux",))  # macOS: pi-new-sig* hold a first save at each of its steps


for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGKILL):
    first_save_held(sig)


# ------------------------------------------------------------ E6: two first saves race (W2, D4)

def race(label, held_step):
    """The first save is held at `held_step` of identity creation; a second
    save runs to the end meanwhile; then the first is released. One identity
    must decrypt both secrets, D4 must not fire, and the store directory holds
    nothing but identity.txt, recipient.txt and secrets/."""
    second_value = b"-second"
    first_value = b"-first"

    def calls(ctx):
        call = Call([b"-s"], stdin=b"one\n", tools=keygen(**{held_step: {"calls": {"1": {"hold": "first"}}}}))

        def second():
            ctx.notes["second"] = run_aside(ctx, call, [b"-s"], stdin=b"two\n")
            ctx.clipboard(ctx.canary + first_value)

        call.steps = [Step("wait_hold", "first", timeout=20), Step("call", second), Step("release", "first")]
        return [call]

    def setup(ctx):
        ctx.clipboard(ctx.canary + second_value)

    def expect(ctx, obs):
        o = obs[0]
        creating = b"Creating local age identity at " + ctx.root.pb("store", "identity.txt") + b"\n"
        E.exit_ok(ctx, o)
        E.stderr(ctx, o, creating + b'Secret name: Saved "one".\n')
        two = ctx.notes.get("second") or {}
        want_two = (creating if held_step == "generate" else b"") + b'Secret name: Saved "two".\n'
        if two.get("status") != ["exit", 0] or two.get("stderr") != want_two:
            ctx.fail("second save: %r, expected exit 0 and %r" % (two, want_two))
        # The independent reader uses the store's identity.txt: both secrets decrypt with it.
        E.records(ctx, o, {b"one": ctx.canary + first_value, b"two": ctx.canary + second_value})
        top = sorted(p for p in o["tree"] if p.startswith(b"store/") and p.count(b"/") == 1)
        if top != [b"store/identity.txt", b"store/recipient.txt", b"store/secrets"]:
            ctx.fail("store directory holds %r" % top)

    scenario("e6-race-first-held-at-" + label, setup=setup, calls=calls, expect=expect, sides=PORT,
             tags=("E6", "W2", "D4"), machines=("linux",))  # macOS: pi-two-first-saves


race("generate", "generate")
race("recipient", "recipient")


# ------------------------------------------------------------ D16: a duplicate renamed during the save

def d16_renamed_while_held():
    """Two records named dup; the save of dup is held before its second look
    at the duplicate it did not overwrite (that look is the 2nd verify-free
    decrypt after the commit); meanwhile the harness replaces that duplicate
    with a record named other. The renamed record must survive."""
    def setup(ctx):
        ctx.make_store(ctx.ident.file_bytes)
        ctx.secret(b"dup", ctx.canary + b"-first", "Fixt0001")
        ctx.secret(b"dup", ctx.canary + b"-second", "Fixt0002")
        ctx.clipboard(ctx.canary + b"-new")

    def calls(ctx):
        # Discovery decrypts the two records (decrypt calls 1, 2); the second look is decrypt call 3.
        call = Call([b"-s"], stdin=b"dup\n", tools=age(decrypt={"calls": {"3": {"hold": "second-look"}}}))

        def rename_dup():
            from .. import fixtures
            path = ctx.path("store", "secrets", "secret.Fixt0002.age")
            ct = fixtures.encrypt(ctx.tools, ctx.ident.recipient, fixtures.payload(b"other", ctx.canary + b"-second"))
            tmp = path + ".harness"
            ctx.write(tmp, ct)
            os.replace(tmp, path)

        call.steps = [Step("wait_hold", "second-look", timeout=20), Step("call", rename_dup), Step("release", "second-look")]
        return [call]

    def expect(ctx, obs):
        o = obs[0]
        E.exit_ok(ctx, o)
        E.stderr(ctx, o, b'Secret name: Saved "dup".\n')
        E.records(ctx, o, {b"dup": ctx.canary + b"-new", b"other": ctx.canary + b"-second"})
        E.tree_changes(ctx, o, changed=[rb"store/secrets/secret\.Fixt0001\.age", rb"store/secrets/secret\.Fixt0002\.age"])

    scenario("d16-duplicate-renamed-before-second-look", setup=setup, calls=calls, expect=expect, sides=PORT,
             tags=("d-row", "D16"))


d16_renamed_while_held()


def d16_second_look(label, action, keep):
    """The second look at the duplicate fails in another way: the file stays
    unless the look decrypts it with the saved name; the save succeeds."""
    def setup(ctx):
        ctx.make_store(ctx.ident.file_bytes)
        ctx.secret(b"dup", ctx.canary + b"-first", "Fixt0001")
        ctx.secret(b"dup", ctx.canary + b"-second", "Fixt0002")
        ctx.clipboard(ctx.canary + b"-new")

    def expect(ctx, obs):
        o = obs[0]
        E.exit_ok(ctx, o)
        E.stderr(ctx, o, b'Secret name: Saved "dup".\n')
        if keep:
            E.tree_changes(ctx, o, changed=[rb"store/secrets/secret\.Fixt0001\.age"])
        else:
            E.tree_changes(ctx, o, changed=[rb"store/secrets/secret\.Fixt0001\.age"],
                           removed=[rb"store/secrets/secret\.Fixt0002\.age"])

    scenario("d16-second-look-" + label, setup=setup,
             calls=[Call([b"-s"], stdin=b"dup\n", tools=age(decrypt={"calls": {"3": action}}))],
             expect=expect, sides=PORT, tags=("d-row", "D16"))


d16_second_look("tool-failure", {"do": "exit", "code": 2}, keep=True)
d16_second_look("killed", {"do": "signal", "sig": int(signal.SIGKILL)}, keep=True)
d16_second_look("unreadable", {"do": "exit", "code": 1}, keep=True)
d16_second_look("control-removes", {}, keep=False)


# ------------------------------------------------------------ A6: completions in another order; the bound

def a6_reorder():
    names = [b"r%02d" % i for i in range(6)]

    def setup(ctx):
        ctx.make_store(ctx.ident.file_bytes)
        for i, n in enumerate(names):
            ctx.secret(n, ctx.value(n), "Ord%05d" % i)

    def calls(ctx):
        # Earlier calls answer later: completions arrive in reverse order of starts.
        slow = {"calls": {str(i + 1): {"do": "delay_pass", "ms": 100 * (6 - i)} for i in range(6)}}
        return [Call([b"--timeout=0"], tools=dict(pick(b"r03"), **age(decrypt=slow))),
                Call([b"--timeout=0"], tools=pick(b"r03"))]

    def expect(ctx, obs):
        lines = []
        for i, o in enumerate(obs):
            E.exit_ok(ctx, o, i)
            E.clipboard(ctx, o, ctx.value(b"r03"), i)
            fzf = [c for c in o["children"] if c["tool"] == "fzf"]
            lines.append(fzf[0].get("lines_hex") if fzf else None)
        if lines[0] is None or lines[0] != lines[1]:
            ctx.fail("fzf input differs with reordered completions: %r vs %r" % lines)

    scenario("a6-reordered-completions", setup=setup, calls=calls, expect=expect, sides=PORT, tags=("A6",))


a6_reorder()


# Runs the real age and notes when it ended. It has a child, which the scenario may allow itself: it sends
# no signal, so nothing is ended before that child is.
AGE_NOTING_ITS_END = """import os, subprocess, sys, time
status = subprocess.run([%r] + sys.argv[1:]).returncode
with open(os.path.join(%r, "end.%%d" %% os.getpid()), "w") as f:
    f.write(repr(time.time()))
sys.exit(status)
"""


def a6_bound(n=24, bound=8):
    def setup(ctx):
        ctx.make_store(ctx.ident.file_bytes)
        for i in range(n):
            ctx.secret(b"s%02d" % i, ctx.value(b"s%02d" % i), "Bnd%05d" % i)

    def expect(ctx, obs):
        o = obs[0]
        E.exit_ok(ctx, o)
        # Each child's whole life: from the substitute's start to the end of the tool it became, by process id.
        ends = {}
        for e in os.listdir(ctx.path("sub", "holding")):
            with open(ctx.path("sub", "holding", e)) as f:
                ends[int(e.removeprefix("end."))] = float(f.read())
        spans = [(c["t_start"], ends[c["pid"]]) for c in o["children"]
                 if c["tool"] == "age" and c["t_start"] and c["pid"] in ends]
        if len(spans) != n + 1:
            ctx.fail("%d age children with lifetimes, expected %d" % (len(spans), n + 1))
        events = sorted([(s, 1) for s, _ in spans] + [(e, -1) for _, e in spans])
        live = peak = 0
        for _, d in events:
            live += d
            peak = max(peak, live)
        if peak > bound:
            ctx.fail("%d age children alive at once, bound %d" % (peak, bound))
        if peak < 2:
            ctx.fail("discovery ran one child at a time (peak %d): the bound is not exercised" % peak)
        ctx.notes["peak"] = peak

    def calls(ctx):
        tool = ctx.script("age-noting-its-end", AGE_NOTING_ITS_END % (ctx.tools.real_age(), ctx.path("sub", "holding")))
        return [Call([b"--timeout=0", b"s07"], tools=age(decrypt=every({"do": "delay_pass", "ms": 150, "real": tool})))]

    scenario("a6-bound-of-live-children", setup=setup, calls=calls, expect=expect, sides=PORT, tags=("A6",))


a6_bound()


# ------------------------------------------------------------ E13: descriptors with many records

def descriptors_many(n=500):
    """A7: with 500 records, every child
    (every age child of the port's discovery, the clipboard writer) holds its
    three standard descriptors and nothing else; the universal check of every
    scenario applies, and this one asserts that the children were there."""
    def setup(ctx):
        ctx.make_store(ctx.ident.file_bytes)
        for i in range(n):
            ctx.secret(b"m%03d" % i, ctx.value(b"m%03d" % i), "Many%04d" % i)

    def expect(ctx, obs):
        o = obs[0]
        E.exit_ok(ctx, o)
        E.clipboard(ctx, o, ctx.value(b"m499"))
        ages = [c for c in o["children"] if c["tool"] == "age"]
        want = n + 1 if ctx.side == "port" else 0
        if len(ages) != want:
            ctx.fail("%d age children recorded, expected %d" % (len(ages), want))
        if any(c["extra_fds"] for c in o["children"]):
            ctx.fail("children with extra descriptors: %r" % [(c["tool"], c["extra_fds"]) for c in o["children"]
                                                               if c["extra_fds"]][:5])

    scenario("e13-descriptors-%d-records" % n, setup=setup,
             calls=[Call([b"--timeout=0", b"m499"], deadline=120)], expect=expect, tags=("E13", "A7"))


descriptors_many()


# ------------------------------------------------------------ D9 per tool

def keygen_missing(label, argv, stdin, tools, port_fails, normal):
    """Only age-keygen is missing (age is the recording substitute in front of
    the pinned age; age-keygen is nowhere on PATH). Reveal (both routes) and
    delete need age only and behave as the baseline; save and rename need
    both and stop with D9's message, with nothing created, prompted or
    started."""
    def calls(ctx):
        names = ("pbcopy", "pbpaste", "wl-copy", "wl-paste", "xclip", "xsel", "fzf", "age")
        return [Call(argv, stdin=stdin, tools=tools, with_age=False, subst=names)]

    def expect(ctx, obs):
        o = obs[0]
        if ctx.side == "port" and port_fails:
            E.exit_fail(ctx, o)
            E.stdout(ctx, o, b"")
            E.stderr(ctx, o, AGE_MISSING)
            E.unchanged(ctx, o)
            E.children(ctx, o, [], ignore=())
            E.clipboard_writes(ctx, o, [])
            return
        normal(ctx, o)

    scenario("d9-only-age-keygen-missing-" + label, setup=store_ab, calls=calls, expect=expect,
             tags=("d-row", "D9"))


def revealed(ctx, o):
    E.exit_ok(ctx, o)
    E.stderr(ctx, o, b"")
    E.clipboard(ctx, o, ctx.value(b"alpha"))
    E.unchanged(ctx, o)


keygen_missing("reveal-name", [b"--timeout=0", b"alpha"], b"", {}, False, revealed)
keygen_missing("reveal-fzf", [b"--timeout=0"], b"", pick(b"alpha"), False, revealed)
keygen_missing("delete", [b"-d"], b"", pick(b"alpha"), False,
               lambda ctx, o: (E.exit_ok(ctx, o), E.stderr(ctx, o, b'Deleted "alpha".\n'),
                               E.tree_changes(ctx, o, removed=[rb"store/secrets/secret\.Fixt0001\.age"])))
keygen_missing("save", [b"-s"], b"gamma\n", {}, True,
               lambda ctx, o: (E.exit_ok(ctx, o), E.stderr(ctx, o, b'Secret name: Saved "gamma".\n')))
keygen_missing("rename", [b"-r"], b"gamma\n", pick(b"alpha"), True,
               lambda ctx, o: (E.exit_ok(ctx, o), E.stderr(ctx, o, b'New secret name: Renamed "alpha" to "gamma".\n')))
