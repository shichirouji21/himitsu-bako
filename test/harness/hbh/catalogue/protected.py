"""The protected identity of a macOS store: its states, the commands on it, its
backups and everything that can interrupt them. Run on the build with the
stand-in for the Secure Enclave (side "protected"): what these scenarios show
is the program around the Enclave, never that macOS asks its user."""

import fcntl
import os
import re
import signal
import subprocess
import termios
import threading

from . import scenario
from ..core import Call
from ..runner import Step
from .. import core, fixtures, procs, snapshot
from .. import expect as E

SIDE = ("protected",)
PASS = b"correct horse"
RECORD = rb"store/secrets/secret\.[A-Za-z0-9]{8}\.age"
WARN_NEW = (b"This creates the identity of a new store, the key to all its secrets.\n"
            b"From then on only this Mac can open it, and macOS asks for Touch ID or your password each time.\n"
            b"If this Mac is lost, erased or repaired and there is no backup of the identity, all secrets are lost.\n")
WARN_MIGRATE = (b"This protects the identity of the store, the key to all its secrets, and removes the unprotected file with its comments.\n"
                b"From then on only this Mac can open it, and macOS asks for Touch ID or your password each time.\n"
                b"If other machines use the same store directory, they can no longer open it.\n"
                b"If this Mac is lost, erased or repaired and there is no backup of the identity, all secrets are lost.\n")
ASK = b"Type backup to make one now, or skip to go on without one: "
ASK_FILE = b"New file for the backup: "
NOTICE = (b"age asks for a passphrase twice, and a third time to check the backup. Without the passphrase nobody can open the backup: "
          b"keep it in a safe place. If you leave it empty, age makes one and shows it here once.\n")
SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)


def plain(ctx):
    return E.goq(ctx.root.pb("store", "identity.txt"))


def enclave(ctx):
    return E.goq(ctx.root.pb("store", "identity.enclave"))


def backup_path(ctx):
    return ctx.root.pb("home", "backup.age")


def checked(ctx, path=None):
    return b"The backup " + E.goq(path or backup_path(ctx)) + b" was checked and opens to this identity, with its passphrase only. It does not hold the secrets themselves.\n"


def created(ctx):
    return b"Created the protected identity " + enclave(ctx) + b".\n"


def moved(ctx):
    return (b"The identity is now protected, in " + enclave(ctx) + b"; " + plain(ctx)
            + b" was removed. Older copies of that file, in backups or snapshots, still hold the key.\n")


TWO = lambda ctx: (b"the store has two identities, " + plain(ctx) + b" and " + enclave(ctx)  # noqa: E731
                   + b"; himitsu-bako --migrate finishes an unfinished migration, or says how the two differ")
ASIDE = b". If you have a backup: move that file aside (do not delete it) and run himitsu-bako --restore FILE"
NOT_OPENED = b"the identity was not opened: "

# ---------------------------------------------------------------- building blocks


def control(ctx, answers=(), stops=(), **files):
    """A new control directory of the stand-in, and the variable that names it."""
    n = len(ctx.notes.setdefault("control", []))
    d = ctx.path("sub", "enclave-%d" % n)
    os.mkdir(d)
    for name, text in [("answers", "".join(a + "\n" for a in answers))] + [("stop-" + s, "") for s in stops] \
            + [(k.replace("_", "-"), v) for k, v in files.items()]:
        with open(os.path.join(d, name), "w") as f:
            f.write(text)
    ctx.notes["control"].append(d)
    return d


def call(ctx, argv, answers=(), stops=(), files=None, **kw):
    d = control(ctx, answers, stops, **(files or {}))
    return Call(argv, env=dict({"HB_SUBSTITUTE": d}, **kw.pop("env", {})), deadline=kw.pop("deadline", 60), **kw)


def log(ctx, n=0):
    try:
        with open(os.path.join(ctx.notes["control"][n], "log"), encoding="utf-8") as f:
            return [line.rstrip("\n").split(" ", 2)[1:] for line in f]
    except FileNotFoundError:
        return []


def questions(ctx, expected, n=0):
    got = sum(1 for e in log(ctx, n) if e[0] == "unseal")
    if got != expected:
        ctx.fail("call %d: macOS would have asked %d times, expected %d" % (n, got, expected))


def at(ctx, what, n=0):
    return Step("until", lambda pid: os.path.exists(os.path.join(ctx.notes["control"][n], "at-" + what)), timeout=20)


def go(ctx, what, n=0):
    return Step("call", lambda: open(os.path.join(ctx.notes["control"][n], "go-" + what), "w").close())


def typed(text):
    return Step("send_tty", text + b"\n")


def choose(*answers):
    """At the backup question: the answer and, for a backup, the file."""
    steps = [Step("wait_stderr", re.escape(ASK) + b"$", timeout=20), typed(answers[0])]
    if len(answers) > 1:
        steps += [Step("wait_stderr", re.escape(ASK_FILE) + b"$"), typed(answers[1])]
    return steps


ENTER, CONFIRM, AGAIN = rb"Enter passphrase", rb"(?s)Enter passphrase.*Confirm passphrase", rb"(?s)Confirm passphrase.*Enter passphrase"


def prompt(which, text):
    return [Step("wait_tty", which, timeout=20), Step("echo_off"), typed(text)]


def passphrases(first=PASS, second=PASS, third=PASS):
    return prompt(ENTER, first) + prompt(CONFIRM, second) + prompt(AGAIN, third)


def name_prompt(name=b"fresh"):
    return [Step("wait_stderr", rb"Secret name: $", timeout=20), typed(name)]


def protected_store(ctx, line=None, machine=b"here", names=(b"alpha", b"bravo"), ident=None):
    ident = ident or ctx.ident
    ctx.make_store(None)
    for i, n in enumerate(names):
        ctx.secret(n, ctx.value(n), "Fixt%04d" % (i + 1), ident=ident)
    ctx.write(ctx.path("store", "identity.enclave"), fixtures.seal_stand_in(line or ident.key_line, machine))


def both(ctx, other=False):
    """An unfinished migration, or another identity beside a protected one."""
    protected_store(ctx)
    ctx.write(ctx.path("store", "identity.txt"), (ctx.other_ident if other else ctx.ident).file_bytes)


def read(ctx, *parts):
    try:
        with open(ctx.path(*parts), "rb") as f:
            return f.read()
    except FileNotFoundError:
        return None


def sealed_is(ctx, line, where=("store", "identity.enclave")):
    """The protected file is there, complete, private, and holds this key."""
    got = read(ctx, *where)
    if got is None or fixtures.unseal_stand_in(got) != line:
        ctx.fail("identity.enclave is %s" % ("missing" if got is None else "not the expected key"))
    elif os.stat(ctx.path(*where)).st_mode & 0o7777 != 0o600:
        ctx.fail("identity.enclave has the mode %o" % (os.stat(ctx.path(*where)).st_mode & 0o7777))


def new_key(ctx):
    """The key of a store that the program made, as the harness opens it."""
    got = read(ctx, "store", "identity.enclave")
    key = fixtures.unseal_stand_in(got) if got else None
    if key is None or not re.fullmatch(rb"AGE-SECRET-KEY-1[0-9A-Z]{58}", key):
        ctx.fail("the new store has no complete protected identity")
        return None
    return key


def backup_opens(ctx, line, path=None, passphrase=PASS):
    """The pinned age alone, in an environment of its own, opens the file to the key."""
    path = os.fsdecode(path or backup_path(ctx))
    status, content = fixtures.open_passphrase_file(ctx.tools, path, passphrase)
    if (status, content) != (0, line + b"\n"):
        ctx.fail("the backup does not open to the identity with age alone (status %d, %d bytes)" % (status, len(content)))
    if os.stat(path).st_mode & 0o7777 != 0o600:
        ctx.fail("the backup has the mode %o" % (os.stat(path).st_mode & 0o7777))


def grab(ctx):
    """The bytes of every file now, for a search when the key is known."""
    return Step("call", lambda: ctx.notes.setdefault("grabs", []).append(dict(snapshot.regular_files(ctx.root.b, set()))))


def nowhere(ctx, key, allowed=()):
    """The key was in no file at the moments grabbed, but where it is allowed."""
    for i, files in enumerate(ctx.notes.get("grabs", [])):
        for path, data in files.items():
            if key in data and path[len(ctx.root.b) + 1:] not in allowed:
                ctx.fail("at moment %d the key was in %r" % (i, path))


def no_backup(ctx):
    if os.path.lexists(backup_path(ctx)):
        ctx.fail("a backup file is left")


def same_store(ctx, o, n=0):
    E.unchanged(ctx, o, call=n)


def sc(name, **kw):
    scenario("pi-" + name, sides=SIDE, **kw)


# ---------------------------------------------------------------- a new store


def provisioned(ctx, obs, backup):
    o = obs[0]
    E.exit_ok(ctx, o)
    E.stderr(ctx, o, WARN_NEW + ASK + (ASK_FILE + NOTICE if backup else b"") + created(ctx) + (checked(ctx) if backup else b"")
             + b"Secret name: Saved \"fresh\".\n")
    E.tree_changes(ctx, o, added=[rb"store", rb"store/secrets", rb"store/identity\.enclave", rb"store/recipient\.txt", RECORD]
                   + ([rb"home/backup\.age"] if backup else []))
    questions(ctx, 1)
    key = new_key(ctx)
    if key:
        E.records(ctx, o, {b"fresh": ctx.canary})
        nowhere(ctx, key)
        r = fixtures._age(ctx.tools, "age-keygen", [b"-y"], key + b"\n").stdout.strip()
        if read(ctx, "store", "recipient.txt") != r + b"\n":
            ctx.fail("recipient.txt is not the new identity's recipient")
        if backup:
            backup_opens(ctx, key)


STOPS = ("seal-1", "unseal-1", "flush-1", "flush-2")

sc("new-store-without-a-backup", setup=lambda ctx: ctx.clipboard(ctx.canary),
   calls=lambda ctx: [call(ctx, [b"-s"], stops=STOPS, tty=True, steps=choose(b"skip")
                           + [s for w in STOPS for s in (at(ctx, w), grab(ctx), go(ctx, w))] + name_prompt())],
   expect=lambda ctx, obs: provisioned(ctx, obs, False))

sc("new-store-with-a-backup", setup=lambda ctx: ctx.clipboard(ctx.canary),
   calls=lambda ctx: [call(ctx, [b"-s"], stops=("unseal-1", "flush-3"), tty=True, steps=choose(b"backup", backup_path(ctx))
                           + [at(ctx, "unseal-1"), grab(ctx), go(ctx, "unseal-1")] + passphrases()
                           + [at(ctx, "flush-3"), grab(ctx), go(ctx, "flush-3")] + name_prompt())],
   expect=lambda ctx, obs: provisioned(ctx, obs, True))


def then_use_expect(ctx, obs):
    for i, o in enumerate(obs):
        E.exit_ok(ctx, o, call=i)
        questions(ctx, 1, n=i)
    E.stderr(ctx, obs[1], b"Secret name: Saved \"second\".\n", call=1)
    E.tree_changes(ctx, obs[1], added=[RECORD], call=1)
    E.stderr(ctx, obs[2], b"", call=2)
    E.clipboard(ctx, obs[2], ctx.canary, call=2)
    E.stderr(ctx, obs[3], b"New secret name: Renamed \"fresh\" to \"third\".\n", call=3)
    E.stderr(ctx, obs[4], b"Deleted \"second\".\n", call=4)
    E.records(ctx, obs[4], {b"third": ctx.canary}, call=4)
    for o in obs[1:]:
        if b"store/identity.txt" in o["tree"]:
            ctx.fail("an identity.txt appeared")


# Every later command asks once, over any number of records, and a save takes its name from a pipe as before.
sc("new-store-then-every-command", setup=lambda ctx: ctx.clipboard(ctx.canary),
   calls=lambda ctx: [call(ctx, [b"-s"], tty=True, steps=choose(b"skip") + name_prompt()),
                      call(ctx, [b"-s"], stdin=b"second\n"),
                      call(ctx, [b"--timeout=0", b"fresh"]),
                      call(ctx, [b"-r"], stdin=b"third\n", tools={"fzf": {"default": {"do": "select_index", "index": 0}}}),
                      call(ctx, [b"-d"], tools={"fzf": {"default": {"do": "select_index", "index": 0}}})],
   expect=then_use_expect)


# ---------------------------------------------------------------- the question before a backup

NO_TERMINAL = E.err(E.NEEDS_TERMINAL)
NOT_ANSWERED = E.err(b"neither \"backup\" nor \"skip\" was answered. No identity was created or changed")


def nothing_made(text):
    def expect(ctx, obs):
        o = obs[0]
        E.exit_fail(ctx, o)
        E.stderr(ctx, o, text(ctx) if callable(text) else text)
        if [e for e in log(ctx) if e]:
            ctx.fail("the Enclave was used: %r" % log(ctx))
        if [c for c in o["children"]]:
            ctx.fail("a tool ran: %r" % [c["tool"] for c in o["children"]])
        for name in (b"store/identity.enclave", b"home/backup.age"):
            if name in o["diff"]["added"]:
                ctx.fail("%r was made" % name)
        if b"store/identity.txt" in o["diff"]["added"] + o["diff"]["removed"] + o["diff"]["changed"]:
            ctx.fail("identity.txt changed")
    return expect


# A pipe never answers, whatever it holds: the exact word, or the name that a script wrote for an older version.
for label, data in (("the-exact-answer", b"skip\nfresh\n"), ("a-name", b"fresh\n"), ("nothing", b"")):
    for where, kw in (("", {}), ("-with-a-terminal", {"ctty": True})):
        for what, argv, setup in (("new", b"-s", lambda ctx: ctx.clipboard(ctx.canary)), ("migrate", b"--migrate", lambda ctx: ctx.standard_store())):
            sc("%s-pipe-holds-%s%s" % (what, label, where), setup=setup, expect=nothing_made(NO_TERMINAL),
               calls=lambda ctx, argv=argv, data=data, kw=kw: [call(ctx, [argv], stdin=data, **kw)])
for label, text in (("a-name", b"fresh"), ("empty", b""), ("a-longer-word", b"skipping"), ("another-case", b"Skip"), ("both", b"backup skip")):
    for what, argv, warn, setup in (("new", b"-s", WARN_NEW, lambda ctx: ctx.clipboard(ctx.canary)),
                                    ("migrate", b"--migrate", WARN_MIGRATE, lambda ctx: ctx.standard_store())):
        sc("%s-answer-%s" % (what, label), setup=setup, expect=nothing_made(warn + ASK + NOT_ANSWERED),
           calls=lambda ctx, argv=argv, text=text: [call(ctx, [argv], tty=True, steps=choose(text))])
sc("new-answer-end-of-input", setup=lambda ctx: ctx.clipboard(ctx.canary), expect=nothing_made(WARN_NEW + ASK + NOT_ANSWERED),
   calls=lambda ctx: [call(ctx, [b"-s"], tty=True, steps=[Step("wait_stderr", re.escape(ASK) + b"$"), Step("send_tty", b"\x04")])])


def bad_place(label, place, text):
    """A place where no backup can go is refused before the question of macOS."""
    for what, setup, argv, before in (("migrate", lambda ctx: ctx.standard_store(), None, WARN_MIGRATE + ASK + ASK_FILE),
                                      ("backup", protected_store, b"--backup", b"")):
        def prepared(ctx, setup=setup):
            setup(ctx)
            ctx.notes["place"] = place(ctx)

        def calls(ctx, argv=argv):
            if argv:
                return [call(ctx, [argv, ctx.notes["place"]], tty=True)]
            return [call(ctx, [b"--migrate"], tty=True, steps=choose(b"backup", ctx.notes["place"]))]

        def expect(ctx, obs, before=before):
            nothing_made(before + E.err(text(ctx, ctx.notes["place"])))(ctx, obs)
            same_store(ctx, obs[0])
        sc("%s-place-%s" % (what, label), setup=prepared, calls=calls, expect=expect)


def existing(ctx):
    ctx.write(os.fsdecode(backup_path(ctx)), b"precious")
    return backup_path(ctx)


def dangling(ctx):
    os.symlink(ctx.path("home", "nowhere"), backup_path(ctx))
    return backup_path(ctx)


def alias(ctx, *parts):
    os.symlink(ctx.path(*parts), ctx.path("home", "alias"))
    return ctx.root.pb("home", "alias", "copy.age")


EXISTS = lambda ctx, p: E.goq(p) + b" exists already; a backup never replaces a file"  # noqa: E731
IN_STORE = lambda ctx, p: E.goq(p) + b" lies in the store; a backup belongs on another disk or machine"  # noqa: E731
bad_place("existing", existing, EXISTS)
bad_place("existing-dangling-link", dangling, EXISTS)
bad_place("in-the-store", lambda ctx: ctx.root.pb("store", "copy.age"), IN_STORE)
bad_place("in-secrets", lambda ctx: ctx.root.pb("store", "secrets", "copy.age"), IN_STORE)
bad_place("store-by-alias", lambda ctx: alias(ctx, "store"), IN_STORE)
bad_place("secrets-by-alias", lambda ctx: alias(ctx, "store", "secrets"), IN_STORE)
bad_place("store-by-dots", lambda ctx: ctx.root.pb("home") + b"/../store/./copy.age", IN_STORE)
bad_place("no-directory", lambda ctx: ctx.root.pb("home", "none", "copy.age"),
          lambda ctx, p: b"the backup cannot be written there: open " + os.path.dirname(p) + b"/: no such file or directory")
bad_place("tilde", lambda ctx: b"~/copy.age",
          lambda ctx, p: b"the name \"~/copy.age\" begins with ~, which is not replaced by the home directory here; write the whole path, or ./~ for a file of that name")
bad_place("empty", lambda ctx: b"", lambda ctx, p: b"the backup needs a file name")


# ---------------------------------------------------------------- an identity that does not open

def quoted(text):
    return lambda ctx: text


OPENING = {
    "cancel": quoted(NOT_OPENED + b"the request was cancelled"),
    "silent": quoted(NOT_OPENED + b"macOS cannot ask for Touch ID or the password in this session"),
    "denied": quoted(NOT_OPENED + b"macOS did not authorize it (com.apple.LocalAuthentication -1)"),
    "busy": quoted(NOT_OPENED + b"UnsealLine, CryptoTokenKit -2"),
    "other": quoted(NOT_OPENED + b"UnsealLine, com.example.unknown 77"),
    "content": lambda ctx: b"the content of " + enclave(ctx) + b" could not be decrypted" + ASIDE,
}
# An error that explains nothing leads to no advice to move a file.
NO_ADVICE = ("cancel", "silent", "denied", "busy", "other")
COMMANDS = {
    "reveal": ([b"--timeout=0", b"alpha"], b""),
    "fzf": ([b"--timeout=0"], b""),
    "delete": ([b"-d"], b""),
    "rename": ([b"-r"], b"x\n"),
    "save": ([b"-s"], b"x\n"),
    "backup": None,
}


def each_command(ctx, name, **kw):
    if name == "backup":
        return call(ctx, [b"--backup", backup_path(ctx)], tty=True, **kw)
    argv, stdin = COMMANDS[name]
    return call(ctx, argv, stdin=stdin, tools={"fzf": {"default": {"do": "select_index", "index": 0}}}, **kw)


def refused(text, asked):
    def expect(ctx, obs):
        o = obs[0]
        E.exit_fail(ctx, o)
        E.stderr(ctx, o, E.err(text(ctx)))
        same_store(ctx, o)
        questions(ctx, asked)
        if o["children"]:
            ctx.fail("a tool ran: %r" % [c["tool"] for c in o["children"]])
    return expect


for cmd in COMMANDS:
    for word, text in OPENING.items():
        sc("not-opened-%s-%s" % (word, cmd), setup=lambda ctx: (protected_store(ctx), ctx.clipboard(ctx.canary)),
           calls=lambda ctx, cmd=cmd, word=word: [each_command(ctx, cmd, answers=[word])], expect=refused(text, 1))


def planted(expect, where):
    """The fixture itself puts the key into this file: that hit and no other."""
    def both_checks(ctx, obs):
        expect(ctx, obs)
        if obs[0]["secret_hits"] != ["key in /" + where]:
            ctx.fail("secret material found: %r" % obs[0]["secret_hits"])
    return both_checks


def damaged(label, change, text, hit=None):
    def setup(ctx):
        protected_store(ctx)
        change(ctx, ctx.path("store", "identity.enclave"))
        ctx.clipboard(ctx.canary)
    for cmd in ("reveal", "save", "backup"):
        expect = refused(text, 0)
        sc("file-%s-%s" % (label, cmd), setup=setup, calls=lambda ctx, cmd=cmd: [each_command(ctx, cmd)],
           expect=planted(expect, hit) if hit else expect, tags=("allow_secret_hits",) if hit else ())


DAMAGED = lambda ctx: enclave(ctx) + b" is damaged, or is no file of himitsu-bako" + ASIDE  # noqa: E731
FOREIGN = lambda ctx: (b"this Mac cannot open " + enclave(ctx) + b": the file is from another Mac, or this Mac was erased or repaired since, or the file is damaged" + ASIDE)  # noqa: E731
damaged("of-another-mac", lambda ctx, p: ctx.write(p, fixtures.seal_stand_in(ctx.ident.key_line, b"elsewhere")), FOREIGN)
damaged("empty", lambda ctx, p: ctx.write(p, b""), DAMAGED)
damaged("cut", lambda ctx, p: ctx.write(p, fixtures.seal_stand_in(ctx.ident.key_line)[:-1]), DAMAGED)
damaged("longer", lambda ctx, p: ctx.write(p, fixtures.seal_stand_in(ctx.ident.key_line) + b"x"), DAMAGED)
damaged("endless", lambda ctx, p: (os.remove(p), os.symlink("/dev/zero", p)), lambda ctx: b"open " + ctx.root.pb("store", "identity.enclave") + b": not a regular file")
damaged("huge", lambda ctx, p: ctx.write(p, fixtures.seal_stand_in(ctx.ident.key_line) + b"\0" * 40000), DAMAGED)
damaged("a-plain-key", lambda ctx, p: ctx.write(p, ctx.ident.file_bytes), DAMAGED, hit="store/identity.enclave")
damaged("newer", lambda ctx, p: ctx.write(p, b"himitsu-bako protected identity 2\nwhatever"),
        lambda ctx: enclave(ctx) + b" was written by another version of himitsu-bako")
damaged("unreadable", lambda ctx, p: os.chmod(p, 0), lambda ctx: b"open " + ctx.root.pb("store", "identity.enclave") + b": permission denied")
damaged("a-directory", lambda ctx, p: (os.remove(p), os.mkdir(p)), lambda ctx: b"open " + ctx.root.pb("store", "identity.enclave") + b": not a regular file")
damaged("a-pipe", lambda ctx, p: (os.remove(p), os.mkfifo(p)), lambda ctx: b"open " + ctx.root.pb("store", "identity.enclave") + b": not a regular file")
damaged("a-dangling-link", lambda ctx, p: (os.remove(p), os.symlink("nowhere", p)),
        lambda ctx: b"open " + ctx.root.pb("store", "identity.enclave") + b": no such file or directory")
for cmd in ("reveal", "save"):
    sc("content-is-no-key-%s" % cmd, setup=lambda ctx: (protected_store(ctx, line=b"not a key"), ctx.clipboard(ctx.canary)),
       calls=lambda ctx, cmd=cmd: [each_command(ctx, cmd)],
       expect=refused(lambda ctx: b"the content of " + enclave(ctx) + b" is not an age identity" + ASIDE, 1))


# ---------------------------------------------------------------- the states

def lost(ctx):
    ctx.standard_store()
    os.remove(ctx.path("store", "identity.txt"))


LOST = lambda ctx: E.no_identity(ctx.root.pb("store"))[len(b"Error: "):-1]  # noqa: E731
NOTHING = lambda ctx: b"the store " + E.goq(ctx.root.pb("store")) + b" has no identity yet; the first save creates one"  # noqa: E731
UNCLEAR = lambda ctx: b"could not tell whether the store has an identity: open " + ctx.root.pb("store", "secrets") + b": permission denied"  # noqa: E731


def has(name):
    return lambda ctx: (b"the store already has the identity " + E.goq(ctx.root.pb("store", name))
                        + b", and an identity is never replaced; to use another one, move that file aside first (do not delete it)")


for cmd in COMMANDS:
    sc("both-%s" % cmd, setup=lambda ctx: (both(ctx), ctx.clipboard(ctx.canary)), calls=lambda ctx, cmd=cmd: [each_command(ctx, cmd)], expect=refused(TWO, 0))
    sc("lost-%s" % cmd, setup=lambda ctx: (lost(ctx), ctx.clipboard(ctx.canary)), calls=lambda ctx, cmd=cmd: [each_command(ctx, cmd)], expect=refused(LOST, 0))
for cmd in ("reveal", "backup"):
    sc("unlistable-%s" % cmd, setup=lambda ctx: (lost(ctx), os.chmod(ctx.path("store", "secrets"), 0)),
       calls=lambda ctx, cmd=cmd: [each_command(ctx, cmd)], expect=refused(UNCLEAR, 0))
sc("both-without-records-reveal", setup=lambda ctx: (ctx.make_store(ctx.ident.file_bytes), ctx.write(ctx.path("store", "identity.enclave"), b"x")),
   calls=lambda ctx: [each_command(ctx, "reveal")], expect=refused(TWO, 0))
sc("protected-without-records-reveal", setup=lambda ctx: protected_store(ctx, names=()), calls=lambda ctx: [each_command(ctx, "reveal")],
   expect=refused(quoted(b"no secrets saved yet"), 0))
for label, setup, text in (("empty", lambda ctx: None, NOTHING), ("lost", lost, LOST),
                           ("unlistable", lambda ctx: (lost(ctx), os.chmod(ctx.path("store", "secrets"), 0)), UNCLEAR)):
    sc("migrate-%s" % label, setup=setup, calls=lambda ctx: [call(ctx, [b"--migrate"], tty=True)], expect=refused(text, 0))
sc("backup-empty", setup=lambda ctx: None, calls=lambda ctx: [each_command(ctx, "backup")], expect=refused(NOTHING, 0))
for label, setup, text in (("legacy", lambda ctx: ctx.standard_store(), has("identity.txt")), ("protected", protected_store, has("identity.enclave")), ("both", both, TWO),
                           ("unlistable", lambda ctx: (lost(ctx), os.chmod(ctx.path("store", "secrets"), 0)), UNCLEAR)):
    sc("restore-%s" % label, setup=setup, calls=lambda ctx: [call(ctx, [b"--restore", b"any"], tty=True)], expect=refused(text, 0))


def said(ctx, obs, n=0):
    E.exit_ok(ctx, obs[n], call=n)
    E.stderr(ctx, obs[n], b"The identity is protected already, in " + enclave(ctx) + b".\n", call=n)
    same_store(ctx, obs[n], n)
    questions(ctx, 0, n=n)


sc("migrate-protected", setup=protected_store, calls=lambda ctx: [call(ctx, [b"--migrate"], stdin=b"")], expect=said)


# ---------------------------------------------------------------- migration

def migrated(backup, extra=b"", asked=1, key=lambda ctx: ctx.ident.key_line, warn=True):
    def expect(ctx, obs):
        o = obs[0]
        E.exit_ok(ctx, o)
        E.stderr(ctx, o, (WARN_MIGRATE + ASK if warn else b"") + (ASK_FILE + NOTICE if backup else b"") + moved(ctx)
                 + (checked(ctx) if backup else b"") + extra)
        d = o["diff"]
        added = [x for x in d["added"] if x not in (b"store/identity.enclave", b"home/backup.age")]
        if d["removed"] != [b"store/identity.txt"] or d["changed"] or added:
            ctx.fail("the tree changed otherwise: %r" % {k: v for k, v in d.items() if v})
        sealed_is(ctx, key(ctx))
        questions(ctx, asked)
        if backup:
            backup_opens(ctx, key(ctx))
        else:
            no_backup(ctx)
        nowhere(ctx, key(ctx), allowed=(b"store/identity.txt",))
        for i, o in enumerate(obs[1:], 1):
            E.exit_ok(ctx, o, call=i)
            E.clipboard(ctx, o, ctx.value(b"alpha"), call=i)
            questions(ctx, 1, n=i)
    return expect


ALPHA = [b"--timeout=0", b"alpha"]
sc("migrate-without-a-backup", setup=lambda ctx: ctx.standard_store(), tags=("identity_changes",),
   calls=lambda ctx: [call(ctx, [b"--migrate"], stops=STOPS + ("flush-3",), tty=True, steps=choose(b"skip")
                           + [s for w in STOPS + ("flush-3",) for s in (at(ctx, w), grab(ctx), go(ctx, w))]), call(ctx, ALPHA)], expect=migrated(False))
sc("migrate-with-a-backup", setup=lambda ctx: ctx.standard_store(), tags=("identity_changes",),
   calls=lambda ctx: [call(ctx, [b"--migrate"], stops=("flush-3", "flush-4"), tty=True, steps=choose(b"backup", backup_path(ctx)) + passphrases()
                           + [s for w in ("flush-3", "flush-4") for s in (at(ctx, w), grab(ctx), go(ctx, w))]), call(ctx, ALPHA)], expect=migrated(True))
sc("migrate-a-file-with-a-remark-on-keys", tags=("identity_changes",),
   setup=lambda ctx: (ctx.standard_store(), ctx.write(ctx.path("store", "identity.txt"), b"# a line AGE-SECRET-KEY-... is secret\n" + ctx.ident.file_bytes)),
   calls=lambda ctx: [call(ctx, [b"--migrate"], tty=True, steps=choose(b"skip")), call(ctx, ALPHA)], expect=migrated(False))
sc("migrate-a-file-with-comments", tags=("identity_changes",),
   setup=lambda ctx: (ctx.standard_store(), ctx.write(ctx.path("store", "identity.txt"), b"# created: today\n\n" + ctx.ident.key_line + b"\n  \n# end\n")),
   calls=lambda ctx: [call(ctx, [b"--migrate"], tty=True, steps=choose(b"skip")), call(ctx, ALPHA)], expect=migrated(False))
FINISHED = b"This command did not check a backup; himitsu-bako --backup FILE makes one.\n"
# Nobody has to answer on a terminal to finish: the question was answered by the command that began.
sc("migrate-finishes", setup=both, calls=lambda ctx: [call(ctx, [b"--migrate"], stdin=b""), call(ctx, ALPHA)], tags=("identity_changes",),
   expect=lambda ctx, obs: finishes(ctx, obs))


def finishes(ctx, obs):
    o = obs[0]
    E.exit_ok(ctx, o)
    E.stderr(ctx, o, moved(ctx) + FINISHED)
    E.tree_changes(ctx, o, removed=[rb"store/identity\.txt"])
    questions(ctx, 1)
    E.clipboard(ctx, obs[1], ctx.value(b"alpha"), call=1)


def beside(text):
    """The protected file is no use here: nothing changes, and identity.txt is said to be untouched."""
    return lambda ctx: text(ctx) + b"; " + plain(ctx) + b" is untouched, and moving the other file aside (do not delete it) returns the store to it"


def both_with(content):
    return lambda ctx: (both(ctx), ctx.write(ctx.path("store", "identity.enclave"), content(ctx)))


bare = lambda text: lambda ctx: text(ctx)[:-len(ASIDE)]  # noqa: E731
for label, setup, answers, text, asked in (
        ("cancel", both, ["cancel"], OPENING["cancel"], 1), ("silent", both, ["silent"], OPENING["silent"], 1),
        ("denied", both, ["denied"], OPENING["denied"], 1), ("other", both, ["other"], OPENING["other"], 1),
        ("busy", both, ["busy"], OPENING["busy"], 1),
        ("content", both, ["content"], beside(bare(OPENING["content"])), 1),
        ("foreign", both_with(lambda ctx: fixtures.seal_stand_in(ctx.ident.key_line, b"elsewhere")), [], beside(bare(FOREIGN)), 0),
        ("damaged", both_with(lambda ctx: b"x"), [], beside(bare(DAMAGED)), 0)):
    sc("migrate-finish-not-opened-%s" % label, setup=setup, calls=lambda ctx, answers=answers: [call(ctx, [b"--migrate"], answers=answers)],
       expect=refused(text, asked))


def differ(ctx, obs):
    o = obs[0]
    E.exit_fail(ctx, o)
    E.stderr(ctx, o, E.err(plain(ctx) + b" and " + enclave(ctx) + b" hold different identities. Of 3 records the first opens 1 and the second 2. Nothing was changed. "
                           b"Keep the one that opens your secrets and move the other file aside (do not delete it): what only identity.txt opens stays readable with age -d -i"))
    same_store(ctx, o)
    questions(ctx, 1)


sc("migrate-two-keys", setup=lambda ctx: (both(ctx, other=True), ctx.secret(b"theirs", b"v", "Theirs01", ident=ctx.other_ident)),
   calls=lambda ctx: [call(ctx, [b"--migrate"])], expect=differ)


def precondition(label, change, text, hit=None):
    for state, setup, kw in (("legacy", lambda ctx: ctx.standard_store(), {"tty": True}), ("finishing", both, {})):
        def prepared(ctx, setup=setup):
            setup(ctx)
            change(ctx, ctx.path("store", "identity.txt"))
        expect = refused(text, 0)
        sc("migrate-%s-%s" % (state, label), setup=prepared, calls=lambda ctx, kw=kw: [call(ctx, [b"--migrate"], **kw)],
           expect=planted(expect, hit) if hit else expect, tags=("allow_secret_hits",) if hit else ())


def linked_elsewhere(ctx, p):
    os.rename(p, ctx.path("home", "key.txt"))
    os.symlink(ctx.path("home", "key.txt"), p)


NAMES = lambda ctx: (plain(ctx) + b" has 2 names (hard links), and the others would keep the key unprotected; remove them first. "  # noqa: E731
                     b"If the store directory has a file .hb-identity-*, an interrupted save left it. Nothing was changed")
precondition("a-link", linked_elsewhere, lambda ctx: plain(ctx) + b" is not a regular file (a symbolic link, for example); nothing was changed")
precondition("a-second-name", lambda ctx, p: os.link(p, ctx.path("home", "key.txt")), NAMES, hit="home/key.txt")
precondition("a-leftover-of-a-killed-save", lambda ctx, p: os.link(p, ctx.path("store", ".hb-identity-abc")), NAMES, hit="store/.hb-identity-abc")
precondition("a-further-key", lambda ctx, p: ctx.write(p, ctx.ident.file_bytes + ctx.other_ident.file_bytes),
             lambda ctx: plain(ctx) + b" holds a further line besides the key, which would be lost; move it elsewhere first. Nothing was changed")
precondition("a-further-line-that-is-no-key", lambda ctx, p: ctx.write(p, ctx.ident.file_bytes + b"the one of the old laptop\n"),
             lambda ctx: plain(ctx) + b" holds a further line besides the key, which would be lost; move it elsewhere first. Nothing was changed")
precondition("another-key-in-a-comment", lambda ctx, p: ctx.write(p, b"# still needed elsewhere:\n# " + ctx.other_ident.key_line.lower() + b"\n" + ctx.ident.file_bytes),
             lambda ctx: plain(ctx) + b" holds another secret key in a comment, which would be lost; move it elsewhere first. Nothing was changed")
for label, line in (("a-post-quantum-key", b"# AGE-SECRET-KEY-PQ-1QQQ"), ("a-plugin-s-key", b"  # old: AGE-PLUGIN-YUBIKEY-1QQQ")):
    precondition("%s-in-a-comment" % label, lambda ctx, p, line=line: ctx.write(p, ctx.ident.file_bytes + line + b"\n"),
                 lambda ctx: plain(ctx) + b" holds another secret key in a comment, which would be lost; move it elsewhere first. Nothing was changed")
precondition("recipient-is-a-link-to-it", lambda ctx, p: (os.remove(ctx.path("store", "recipient.txt")), os.symlink("identity.txt", ctx.path("store", "recipient.txt"))),
             lambda ctx: plain(ctx) + b" and " + E.goq(ctx.root.pb("store", "recipient.txt")) + b" are the same file; nothing was changed")
precondition("empty", lambda ctx, p: ctx.write(p, b""), lambda ctx: b"identity file " + plain(ctx) + b" does not contain an age identity")
precondition("unreadable", lambda ctx, p: os.chmod(p, 0), lambda ctx: b"open " + ctx.root.pb("store", "identity.txt") + b": permission denied")
for word in NO_ADVICE:
    sc("migrate-not-opened-%s" % word, setup=lambda ctx: ctx.standard_store(),
       calls=lambda ctx, word=word: [call(ctx, [b"--migrate"], answers=[word], tty=True, steps=choose(b"backup", backup_path(ctx)))],
       expect=lambda ctx, obs, word=word: stays(ctx, obs, (b"this Mac's Secure Enclave did not protect the identity: " + OPENING[word](ctx)[len(NOT_OPENED):])
                                                if word in ("busy", "other") else OPENING[word](ctx)))


def stays(ctx, obs, text, before=None, n=0):
    o = obs[n]
    E.exit_fail(ctx, o, call=n)
    E.stderr(ctx, o, (WARN_MIGRATE + ASK + ASK_FILE if before is None else before) + E.err(text), call=n)
    same_store(ctx, o, n)


sc("migrate-no-enclave", setup=lambda ctx: ctx.standard_store(),
   calls=lambda ctx: [call(ctx, [b"--migrate"], files={"no-enclave": ""}, tty=True, steps=choose(b"backup", backup_path(ctx)))],
   expect=lambda ctx, obs: stays(ctx, obs, b"this Mac's Secure Enclave did not protect the identity: MakeKey, NSOSStatusErrorDomain -25293"))


# ---------------------------------------------------------------- a backup by itself

def backed_up(path=None, asked=1, before=b""):
    def expect(ctx, obs):
        o, file = obs[0], path(ctx) if path else backup_path(ctx)
        where = os.path.join(ctx.root.pb("cwd"), file)
        E.exit_ok(ctx, o)
        E.stderr(ctx, o, NOTICE + checked(ctx, file))
        E.tree_changes(ctx, o, added=[re.escape(os.path.relpath(where, ctx.root.b))])
        questions(ctx, asked)
        backup_opens(ctx, ctx.ident.key_line, where)
    return expect


sc("backup-protected", setup=protected_store, calls=lambda ctx: [each_command(ctx, "backup", steps=passphrases())], expect=backed_up())
sc("backup-legacy", setup=lambda ctx: ctx.standard_store(), calls=lambda ctx: [each_command(ctx, "backup", steps=passphrases())], expect=backed_up(asked=0))


def made_up(tty):
    """The passphrase that age made and showed, typed back at its question."""
    m = re.search(rb'(?s)autogenerated passphrase "([a-z-]+)".*Enter passphrase', tty)
    return m and m.group(1) + b"\n"


def with_made_up(ctx, obs):
    o = obs[0]
    E.exit_ok(ctx, o)
    E.stderr(ctx, o, NOTICE + checked(ctx))
    shown = re.search(rb'autogenerated passphrase "([a-z-]+)"', o["tty_tail"])
    if not shown:
        ctx.fail("no passphrase on the terminal: %r" % o["tty_tail"][-300:])
        return
    backup_opens(ctx, ctx.ident.key_line, passphrase=shown.group(1))
    if shown.group(1) in o["stderr"] + o["stdout"]:
        ctx.fail("the program repeats the passphrase")


sc("backup-empty-passphrase", setup=protected_store, expect=with_made_up,
   calls=lambda ctx: [each_command(ctx, "backup", steps=prompt(ENTER, b"") + [Step("answer_tty", made_up, timeout=20)])])
# age asks on the terminal itself: the command works with a pipe as standard input.
sc("backup-with-a-pipe-and-a-terminal", setup=protected_store, expect=backed_up(),
   calls=lambda ctx: [call(ctx, [b"--backup", backup_path(ctx)], stdin=b"wrong\nwrong\nwrong\n", ctty=True, steps=passphrases())])
for label, name in (("like-an-option", b"-o"), ("dash", b"-"), ("relative", b"copy of it.age"), ("explicit-tilde", b"./~copy"), ("any-bytes", b"c\xc3\xb6py \xe2\x82\xac")):
    sc("backup-name-%s" % label, setup=protected_store, expect=backed_up(lambda ctx, name=name: name),
       calls=lambda ctx, name=name: [call(ctx, [b"--backup=" + name], tty=True, steps=passphrases())])
for label, argv in (("backup", [b"--backup", b"copy.age"]), ("restore", [b"--restore", b"copy.age"])):
    for state, setup in (("protected", protected_store), ("empty", lambda ctx: None)):
        if (label == "backup") == (state == "protected"):
            sc("%s-without-a-terminal" % label, setup=setup, calls=lambda ctx, argv=argv: [call(ctx, argv)],
               expect=refused(quoted(b"this needs a terminal: age asks there for the passphrase of the backup"), 0))


def no_backup_made(text, before, asked=1):
    def expect(ctx, obs):
        E.exit_fail(ctx, obs[0])
        E.stderr(ctx, obs[0], before + E.err(text(ctx)))
        same_store(ctx, obs[0])
        no_backup(ctx)
        questions(ctx, asked)
        if not obs[0]["echo"]:
            ctx.fail("the terminal does not echo any more")
    return expect


GONE = lambda ctx: b"; the backup " + E.goq(backup_path(ctx)) + b" was removed"  # noqa: E731
FROM_AGE = {
    "unconfirmed": (passphrases(PASS, b"another")[:-3], lambda ctx: b"no backup was made at " + E.goq(backup_path(ctx)) + b": passphrases didn't match"),
    "checked-with-another": (passphrases(PASS, PASS, b"another"), lambda ctx: b"could not open the backup " + E.goq(backup_path(ctx)) + b": incorrect passphrase" + GONE(ctx)),
}
for label, (steps, text) in FROM_AGE.items():
    sc("backup-passphrase-%s" % label, setup=protected_store, calls=lambda ctx, steps=steps: [each_command(ctx, "backup", steps=steps)],
       expect=no_backup_made(text, NOTICE))
    sc("migrate-passphrase-%s" % label, setup=lambda ctx: ctx.standard_store(),
       calls=lambda ctx, steps=steps: [call(ctx, [b"--migrate"], tty=True, steps=choose(b"backup", backup_path(ctx)) + steps)],
       expect=no_backup_made(text, WARN_MIGRATE + ASK + ASK_FILE + NOTICE))
# An age whose encryption opens to something else: the file is checked, not the intention.
sc("backup-of-another-key", setup=protected_store,
   calls=lambda ctx: [each_command(ctx, "backup", steps=passphrases(), tools={"age": {"steps": {"lock": {"default": {"real": ctx.script(
       "other-age", "import os, sys\nr, w = os.pipe()\nos.write(w, %r)\nos.close(w)\nos.dup2(r, 0)\nos.execv(%r, [%r] + sys.argv[1:])\n"
       % (ctx.other_ident.file_bytes, ctx.tools.real_age(), ctx.tools.real_age()))}}}}})],
   expect=no_backup_made(lambda ctx: b"the backup " + E.goq(backup_path(ctx)) + b" did not open to the same identity" + GONE(ctx), NOTICE))
# The name is free when it is looked at, and taken when the file is made: what came there stays.
sc("backup-name-taken-meanwhile", setup=protected_store,
   calls=lambda ctx: [each_command(ctx, "backup", stops=("unseal-1",), steps=[at(ctx, "unseal-1"), Step("call", lambda: existing(ctx)), go(ctx, "unseal-1")] + passphrases()[:6])],
   expect=lambda ctx, obs: (stays_taken(ctx, obs)))


def stays_taken(ctx, obs):
    E.exit_fail(ctx, obs[0])
    E.stderr(ctx, obs[0], NOTICE + E.err(b"no backup was made at " + E.goq(backup_path(ctx)) + b": open " + backup_path(ctx) + b": file exists"))
    if read(ctx, "home", "backup.age") != b"precious":
        ctx.fail("the file that came to the backup's name was changed")


# ---------------------------------------------------------------- restore

def with_backup(setup, line=lambda ctx: ctx.ident.key_line + b"\n", change=lambda b: b):
    def prepared(ctx):
        setup(ctx)
        ctx.write(os.fsdecode(backup_path(ctx)), change(fixtures.passphrase_file(ctx.tools, line(ctx), PASS)))
    return prepared


def restoring(ctx, passphrase=PASS, **kw):
    return call(ctx, [b"--restore", backup_path(ctx)], tty=True, steps=prompt(ENTER, passphrase) + kw.pop("steps", []), **kw)


def restored(extra=b"", added=(rb"store/identity\.enclave",)):
    def expect(ctx, obs):
        o = obs[0]
        E.exit_ok(ctx, o)
        E.stderr(ctx, o, b"Restored the identity as " + enclave(ctx) + b", protected by this Mac.\n" + extra)
        E.tree_changes(ctx, o, added=added)
        sealed_is(ctx, ctx.ident.key_line)
        questions(ctx, 1)
        nowhere(ctx, ctx.ident.key_line)
        for i, later in enumerate(obs[1:], 1):
            E.exit_ok(ctx, later, call=i)
            E.clipboard(ctx, later, ctx.value(b"alpha"), call=i)
    return expect


def copied_records(ctx):
    """A new machine: the records were copied, and nothing else."""
    ctx.standard_store()
    os.remove(ctx.path("store", "identity.txt"))
    os.remove(ctx.path("store", "recipient.txt"))


sc("restore-into-nothing", setup=with_backup(lambda ctx: None), calls=lambda ctx: [restoring(ctx, stops=STOPS, steps=[s for w in STOPS for s in (at(ctx, w), grab(ctx), go(ctx, w))])],
   expect=restored(added=(rb"store", rb"store/secrets", rb"store/identity\.enclave")))
sc("restore-with-copied-records", setup=with_backup(copied_records), calls=lambda ctx: [restoring(ctx), call(ctx, ALPHA)], expect=restored())
sc("restore-some-records-stay-closed", setup=with_backup(lambda ctx: (copied_records(ctx), ctx.secret(b"theirs", b"v", "Theirs01", ident=ctx.other_ident))),
   calls=lambda ctx: [restoring(ctx), call(ctx, ALPHA)], expect=restored(b"It does not open 1 of the 3 records.\n"))
# After a move to a new Mac the old protected file is set aside, as the message says, and the backup opens the store.
sc("restore-after-setting-aside", setup=with_backup(lambda ctx: (protected_store(ctx, machine=b"elsewhere"),
                                                                 os.rename(ctx.path("store", "identity.enclave"), ctx.path("store", "old.enclave")))),
   calls=lambda ctx: [restoring(ctx), call(ctx, ALPHA)], expect=restored())
B = lambda ctx: E.goq(backup_path(ctx))  # noqa: E731
for state, setup in (("empty", lambda ctx: None), ("lost", copied_records)):
    for label, change, line, passphrase, text in (
            ("wrong-passphrase", lambda b: b, lambda ctx: ctx.ident.file_bytes, b"wrong", lambda ctx: b"could not open the backup " + B(ctx) + b": incorrect passphrase"),
            ("damaged-body", lambda b: b[:-1] + bytes([b[-1] ^ 1]), lambda ctx: ctx.ident.file_bytes, PASS, None),
            ("no-identity", lambda b: b, lambda ctx: b"just a note\n", PASS, lambda ctx: b"the backup " + B(ctx) + b" does not hold an age identity"),
            ("lower-case-key", lambda b: b, lambda ctx: ctx.ident.key_line.lower() + b"\n", PASS, lambda ctx: b"the backup " + B(ctx) + b" does not hold an age identity")):
        def expect(ctx, obs, text=text):
            E.exit_fail(ctx, obs[0])
            if text:
                E.stderr(ctx, obs[0], E.err(text(ctx)))
            else:
                E.stderr_re(ctx, obs[0], re.escape(b"Error: could not open the backup " + B(ctx) + b": ") + rb"[^\n]+\n")
            same_store(ctx, obs[0])
            questions(ctx, 0)
        sc("restore-%s-%s" % (state, label), setup=with_backup(setup, line, change), calls=lambda ctx, p=passphrase: [restoring(ctx, p)], expect=expect)
sc("restore-of-another-store", setup=with_backup(copied_records, lambda ctx: ctx.other_ident.file_bytes), calls=lambda ctx: [restoring(ctx)],
   expect=lambda ctx, obs: (stays(ctx, obs, b"the identity in " + B(ctx) + b" opens none of the 2 records of this store; nothing was changed", before=b""), questions(ctx, 0)))
for word in ("cancel", "silent", "other"):
    sc("restore-not-opened-%s" % word, setup=with_backup(copied_records), calls=lambda ctx, word=word: [restoring(ctx, answers=[word])],
       expect=lambda ctx, obs, word=word: stays(ctx, obs, (b"this Mac's Secure Enclave did not protect the identity: " if word == "other" else NOT_OPENED)
                                                + OPENING[word](ctx)[len(NOT_OPENED):], before=b""))


# ---------------------------------------------------------------- interruptions

def aside(ctx, argv, lines, answers=()):
    """Another process of the same program on its own terminal, from its start to its end: (status, stderr)."""
    d = ctx.path("sub", "aside-%d" % len(ctx.notes.setdefault("aside", [])))
    os.mkdir(d)
    ctx.notes["aside"].append(d)
    with open(os.path.join(d, "answers"), "w") as f:
        f.write("".join(a + "\n" for a in answers))
    c = Call(argv, env={"HB_SUBSTITUTE": d})
    env = core.build_env(ctx, c)
    core.safe4_check(ctx.root, ctx.tools, env, ctx.root.pb("cwd"))
    exe = [e.path for e in os.scandir(ctx.path("sub", "exe")) if e.is_file()][0]
    master, slave = os.openpty()

    def drain():
        # On macOS a program cannot end while its terminal has output that nobody reads.
        try:
            while os.read(master, 4096):
                pass
        except OSError:
            pass
    reader = threading.Thread(target=drain, daemon=True)
    reader.start()
    try:
        os.write(master, b"".join(x + b"\n" for x in lines))
        p = procs.start([b"himitsu-bako"] + argv, executable=exe, stdin=slave, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env,
                        cwd=ctx.path("cwd"), start_new_session=True, preexec_fn=lambda: fcntl.ioctl(slave, termios.TIOCSCTTY, 0))
        err = p.communicate(timeout=40)[1]
    finally:
        os.close(slave)
        reader.join(5)
        os.close(master)
    ctx.notes.setdefault("aside_said", []).append((p.returncode, err))


def setup_new(ctx):
    ctx.clipboard(ctx.canary)
    ctx.notes["key_lost"] = True  # nobody can name the key of a store that was not finished


NEW, MIGRATE, RESTORE = "new", "migrate", "restore"
SETUP = {NEW: setup_new, MIGRATE: lambda ctx: ctx.standard_store(), RESTORE: with_backup(copied_records)}


def operation(ctx, what, steps, **kw):
    """One of the three that publish, up to where the given steps take over."""
    if what == RESTORE:
        return restoring(ctx, steps=steps, **kw)
    return call(ctx, [b"-s" if what == NEW else b"--migrate"], tty=True, steps=choose(b"backup", backup_path(ctx)) + steps, **kw)


# The instants before the publication: what is waited for there, and the answers that lead to it.
BEFORE = {"seal": ("seal-1", []), "question": ("unseal-1", []), "backup-written": ("flush-1", passphrases()[:6]), "backup-checked": ("flush-2", passphrases()),
          "ready": ("flush-3", passphrases())}
PROMPTS = {"first-prompt": (prompt(ENTER, b"")[:2], 0), "second-prompt": (prompt(ENTER, PASS) + prompt(CONFIRM, b"")[:2], 0),
           "third-prompt": (passphrases()[:6] + prompt(AGAIN, b"")[:2], 1)}


def interrupted(what, sig, published=False, by_key=False):
    def expect(ctx, obs):
        o = obs[0]
        E.status(ctx, o, "signal", int(sig))
        temporary = [p for p in o["diff"]["added"] if p.startswith(b"store/.hb-identity-")]
        plain_there = b"store/identity.txt" in o["tree"]
        if published:
            sealed_is(ctx, ctx.ident.key_line if what != NEW else new_key(ctx))
            if what == MIGRATE and not plain_there:
                ctx.fail("identity.txt is gone")
            if what != RESTORE:
                if b"home/backup.age" not in o["tree"]:
                    ctx.fail("the backup of a published identity is gone")
                backup_opens(ctx, ctx.ident.key_line if what != NEW else new_key(ctx))
        else:
            if b"store/identity.enclave" in o["tree"]:
                ctx.fail("an identity was published")
            if what == NEW and plain_there or what == MIGRATE and not plain_there:
                ctx.fail("identity.txt is %s" % ("there" if plain_there else "gone"))
            if sig != signal.SIGKILL and what != RESTORE and b"home/backup.age" in o["tree"]:
                ctx.fail("a backup file is left")
        if sig != signal.SIGKILL:
            if temporary:
                ctx.fail("a temporary file is left: %r" % temporary)
            if not o["echo"]:
                ctx.fail("the terminal does not echo any more")
            if b"Error" in o["stderr"] or b"was checked" in o["stderr"]:
                ctx.fail("output after the signal: %r" % o["stderr"][-200:])
        again(ctx, obs[1:], what, published)
    return expect


def again(ctx, later, what, published):
    """The same intention again, with the same name for the backup, ends well."""
    if later:
        E.exit_ok(ctx, later[0], call=1)
        sealed_is(ctx, ctx.ident.key_line if what != NEW else new_key(ctx))
        if what == MIGRATE and b"store/identity.txt" in later[0]["tree"]:
            ctx.fail("identity.txt is still there")


def second_try(ctx, what, published, sig):
    if sig == signal.SIGKILL and not published:
        # A kill can leave a backup that nothing called good; the name is then taken, and the user removes it.
        return [call(ctx, [b"-s" if what == NEW else b"--migrate"], tty=True, steps=choose(b"skip") + (name_prompt() if what == NEW else []))] if what != RESTORE else [restoring(ctx)]
    if published:
        return {NEW: lambda: [call(ctx, [b"-s"], stdin=b"fresh\n")], MIGRATE: lambda: [call(ctx, [b"--migrate"])], RESTORE: lambda: [call(ctx, ALPHA)]}[what]()
    return [operation(ctx, what, [] if what == RESTORE else passphrases() + (name_prompt() if what == NEW else []))]


for what in (NEW, MIGRATE, RESTORE):
    for label, (stop, steps) in BEFORE.items():
        if what == RESTORE:
            if label.startswith("backup"):
                continue
            stop, steps = {"ready": "flush-1"}.get(label, stop), []
        for sig in SIGNALS + (signal.SIGKILL,):
            sc("%s-%s-%s" % (what, sig.name.lower(), label), setup=SETUP[what], tags=("identity_changes",), expect=interrupted(what, sig),
               calls=lambda ctx, what=what, stop=stop, steps=steps, sig=sig: [
                   operation(ctx, what, steps + [at(ctx, stop), Step("signal", sig)], stops=(stop,))] + second_try(ctx, what, False, sig))
    for sig in SIGNALS + (signal.SIGKILL,):
        stop = "flush-2" if what == RESTORE else "flush-4"
        sc("%s-%s-just-published" % (what, sig.name.lower()), setup=SETUP[what], tags=("identity_changes",), expect=interrupted(what, sig, published=True),
           calls=lambda ctx, what=what, stop=stop, sig=sig: [
               operation(ctx, what, ([] if what == RESTORE else passphrases()) + [at(ctx, stop), Step("signal", sig)], stops=(stop,))] + second_try(ctx, what, True, sig))
for label, (steps, _) in PROMPTS.items():
    for what in (NEW, MIGRATE, "backup"):
        for how, last in [("ctrl-c", Step("send_tty", b"\x03"))] + [(s.name.lower(), Step("signal", s)) for s in (signal.SIGTERM, signal.SIGHUP)]:
            sig = {"ctrl-c": signal.SIGINT, "sigterm": signal.SIGTERM, "sighup": signal.SIGHUP}[how]

            def expect(ctx, obs, what=what, sig=sig):
                if what != "backup":
                    return interrupted(what, sig)(ctx, obs)
                E.status(ctx, obs[0], "signal", int(sig))
                same_store(ctx, obs[0])
                if not obs[0]["echo"]:
                    ctx.fail("the terminal does not echo any more")
            sc("%s-%s-%s" % (what, how, label), setup=protected_store if what == "backup" else SETUP[what], expect=expect, tags=("identity_changes",),
               calls=lambda ctx, what=what, steps=steps, last=last: [
                   each_command(ctx, "backup", steps=steps + [last]) if what == "backup" else operation(ctx, what, steps + [last])])


def after_removal(ctx, obs):
    E.status(ctx, obs[0], "signal", int(signal.SIGTERM))
    E.tree_changes(ctx, obs[0], added=[rb"store/identity\.enclave"], removed=[rb"store/identity\.txt"])
    said(ctx, obs, 1)


sc("migrate-sigterm-after-the-removal", setup=lambda ctx: ctx.standard_store(), tags=("identity_changes",),
   calls=lambda ctx: [call(ctx, [b"--migrate"], tty=True, stops=("flush-3",), steps=choose(b"skip") + [at(ctx, "flush-3"), Step("signal", signal.SIGTERM)]),
                      call(ctx, [b"--migrate"])],
   expect=lambda ctx, obs: after_removal(ctx, obs))


# ---------------------------------------------------------------- several commands at once

def overtaken(backup=None):
    return b"The store changed meanwhile, and is looked at again" + (b"; the backup " + E.goq(backup) + b" was removed" if backup else b"") + b".\n"


def aside_ended(ctx, status=0, n=0):
    got = ctx.notes["aside_said"][n]
    if got[0] != status:
        ctx.fail("the other command ended with %r: %r" % got)


def while_at(ctx, stop, act):
    """At this instant of the command, something else happens; then it goes on."""
    return [at(ctx, stop), Step("call", act, timeout=60), go(ctx, stop)]


def two_first_saves(ctx, obs):
    o = obs[0]
    aside_ended(ctx)
    E.exit_ok(ctx, o)
    E.stderr(ctx, o, WARN_NEW + ASK + ASK_FILE + NOTICE + overtaken(backup_path(ctx)) + b"Secret name: Saved \"fresh\".\n")
    questions(ctx, 2)
    if b"home/backup.age" in o["tree"]:
        ctx.fail("the backup of an identity that was not published is left")
    if new_key(ctx):
        E.records(ctx, o, {b"fresh": ctx.canary, b"other": ctx.canary})
    if [p for p in o["tree"] if b".hb-identity-" in p] or b"store/identity.txt" in o["tree"]:
        ctx.fail("something is left over")


sc("two-first-saves", setup=setup_new, expect=two_first_saves,
   calls=lambda ctx: [call(ctx, [b"-s"], tty=True, stops=("flush-3",), steps=choose(b"backup", backup_path(ctx)) + passphrases()
                           + while_at(ctx, "flush-3", lambda: aside(ctx, [b"-s"], [b"skip", b"other"])) + name_prompt())])


def two_migrations(ctx, obs):
    o = obs[0]
    aside_ended(ctx)
    E.exit_ok(ctx, o)
    E.stderr(ctx, o, WARN_MIGRATE + ASK + ASK_FILE + NOTICE + overtaken(backup_path(ctx)) + b"The identity is protected already, in " + enclave(ctx) + b".\n")
    E.tree_changes(ctx, o, added=[rb"store/identity\.enclave"], removed=[rb"store/identity\.txt"])
    sealed_is(ctx, ctx.ident.key_line)
    questions(ctx, 1)


sc("two-migrations-the-other-is-done-first", setup=lambda ctx: ctx.standard_store(), expect=two_migrations, tags=("identity_changes",),
   calls=lambda ctx: [call(ctx, [b"--migrate"], tty=True, stops=("flush-3",), steps=choose(b"backup", backup_path(ctx)) + passphrases()
                           + while_at(ctx, "flush-3", lambda: aside(ctx, [b"--migrate"], [b"skip"])))])
# The other one finds both files between this one's publication and removal, and finishes.
sc("two-migrations-the-other-finishes", setup=lambda ctx: ctx.standard_store(), tags=("identity_changes",),
   calls=lambda ctx: [call(ctx, [b"--migrate"], tty=True, stops=("flush-2",), steps=choose(b"skip")
                           + while_at(ctx, "flush-2", lambda: aside(ctx, [b"--migrate"], [])))],
   expect=lambda ctx, obs: (aside_ended(ctx), migrated(False)(ctx, obs)))


def meets_another_key(ctx, obs):
    o = obs[0]
    E.exit_fail(ctx, o)
    E.stderr_re(ctx, o, re.escape(WARN_MIGRATE + ASK + overtaken() + b"Error: " + plain(ctx) + b" and " + enclave(ctx)
                                  + b" hold different identities. Of 2 records the first opens 2 and the second 0. ") + rb".*\n")
    E.tree_changes(ctx, o, added=[rb"store/identity\.enclave"])
    sealed_is(ctx, ctx.other_ident.key_line)
    questions(ctx, 2)


def put_enclave(ctx, line):
    """As another command publishes: a new file under the name."""
    ctx.write(ctx.path("store", "new"), fixtures.seal_stand_in(line, tag=b"9.9"))
    os.rename(ctx.path("store", "new"), ctx.path("store", "identity.enclave"))


def put_plain(ctx, ident):
    ctx.write(ctx.path("store", "new"), ident.file_bytes)
    os.rename(ctx.path("store", "new"), ctx.path("store", "identity.txt"))


sc("migration-meets-another-key", setup=lambda ctx: ctx.standard_store(), expect=meets_another_key,
   calls=lambda ctx: [call(ctx, [b"--migrate"], tty=True, stops=("flush-1",), steps=choose(b"skip") + while_at(ctx, "flush-1", lambda: put_enclave(ctx, ctx.other_ident.key_line)))])


def not_removed(text):
    """Published, and the plaintext file stays: this command did not show that the two belong together."""
    def expect(ctx, obs):
        o = obs[0]
        E.exit_fail(ctx, o)
        E.stderr(ctx, o, WARN_MIGRATE + ASK + ASK_FILE + NOTICE + E.err(text(ctx) + b"; the backup " + B(ctx) + b" was checked and stays"))
        if b"store/identity.txt" not in o["tree"]:
            ctx.fail("identity.txt was removed")
        if b"home/backup.age" not in o["tree"]:
            ctx.fail("the backup is gone")
        backup_opens(ctx, ctx.ident.key_line)
    return expect


PLAIN_CHANGED = lambda ctx: plain(ctx) + b" is no longer the file that was imported, and was not removed; himitsu-bako --migrate says what to do"  # noqa: E731
ENCLAVE_CHANGED = lambda ctx: enclave(ctx) + b" is no longer the file that this command opened, so " + plain(ctx) + b" was not removed; himitsu-bako --migrate says what to do"  # noqa: E731
for label, act, text in (
        ("plain-replaced-by-another-key", lambda ctx: put_plain(ctx, ctx.other_ident), PLAIN_CHANGED),
        ("plain-replaced-by-a-copy", lambda ctx: put_plain(ctx, ctx.ident), PLAIN_CHANGED),
        ("plain-gets-a-further-line", lambda ctx: ctx.write(ctx.path("store", "identity.txt"), ctx.ident.file_bytes + b"AGE-SECRET-KEY-1NEW\n"), PLAIN_CHANGED),
        ("plain-gets-a-second-name", lambda ctx: os.link(ctx.path("store", "identity.txt"), ctx.path("store", ".hb-identity-late")), PLAIN_CHANGED),
        ("enclave-replaced-by-another-key", lambda ctx: put_enclave(ctx, ctx.other_ident.key_line), ENCLAVE_CHANGED),
        ("enclave-replaced-by-the-same-key", lambda ctx: put_enclave(ctx, ctx.ident.key_line), ENCLAVE_CHANGED),
        ("enclave-gone", lambda ctx: os.remove(ctx.path("store", "identity.enclave")), ENCLAVE_CHANGED),
        ("enclave-behind-a-link", lambda ctx: (os.rename(ctx.path("store", "identity.enclave"), ctx.path("home", "moved")),
                                               os.symlink(ctx.path("home", "moved"), ctx.path("store", "identity.enclave"))), ENCLAVE_CHANGED),
        ("enclave-cut", lambda ctx: os.truncate(ctx.path("store", "identity.enclave"), 20), ENCLAVE_CHANGED)):
    sc("migrate-%s" % label, setup=lambda ctx: ctx.standard_store(), expect=not_removed(text), tags=("identity_changes", "allow_secret_hits"),
       calls=lambda ctx, act=act: [call(ctx, [b"--migrate"], tty=True, stops=("flush-4",), steps=choose(b"backup", backup_path(ctx)) + passphrases()
                                        + while_at(ctx, "flush-4", lambda: act(ctx)))])
for label, act, text in (("plain-replaced", lambda ctx: put_plain(ctx, ctx.other_ident), PLAIN_CHANGED),
                         ("enclave-replaced", lambda ctx: put_enclave(ctx, ctx.other_ident.key_line), ENCLAVE_CHANGED)):
    sc("finishing-%s" % label, setup=both, tags=("identity_changes",),
       calls=lambda ctx, act=act: [call(ctx, [b"--migrate"], stops=("flush-2",), steps=while_at(ctx, "flush-2", lambda: act(ctx)))],
       expect=lambda ctx, obs, text=text: (E.exit_fail(ctx, obs[0]), E.stderr(ctx, obs[0], E.err(text(ctx))),
                                           ctx.fail("identity.txt was removed") if b"store/identity.txt" not in obs[0]["tree"] else None))


def becomes_plain(ctx, obs):
    """A first save of an older version was faster: its identity is the store's, and nothing protected is published."""
    o = obs[0]
    E.exit_ok(ctx, o)
    E.stderr(ctx, o, WARN_NEW + ASK + overtaken() + b"Secret name: Saved \"fresh\".\n")
    E.tree_changes(ctx, o, added=[rb"store", rb"store/secrets", rb"store/identity\.txt", rb"store/recipient\.txt", RECORD])
    E.records(ctx, o, {b"fresh": ctx.canary})


sc("first-save-meets-an-older-version", setup=setup_new, expect=becomes_plain,
   calls=lambda ctx: [call(ctx, [b"-s"], tty=True, stops=("flush-1",), steps=choose(b"skip") + while_at(ctx, "flush-1", lambda: put_plain(ctx, ctx.ident)) + name_prompt())])


def no_record(text, tree=()):
    def expect(ctx, obs):
        o = obs[0]
        E.exit_fail(ctx, o)
        if not o["stderr"].endswith(b"Secret name: " + E.err(text(ctx))):
            ctx.fail("stderr %r, expected the end %r" % (o["stderr"], E.err(text(ctx))))
        got = [p for p in o["diff"]["added"] if b"store/secrets/" in p] + o["diff"]["changed"]
        if [p for p in got if p not in tree]:
            ctx.fail("a record was written: %r" % got)
    return expect


CHANGED = quoted(b"the identity of the store was changed meanwhile; nothing was saved")
# An older version creates its identity beside the protected one while the save waits for the name.
LATE = {"older-version": (lambda ctx: put_plain(ctx, ctx.other_ident), TWO),
        "enclave-replaced": (lambda ctx: put_enclave(ctx, ctx.other_ident.key_line), CHANGED),
        "enclave-gone": (lambda ctx: os.remove(ctx.path("store", "identity.enclave")), CHANGED)}
for label, (act, text) in LATE.items():
    for what, setup, argv, steps in (("second-save", lambda ctx: (protected_store(ctx), ctx.clipboard(ctx.canary)), [b"-s"], []),
                                     ("first-save", setup_new, [b"-s"], choose(b"skip"))):
        sc("%s-at-the-name-%s" % (what, label), setup=setup, tags=("identity_changes",), expect=no_record(text, (b"store/identity.enclave",)),
           calls=lambda ctx, act=act, argv=argv, steps=steps: [call(ctx, argv, tty=True, steps=steps + [
               Step("wait_stderr", rb"Secret name: $", timeout=20), Step("call", lambda: (ctx.notes.setdefault("keys", []).append(new_key(ctx)), act(ctx))),
               typed(b"late")])])
# The last look is directly before the commit: what comes while age checks the new record is seen.
sc("save-older-version-at-the-last-moment", setup=lambda ctx: (protected_store(ctx), ctx.clipboard(ctx.canary)), tags=("identity_changes",),
   calls=lambda ctx: [call(ctx, [b"-s"], stdin=b"late\n", tools={"age": {"steps": {"verify": {"default": {"hold": "verify"}}}}},
                           steps=[Step("wait_hold", "verify"), Step("call", lambda: put_plain(ctx, ctx.other_ident)), Step("release", "verify")])],
   expect=no_record(TWO))


def two_saves(ctx, obs):
    aside_ended(ctx)
    E.exit_ok(ctx, obs[0])
    E.records(ctx, obs[0], {b"alpha": ctx.value(b"alpha"), b"bravo": ctx.value(b"bravo"), b"mine": ctx.canary, b"theirs": ctx.canary})


sc("two-saves-in-a-protected-store", setup=lambda ctx: (protected_store(ctx), ctx.clipboard(ctx.canary)), expect=two_saves,
   calls=lambda ctx: [call(ctx, [b"-s"], tty=True, steps=[Step("wait_stderr", rb"Secret name: $"), Step("call", lambda: aside(ctx, [b"-s"], [b"theirs"]), timeout=60), typed(b"mine")])])
for cmd in ("reveal", "save", "backup"):
    sc("%s-while-a-migration-is-unfinished" % cmd, setup=lambda ctx: (ctx.standard_store(), ctx.clipboard(ctx.canary)), tags=("identity_changes",),
       calls=lambda ctx, cmd=cmd: [call(ctx, [b"--migrate"], tty=True, stops=("flush-2",), steps=choose(b"skip") + while_at(
           ctx, "flush-2", lambda: aside(ctx, {"reveal": ALPHA, "save": [b"-s"], "backup": [b"--backup", backup_path(ctx)]}[cmd], [b"x"])))],
       expect=lambda ctx, obs: (aside_ended(ctx, 1), ctx.fail("the other command said %r" % ctx.notes["aside_said"][0][1]) if ctx.notes["aside_said"][0][1] != E.err(TWO(ctx)) else None,
                                migrated(False)(ctx, obs)))


# ---------------------------------------------------------------- recipient.txt

IS_IDENTITY = lambda ctx: b"recipient file " + E.goq(ctx.root.pb("store", "recipient.txt")) + b" is the identity file; remove it and save again"  # noqa: E731


def recipient(label, change, good, setup=protected_store, text=IS_IDENTITY):
    """recipient.txt leads to an identity file, or to where one was: a save must not write through it."""
    def prepared(ctx):
        setup(ctx)
        ctx.clipboard(ctx.canary)
        if os.path.lexists(ctx.path("store", "recipient.txt")):
            os.remove(ctx.path("store", "recipient.txt"))
        change(ctx, ctx.path("store", "recipient.txt"))

    def expect(ctx, obs):
        o = obs[0]
        if good:
            E.exit_ok(ctx, o)
            E.records(ctx, o, {b"alpha": ctx.value(b"alpha"), b"bravo": ctx.value(b"bravo"), b"x": ctx.canary})
            return
        E.exit_fail(ctx, o)
        E.stderr(ctx, o, E.err(text(ctx)))
        same_store(ctx, o)
    sc("recipient-%s" % label, setup=prepared, calls=lambda ctx: [each_command(ctx, "save")], expect=expect)


recipient("missing", lambda ctx, p: None, True)
recipient("an-ordinary-link", lambda ctx, p: (ctx.write(ctx.path("home", "r.txt"), b"old"), os.symlink(ctx.path("home", "r.txt"), p)), True)
recipient("linked-to-the-protected-file", lambda ctx, p: os.symlink("identity.enclave", p), False)
recipient("same-file-as-the-protected-one", lambda ctx, p: os.link(ctx.path("store", "identity.enclave"), p), False)
MISSING_TARGET = lambda ctx: (b"failed to write age recipient: " + ctx.root.pb("store", "recipient.txt")  # noqa: E731
                              + b" is a symbolic link to a missing file; remove it and save again")
recipient("linked-to-the-removed-plain-file", lambda ctx, p: os.symlink("identity.txt", p), False, text=MISSING_TARGET)
recipient("linked-to-it-through-another-link", lambda ctx, p: (os.symlink(ctx.path("store", "identity.txt"), ctx.path("home", "hop")), os.symlink(ctx.path("home", "hop"), p)), False, text=MISSING_TARGET)
recipient("linked-to-a-protected-file-to-be-legacy", lambda ctx, p: os.symlink("identity.enclave", p), False, setup=lambda ctx: ctx.standard_store())
recipient("linked-to-the-plain-file-legacy", lambda ctx, p: os.symlink("identity.txt", p), False, setup=lambda ctx: ctx.standard_store())


# ---------------------------------------------------------------- a disk that does not confirm

def unconfirmed(what, n, text, published, kept=b""):
    def expect(ctx, obs):
        o = obs[0]
        E.exit_fail(ctx, o)
        if not o["stderr"].endswith(E.err(text(ctx) + (kept and kept(ctx)))):
            ctx.fail("stderr %r, expected the end %r" % (o["stderr"][-600:], E.err(text(ctx) + (kept and kept(ctx)))))
        if (b"store/identity.enclave" in o["tree"]) != published:
            ctx.fail("identity.enclave is %s" % ("missing" if published else "there"))
        if (b"home/backup.age" in o["tree"]) != published:
            ctx.fail("the backup is %s" % ("gone" if published else "left"))
        if (b"store/identity.txt" in o["tree"]) != (what == MIGRATE):
            ctx.fail("identity.txt was changed")
        if [p for p in o["tree"] if b".hb-identity-" in p]:
            ctx.fail("a temporary file is left")
        again(ctx, obs[1:], what, published)
    sc("%s-flush-%d-fails" % (what, n), setup=SETUP[what], expect=expect, tags=("identity_changes",),
       calls=lambda ctx: [operation(ctx, what, passphrases()[:6 if n == 1 else None], files={"fail-flush-%d" % n: "5"})] + second_try(ctx, what, published, signal.SIGTERM))


EIO = b": input/output error"
STAYS = lambda ctx: b"; the backup " + B(ctx) + b" was checked and stays"  # noqa: E731
UNCONFIRMED = lambda ctx: b"the protected identity " + enclave(ctx) + b" was written, and the disk did not confirm it (sync " + ctx.root.pb("store") + EIO + b"). "  # noqa: E731
WHAT_NOW = {NEW: lambda ctx: b"No secret was saved; save it again",
            MIGRATE: lambda ctx: plain(ctx) + b" is still there; himitsu-bako --migrate confirms and finishes",
            RESTORE: lambda ctx: b"The store can be used, and nothing has to be repeated; keep the backup"}
for what in (NEW, MIGRATE):
    unconfirmed(what, 1, lambda ctx: b"no backup was made at " + B(ctx) + b": sync " + backup_path(ctx) + EIO, False)
    unconfirmed(what, 2, lambda ctx: b"no backup was made at " + B(ctx) + b": sync " + ctx.root.pb("home") + b"/" + EIO + GONE(ctx), False)
    unconfirmed(what, 4, lambda ctx, what=what: UNCONFIRMED(ctx) + WHAT_NOW[what](ctx), True, STAYS)


def temporary_unconfirmed(ctx, obs):
    o = obs[0]
    E.exit_fail(ctx, o)
    m = re.search(rb"Error: failed to write the protected identity: sync (\S+/\.hb-identity-\w+): input/output error" + re.escape(GONE(ctx)) + rb"\n$", o["stderr"])
    if not m:
        ctx.fail("stderr %r" % o["stderr"][-500:])
    same_store(ctx, o)


sc("migrate-flush-3-fails", setup=lambda ctx: ctx.standard_store(), expect=temporary_unconfirmed,
   calls=lambda ctx: [operation(ctx, MIGRATE, passphrases(), files={"fail-flush-3": "5"})])
# Error numbers that say "not here" are no failure for a backup, which fsync then covers, and are one for the store.
for number, name in ((45 if E.IS_DARWIN else 95, "not-supported"), (22, "invalid")):
    sc("backup-flush-%s" % name, setup=protected_store, expect=backed_up(),
       calls=lambda ctx, number=number: [each_command(ctx, "backup", files={"fail-flush-1": str(number), "fail-flush-2": str(number)}, steps=passphrases())])
sc("migrate-store-flush-not-supported", setup=lambda ctx: ctx.standard_store(),
   calls=lambda ctx: [call(ctx, [b"--migrate"], tty=True, files={"fail-flush-1": "45" if E.IS_DARWIN else "95"}, steps=choose(b"skip"))],
   expect=lambda ctx, obs: (E.exit_fail(ctx, obs[0]), same_store(ctx, obs[0])))


def not_finished(ctx, obs):
    E.exit_fail(ctx, obs[0])
    same_store(ctx, obs[0])
    E.exit_ok(ctx, obs[1], call=1)
    if b"store/identity.txt" in obs[1]["tree"]:
        ctx.fail("identity.txt is still there")


# What is not confirmed keeps the plaintext file, also when an unfinished migration is finished.
for n in (1, 2):
    sc("finishing-flush-%d-fails" % n, setup=both, tags=("identity_changes",), expect=not_finished,
       calls=lambda ctx, n=n: [call(ctx, [b"--migrate"], files={"fail-flush-%d" % n: "5"}), call(ctx, [b"--migrate"])])


# ---------------------------------------------------------------- a new store that is not finished

def new_refused(text):
    """Refused after the backup was chosen: a new store is left with its directories and nothing in them."""
    def expect(ctx, obs):
        o = obs[0]
        E.exit_fail(ctx, o)
        E.stderr(ctx, o, WARN_NEW + ASK + ASK_FILE + E.err(text(ctx)))
        E.tree_changes(ctx, o, added=[rb"store", rb"store/secrets"])
        questions(ctx, 1)
    return expect


for word in NO_ADVICE:
    sc("new-not-opened-%s" % word, setup=setup_new, calls=lambda ctx, word=word: [operation(ctx, NEW, [], answers=[word])],
       expect=new_refused(lambda ctx, word=word: (b"this Mac's Secure Enclave did not protect the identity: " if word in ("busy", "other") else NOT_OPENED)
                          + OPENING[word](ctx)[len(NOT_OPENED):]))


def restore_interrupted(sig):
    def expect(ctx, obs):
        E.status(ctx, obs[0], "signal", int(sig))
        same_store(ctx, obs[0])
        questions(ctx, 0)
        if not obs[0]["echo"]:
            ctx.fail("the terminal does not echo any more")
    return expect


for how, sig, last in (("ctrl-c", signal.SIGINT, Step("send_tty", b"\x03")), ("sigterm", signal.SIGTERM, Step("signal", signal.SIGTERM)),
                       ("sighup", signal.SIGHUP, Step("signal", signal.SIGHUP))):
    sc("restore-%s-at-the-prompt" % how, setup=with_backup(copied_records), expect=restore_interrupted(sig),
       calls=lambda ctx, last=last: [call(ctx, [b"--restore", backup_path(ctx)], tty=True, steps=prompt(ENTER, b"")[:2] + [last])])


# ---------------------------------------------------------------- programs that know nothing of identity.enclave
# The Linux form, which treats a store as 2.0.3 does, and 1.1.0, on a store that macOS has protected.

def older(name, setup, argv, stdin, expect, sides):
    scenario("pi-older-%s" % name, setup=lambda ctx: (setup(ctx), ctx.clipboard(ctx.canary)), calls=[Call(argv, stdin=stdin)],
             expect=lambda ctx, obs: (kept(ctx, obs[0]), expect(ctx, obs[0])), sides=sides, machines=("linux",))


def kept(ctx, o):
    if [k for k in ("changed", "removed") if b"store/identity.enclave" in o["diff"][k]]:
        ctx.fail("identity.enclave was touched")


def refuses_by_d4(ctx, o):
    path = ctx.root.pb("store", "identity.txt")
    E.exit_fail(ctx, o)
    E.stderr(ctx, o, E.err(b"identity file " + E.goq(path) + b" is missing but the store contains secrets; restore the identity file, "
                           b"or move the old secret files away to start a new store"))
    E.unchanged(ctx, o)


def makes_a_second_identity(ctx, o):
    E.exit_ok(ctx, o)
    if b"store/identity.txt" not in o["diff"]["added"]:
        ctx.fail("no identity.txt was made: %r" % o["diff"])


older("save-with-records", protected_store, [b"-s"], b"x\n", refuses_by_d4, ("port",))
older("save-without-records", lambda ctx: protected_store(ctx, names=()), [b"-s"], b"x\n", makes_a_second_identity, ("port",))
# 1.1.0 makes a new identity although there are records, and its new record opens only with that one.
older("1-1-0-save-with-records", protected_store, [b"-s"], b"x\n", makes_a_second_identity, ("baseline",))
older("reveal", protected_store, [b"--timeout=0", b"alpha"], b"",
      lambda ctx, o: (E.exit_fail(ctx, o), E.stderr(ctx, o, E.err(b"open " + ctx.root.pb("store", "identity.txt") + b": no such file or directory"))), ("port", "baseline"))
older("reveal-beside-an-identity-txt", both, [b"--timeout=0", b"alpha"], b"", lambda ctx, o: (E.exit_ok(ctx, o), E.clipboard(ctx, o, ctx.value(b"alpha"))), ("port", "baseline"))


# ---------------------------------------------------------------- what a first save showed on macOS before

def modes_of_a_new_store(ctx, obs):
    provisioned(ctx, obs, True)
    o = obs[0]
    for d in (b"store", b"store/secrets"):
        E.mode(ctx, o, d, "0700")
    for f in o["tree"]:
        if f in (b"store/identity.enclave", b"store/recipient.txt", b"home/backup.age") or f.startswith(b"store/secrets/"):
            E.mode(ctx, o, f, "0600")


for mask in (0o000, 0o077):
    sc("new-store-umask-%03o" % mask, setup=lambda ctx: ctx.clipboard(ctx.canary), expect=modes_of_a_new_store,
       calls=lambda ctx, mask=mask: [call(ctx, [b"-s"], tty=True, umask=mask, steps=choose(b"backup", backup_path(ctx)) + passphrases() + name_prompt())])


def identity_before_the_name(ctx, obs):
    """The identity is made, backed up and published before the name is asked; a name that is refused changes nothing of that."""
    o = obs[0]
    E.exit_fail(ctx, o)
    E.stderr(ctx, o, WARN_NEW + ASK + ASK_FILE + NOTICE + created(ctx) + checked(ctx) + b"Secret name: " + E.err(b"secret name must not be empty"))
    E.tree_changes(ctx, o, added=[rb"store", rb"store/secrets", rb"store/identity\.enclave", rb"store/recipient\.txt", rb"home/backup\.age"])
    key = new_key(ctx)
    if key:
        backup_opens(ctx, key)
    E.exit_ok(ctx, obs[1], call=1)
    E.records(ctx, obs[1], {b"fresh": ctx.canary}, call=1)


sc("new-store-empty-name", setup=lambda ctx: ctx.clipboard(ctx.canary), expect=identity_before_the_name,
   calls=lambda ctx: [call(ctx, [b"-s"], tty=True, steps=choose(b"backup", backup_path(ctx)) + passphrases() + name_prompt(b"")), call(ctx, [b"-s"], stdin=b"fresh\n")])


def while_a_key_is_made(ctx, obs):
    E.status(ctx, obs[0], "signal", int(ctx.notes["sent"]))
    E.tree_changes(ctx, obs[0], added=[rb"store", rb"store/secrets"])
    questions(ctx, 0)
    if ctx.notes["sent"] != signal.SIGKILL:
        E.no_pending(ctx, obs[0])


for sig in SIGNALS + (signal.SIGKILL,):
    sc("new-%s-while-age-keygen-runs" % sig.name.lower(), setup=lambda ctx, sig=sig: (setup_new(ctx), ctx.notes.update(sent=sig)), expect=while_a_key_is_made,
       tags=("allow_leftovers",) if sig == signal.SIGKILL else (),
       calls=lambda ctx, sig=sig: [call(ctx, [b"-s"], tty=True, tools={"age-keygen": {"steps": {"generate": {"default": {"hold": "held"}}}}},
                                        steps=choose(b"skip") + [Step("wait_hold", "held", timeout=20), Step("signal", sig)])])


# ---------------------------------------------------------------- the file at the name is not the one this command made

def migrated_aside(ctx):
    """The user gives the name to another command, which finishes: a migration with a backup that it calls good."""
    os.remove(backup_path(ctx))
    aside(ctx, [b"--migrate"], [b"backup", backup_path(ctx), PASS, PASS, PASS])


def others_backup_stays(end):
    def expect(ctx, obs):
        aside_ended(ctx)
        if checked(ctx) not in ctx.notes["aside_said"][0][1]:
            ctx.fail("the other command did not call its backup good: %r" % ctx.notes["aside_said"][0][1])
        end(ctx, obs[0])
        sealed_is(ctx, ctx.ident.key_line)
        if os.path.lexists(backup_path(ctx)):
            backup_opens(ctx, ctx.ident.key_line)
        else:
            ctx.fail("the backup of the other command was removed")
    return expect


AT_THIRD = passphrases()[:6] + prompt(AGAIN, b"")[:2]
OTHER_FILE = lambda ctx: b"; " + B(ctx) + b" is another file by now, and was left alone"  # noqa: E731
WRONG_THIRD = lambda ctx: b"could not open the backup " + B(ctx) + b": incorrect passphrase"  # noqa: E731
for how, last in (("window-closed", [Step("signal", signal.SIGHUP)]), ("ctrl-c", [Step("send_tty", b"\x03")]), ("wrong-passphrase", [typed(b"wrong")])):
    sc("backup-name-given-to-another-command-%s" % how, setup=lambda ctx: ctx.standard_store(), tags=("identity_changes",),
       calls=lambda ctx, last=last: [each_command(ctx, "backup", steps=AT_THIRD + [Step("call", lambda: migrated_aside(ctx), timeout=60)] + last)],
       expect=others_backup_stays({"window-closed": lambda ctx, o: E.status(ctx, o, "signal", 1), "ctrl-c": lambda ctx, o: E.status(ctx, o, "signal", 2),
                                   "wrong-passphrase": lambda ctx, o: None}[how]))


def fate(text, there):
    """A backup that failed its check, and what became of the file."""
    def expect(ctx, obs):
        E.exit_fail(ctx, obs[0])
        if not obs[0]["stderr"].endswith(E.err(WRONG_THIRD(ctx) + text(ctx))):
            ctx.fail("stderr %r, expected the end %r" % (obs[0]["stderr"][-400:], WRONG_THIRD(ctx) + text(ctx)))
        if os.path.lexists(backup_path(ctx)) != there:
            ctx.fail("the file is %s" % ("gone" if there else "there"))
    return expect


for label, act, text, there in (
        ("moved-away", lambda ctx: os.rename(backup_path(ctx), ctx.path("home", "moved.age")), lambda ctx: b"; the backup " + B(ctx) + b" is no longer there", False),
        ("replaced", lambda ctx: (os.remove(backup_path(ctx)), existing(ctx)), OTHER_FILE, True),
        ("replaced-by-a-copy", lambda ctx: (os.rename(backup_path(ctx), ctx.path("home", "moved.age")),
                                            ctx.write(os.fsdecode(backup_path(ctx)), read(ctx, "home", "moved.age"))), OTHER_FILE, True),
        ("replaced-by-a-copy-with-more", lambda ctx: ctx.write(os.fsdecode(backup_path(ctx)), read(ctx, "home", "backup.age") + b"x"), OTHER_FILE, True),
        ("replaced-by-a-link", lambda ctx: (os.rename(backup_path(ctx), ctx.path("home", "moved.age")), os.symlink("moved.age", backup_path(ctx))), OTHER_FILE, True),
        ("directory-locked", lambda ctx: os.chmod(ctx.path("home"), 0o500),
         lambda ctx: b"; the backup " + B(ctx) + b" could not be removed (remove " + backup_path(ctx) + b": permission denied), and does not count as one", True)):
    sc("backup-failed-and-%s" % label, setup=protected_store, expect=fate(text, there),
       calls=lambda ctx, act=act: [each_command(ctx, "backup", steps=AT_THIRD + [Step("call", lambda: act(ctx)), typed(b"wrong")])])


NO_BACKUP = lambda ctx: B(ctx) + b" is no longer the backup that was checked, so there is no backup"  # noqa: E731
PUBLISHED_NONE = b". This command published no identity"
ELSE_CHANGED = b", and something else changed the store meanwhile"


def no_last_word(ctx, obs):
    E.exit_fail(ctx, obs[0])
    E.stderr(ctx, obs[0], NOTICE + E.err(NO_BACKUP(ctx)))
    same_store(ctx, obs[0])


sc("backup-away-before-the-last-word", setup=protected_store, expect=no_last_word,
   calls=lambda ctx: [each_command(ctx, "backup", stops=("flush-2",), steps=passphrases() + while_at(ctx, "flush-2", lambda: os.remove(backup_path(ctx))))])


def nothing_without_the_backup(now):
    def expect(ctx, obs):
        o = obs[0]
        E.exit_fail(ctx, o)
        E.stderr(ctx, o, WARN_MIGRATE + ASK + ASK_FILE + NOTICE + E.err(NO_BACKUP(ctx) + PUBLISHED_NONE + now(ctx)))
        if b"store/identity.enclave" in o["tree"] or b"store/identity.txt" not in o["tree"]:
            ctx.fail("the store was changed")
    return expect


for label, act, now in (("away", lambda ctx: os.remove(backup_path(ctx)), lambda ctx: b""), ("replaced", lambda ctx: (os.remove(backup_path(ctx)), existing(ctx)), OTHER_FILE)):
    sc("migrate-backup-%s-before-the-publication" % label, setup=lambda ctx: ctx.standard_store(), expect=nothing_without_the_backup(now),
       calls=lambda ctx, act=act: [operation(ctx, MIGRATE, passphrases() + while_at(ctx, "flush-3", lambda: act(ctx)), stops=("flush-3",))])


def lost_after(ctx, obs):
    E.exit_ok(ctx, obs[0])
    E.stderr(ctx, obs[0], WARN_MIGRATE + ASK + ASK_FILE + NOTICE + moved(ctx) + b"Warning: " + B(ctx)
             + b" is no longer the backup that was checked. Make another one now: himitsu-bako --backup FILE\n")
    sealed_is(ctx, ctx.ident.key_line)


sc("migrate-backup-away-after-the-publication", setup=lambda ctx: ctx.standard_store(), expect=lost_after, tags=("identity_changes",),
   calls=lambda ctx: [operation(ctx, MIGRATE, passphrases() + while_at(ctx, "flush-4", lambda: os.remove(backup_path(ctx))), stops=("flush-4",))])


def behind_a_link(ctx):
    both(ctx)
    os.rename(ctx.path("store", "identity.enclave"), ctx.path("home", "on-a-stick"))
    os.symlink(ctx.path("home", "on-a-stick"), ctx.path("store", "identity.enclave"))


sc("finishing-with-a-link", setup=behind_a_link, calls=lambda ctx: [call(ctx, [b"--migrate"])],
   expect=refused(lambda ctx: enclave(ctx) + b" is a symbolic link, and without " + plain(ctx) + b" the key would lie only where it leads; put the file itself there first. Nothing was changed", 0))
sc("reveal-through-a-link", setup=lambda ctx: (behind_a_link(ctx), os.remove(ctx.path("store", "identity.txt"))), calls=lambda ctx: [call(ctx, ALPHA)],
   expect=lambda ctx, obs: (E.exit_ok(ctx, obs[0]), E.clipboard(ctx, obs[0], ctx.value(b"alpha"))))


# ---------------------------------------------------------------- a store path that needs cleaning

def spelled(ctx, path):
    ctx.notes["store_dir"] = ctx.store
    return {"SECRET_STORE_DIR": path}


GONE_PARENT = lambda ctx: spelled(ctx, ctx.root.pb("home") + b"/gone/../../store")  # noqa: E731


def through_a_link(ctx):
    """<home>/link leads to <home>/far/deep, so for the system <home>/link/../store is <home>/far/store; cleaned, it is <home>/store."""
    ctx.standard_store(store=ctx.path("home", "store"))
    ctx.notes["store_dir"] = ctx.path("home", "store")
    os.makedirs(ctx.path("home", "far", "deep"))
    os.mkdir(ctx.path("home", "far", "store"))
    os.symlink(ctx.path("home", "far", "deep"), ctx.path("home", "link"))


sc("migrate-store-path-with-a-missing-part", setup=lambda ctx: ctx.standard_store(), expect=migrated(False), tags=("identity_changes",),
   calls=lambda ctx: [call(ctx, [b"--migrate"], tty=True, steps=choose(b"skip"), env=GONE_PARENT(ctx)), call(ctx, ALPHA, env=GONE_PARENT(ctx))])
sc("backup-in-a-store-spelled-through-a-link", setup=through_a_link,
   calls=lambda ctx: [call(ctx, [b"--backup", ctx.root.pb("home", "store", "copy.age")], tty=True, env={"SECRET_STORE_DIR": ctx.root.pb("home") + b"/link/../store"})],
   expect=refused(lambda ctx: E.goq(ctx.root.pb("home", "store", "copy.age")) + b" lies in the store; a backup belongs on another disk or machine", 0))


# ---------------------------------------------------------------- recipient.txt, when a migration publishes meanwhile

def not_written_through(ctx, obs):
    E.exit_fail(ctx, obs[0])
    if not obs[0]["stderr"].endswith(E.err(b"recipient file " + E.goq(ctx.root.pb("store", "recipient.txt")) + b" is the identity file; remove it and save again")):
        ctx.fail("stderr %r" % obs[0]["stderr"])
    sealed_is(ctx, ctx.ident.key_line)


sc("recipient-link-to-a-file-published-meanwhile", expect=not_written_through,
   setup=lambda ctx: (ctx.standard_store(), ctx.clipboard(ctx.canary), os.remove(ctx.path("store", "recipient.txt")), os.symlink("identity.enclave", ctx.path("store", "recipient.txt"))),
   calls=lambda ctx: [call(ctx, [b"-s"], stdin=b"x\n", tools={"age-keygen": {"steps": {"recipient": {"default": {"hold": "held"}}}}},
                           steps=[Step("wait_hold", "held"), Step("call", lambda: put_enclave(ctx, ctx.ident.key_line)), Step("release", "held")])])
legacy = lambda ctx: ctx.standard_store()  # noqa: E731
recipient("legacy-through-two-links-to-a-protected-file-to-be", lambda ctx, p: (os.symlink("../store/identity.enclave", ctx.path("home", "hop")), os.symlink(ctx.path("home", "hop"), p)), False, setup=legacy)
if E.IS_DARWIN:
    recipient("legacy-in-another-letter-case", lambda ctx, p: os.symlink("Identity.Enclave", p), False, setup=legacy)
recipient("legacy-link-to-a-new-file", lambda ctx, p: os.symlink(ctx.path("home", "new.txt"), p), True, setup=legacy)


# ---------------------------------------------------------------- links to nothing in the place of a directory

def leads_nowhere(ctx):
    lost(ctx)
    os.rename(ctx.secrets, ctx.path("home", "secrets-moved"))
    os.symlink(ctx.path("home", "not-mounted"), ctx.secrets)


def nowhere_text(*parts):
    return lambda ctx: b"could not tell whether the store has an identity: open " + ctx.root.pb(*parts) + b": a symbolic link to a missing directory"


for cmd in ("reveal", "backup", "fzf"):
    sc("secrets-lead-nowhere-%s" % cmd, setup=leads_nowhere, calls=lambda ctx, cmd=cmd: [each_command(ctx, cmd)], expect=refused(nowhere_text("store", "secrets"), 0))
sc("secrets-lead-nowhere-migrate", setup=leads_nowhere, calls=lambda ctx: [call(ctx, [b"--migrate"], tty=True)], expect=refused(nowhere_text("store", "secrets"), 0))
sc("secrets-lead-nowhere-restore", setup=leads_nowhere, calls=lambda ctx: [call(ctx, [b"--restore", b"any"], tty=True)], expect=refused(nowhere_text("store", "secrets"), 0))
sc("store-leads-nowhere-migrate", setup=lambda ctx: os.symlink(ctx.path("home", "not-mounted"), ctx.store), calls=lambda ctx: [call(ctx, [b"--migrate"], tty=True)],
   expect=refused(nowhere_text("store"), 0))


# ---------------------------------------------------------------- what the user is told to do next

def cannot_be_removed(ctx, obs):
    """identity.txt cannot be removed: the text says both ways out, and each of them works."""
    text = E.err(b"the identity is protected, and the unprotected file could not be removed: remove " + ctx.root.pb("store", "identity.txt") + b": permission denied"
                 b". Until it is gone no other command runs. Either make it removable (a file that Finder calls locked is not) and run himitsu-bako --migrate again, or move "
                 + enclave(ctx) + b" aside (do not delete it) to go back to the unprotected identity")
    E.exit_fail(ctx, obs[0])
    E.stderr(ctx, obs[0], WARN_MIGRATE + ASK + text)
    E.exit_ok(ctx, obs[1], call=1)
    if ctx.notes["way"] == "again" and b"store/identity.txt" in obs[1]["tree"]:
        ctx.fail("identity.txt is still there")


for way, act, argv in (("again", lambda ctx: None, [b"--migrate"]), ("back", lambda ctx: os.rename(ctx.path("store", "identity.enclave"), ctx.path("home", "aside")), None)):
    sc("migrate-plain-not-removable-%s" % way, setup=lambda ctx, way=way: (ctx.standard_store(), ctx.notes.update(way=way)), expect=cannot_be_removed, tags=("identity_changes",),
       calls=lambda ctx, act=act, argv=argv: [
           call(ctx, [b"--migrate"], tty=True, stops=("flush-2",), steps=choose(b"skip") + while_at(ctx, "flush-2", lambda: os.chmod(ctx.store, 0o500))),
           call(ctx, argv or ALPHA, before=lambda: (os.chmod(ctx.store, 0o700), act(ctx)))])


def restore_unconfirmed(ctx, obs):
    E.exit_fail(ctx, obs[0])
    E.stderr(ctx, obs[0], E.err(UNCONFIRMED(ctx) + WHAT_NOW[RESTORE](ctx)))
    E.exit_ok(ctx, obs[1], call=1)
    E.clipboard(ctx, obs[1], ctx.value(b"alpha"), call=1)


sc("restore-flush-2-fails", setup=with_backup(copied_records), expect=restore_unconfirmed,
   calls=lambda ctx: [restoring(ctx, files={"fail-flush-2": "5"}), call(ctx, ALPHA)])


def records_arrive(ctx):
    os.rename(ctx.path("home", "records"), ctx.path("home", "records-now"))
    for n in os.listdir(ctx.path("home", "records-now")):
        os.rename(ctx.path("home", "records-now", n), ctx.path("store", "secrets", n))


def looked_at_again(ctx, obs):
    E.exit_ok(ctx, obs[0])
    E.stderr(ctx, obs[0], overtaken() + b"Restored the identity as " + enclave(ctx) + b", protected by this Mac.\n")
    questions(ctx, 2)


sc("restore-while-the-records-arrive", expect=looked_at_again,
   setup=with_backup(lambda ctx: (copied_records(ctx), os.rename(ctx.secrets, ctx.path("home", "records")), os.rmdir(ctx.store))),
   calls=lambda ctx: [restoring(ctx, stops=("flush-1",), steps=while_at(ctx, "flush-1", lambda: records_arrive(ctx)) + [
       Step("wait_tty", rb"(?s)Enter passphrase.*Enter passphrase", timeout=20), Step("echo_off"), typed(PASS)])])


# ---------------------------------------------------------------- how long a backup is held open

def held(ctx, expected):
    """Whether the program has the backup open; its disk cannot be ejected then."""
    def look(pid):
        files = [path for _, _, path in procs.info(pid).fds]
        if (backup_path(ctx) in files) != expected:
            ctx.fail("the backup is %s open" % ("not" if expected else "still"))
    return Step("call_pid", look)


sc("new-store-backup-not-held-at-the-name", setup=lambda ctx: ctx.clipboard(ctx.canary), expect=lambda ctx, obs: provisioned(ctx, obs, True),
   calls=lambda ctx: [call(ctx, [b"-s"], tty=True, stops=("flush-3",), steps=choose(b"backup", backup_path(ctx)) + passphrases()
                           + [at(ctx, "flush-3"), held(ctx, True), go(ctx, "flush-3"), Step("wait_stderr", rb"Secret name: $", timeout=20), held(ctx, False), typed(b"fresh")])])


def asked_again(ctx, obs):
    E.exit_ok(ctx, obs[0])
    E.stderr(ctx, obs[0], WARN_MIGRATE + ASK + ASK_FILE + NOTICE + overtaken(backup_path(ctx)) + WARN_MIGRATE + ASK + moved(ctx))
    no_backup(ctx)
    questions(ctx, 2)


sc("migrate-overtaken-backup-not-held-at-the-question", setup=lambda ctx: ctx.standard_store(), expect=asked_again, tags=("identity_changes",),
   calls=lambda ctx: [operation(ctx, MIGRATE, passphrases() + while_at(ctx, "flush-3", lambda: ctx.write(ctx.path("store", "identity.txt"), b"# edited\n" + ctx.ident.file_bytes))
                                + [Step("wait_stderr", rb"(?s)looked at again.*" + re.escape(ASK) + b"$", timeout=20), held(ctx, False), typed(b"skip")], stops=("flush-3",))])


def no_backup_and_another_store(ctx, obs):
    """The backup is gone, and another command has finished a migration: both are said, and nothing more is done."""
    aside_ended(ctx)
    E.exit_fail(ctx, obs[0])
    E.stderr(ctx, obs[0], WARN_MIGRATE + ASK + ASK_FILE + NOTICE + E.err(NO_BACKUP(ctx) + PUBLISHED_NONE + ELSE_CHANGED))
    sealed_is(ctx, ctx.ident.key_line)
    questions(ctx, 1)


sc("migrate-backup-away-and-another-migration-done", setup=lambda ctx: ctx.standard_store(), expect=no_backup_and_another_store, tags=("identity_changes",),
   calls=lambda ctx: [operation(ctx, MIGRATE, passphrases() + while_at(ctx, "flush-3", lambda: (os.remove(backup_path(ctx)), aside(ctx, [b"--migrate"], [b"skip"]))),
                                stops=("flush-3",))])
sc("new-backup-away-before-the-publication", setup=setup_new,
   calls=lambda ctx: [operation(ctx, NEW, passphrases() + while_at(ctx, "flush-3", lambda: os.remove(backup_path(ctx))), stops=("flush-3",))],
   expect=lambda ctx, obs: (E.exit_fail(ctx, obs[0]), E.stderr(ctx, obs[0], WARN_NEW + ASK + ASK_FILE + NOTICE + E.err(NO_BACKUP(ctx) + PUBLISHED_NONE)),
                            E.tree_changes(ctx, obs[0], added=[rb"store", rb"store/secrets"])))


# ---------------------------------------------------------------- a link that changes all the time

class Turning:
    """recipient.txt leads now to a new file, now to identity.enclave, which are both not there, as fast as it can be changed."""

    def __init__(self, ctx):
        self.ctx, self.stop, self.thread = ctx, threading.Event(), None

    def turn(self):
        link, new = self.ctx.path("store", "recipient.txt"), self.ctx.path("home", "turning")
        while not self.stop.is_set():
            for target in (self.ctx.path("home", "new.txt"), "identity.enclave"):
                try:
                    os.symlink(target, new)
                    os.rename(new, link)
                except OSError:
                    pass

    def start(self):
        self.stop.clear()
        self.thread = threading.Thread(target=self.turn, daemon=True)
        self.thread.start()

    def end(self):
        self.stop.set()
        self.thread.join(10)
        for name in ("home/turning", "home/new.txt"):
            if os.path.lexists(self.ctx.path(name)):
                os.remove(self.ctx.path(name))


def turning_calls(ctx):
    t = Turning(ctx)
    return [call(ctx, [b"-s"], stdin=b"x\n", tools={"age-keygen": {"steps": {"recipient": {"default": {"hold": "held"}}}}}, after_exit=t.end,
                 steps=[Step("wait_hold", "held"), Step("call", t.start), Step("release", "held")]) for _ in range(40)]


def never_made(ctx, obs):
    made = [i for i, o in enumerate(obs) if b"store/identity.enclave" in o["tree"]]
    if made:
        ctx.fail("a save made an identity.enclave through recipient.txt, first in call %d" % made[0])
    if not any(o["status"] == ["exit", 0] for o in obs) or not any(o["status"] == ["exit", 1] for o in obs):
        ctx.fail("the link was never met in both of its states, so this shows nothing: %r" % [o["status"][1] for o in obs])


sc("recipient-link-that-changes-all-the-time", setup=lambda ctx: (ctx.standard_store(), ctx.clipboard(ctx.canary), os.remove(ctx.path("store", "recipient.txt")),
                                                                 os.symlink("identity.enclave", ctx.path("store", "recipient.txt"))),
   calls=turning_calls, expect=never_made, tags=("serial",))


# ---------------------------------------------------------------- an error of the system is no absence

NOT_TOLD = b"could not tell whether the store has an identity: lstat "


def told(*parts):
    return lambda ctx: NOT_TOLD + ctx.root.pb(*parts) + b": permission denied"


# A directory that cannot be searched: nothing in it can be looked at. (A save would make it searchable again first, as every version does.)
for cmd, argv in (("migrate", [b"--migrate"]), ("backup", [b"--backup", b"copy.age"]), ("restore", [b"--restore", b"copy.age"])):
    sc("store-not-searchable-%s" % cmd, setup=lambda ctx: (protected_store(ctx), os.chmod(ctx.store, 0o600)), expect=refused(told("store", "identity.txt"), 0),
       calls=lambda ctx, argv=argv: [call(ctx, argv, tty=True)])


def denied(ctx, path, **kw):
    """macOS: an access rule by which the file is there and nobody is told anything about it."""
    def rule(*how):
        subprocess.run(["/bin/chmod"] + list(how) + [path], check=True, env={}, stdin=subprocess.DEVNULL)
    return dict(kw, armed=lambda: rule("+a", "everyone deny readattr"), after_exit=lambda: rule("-N"))


def no_second_identity(where):
    """Above all, no new identity beside the one that could not be looked at."""
    def expect(ctx, obs):
        E.exit_fail(ctx, obs[0])
        E.stderr(ctx, obs[0], E.err(told("store", where)(ctx)))
        E.unchanged(ctx, obs[0])
        questions(ctx, 0)
    return expect


if E.IS_DARWIN:
    for where, full, bare_store in (("identity.txt", lambda ctx: ctx.standard_store(), lambda ctx: ctx.make_store(ctx.ident.file_bytes)),
                                    ("identity.enclave", protected_store, lambda ctx: protected_store(ctx, names=()))):
        label = where.replace(".", "-")
        for cmd in ("reveal", "save", "backup"):
            sc("%s-not-to-be-looked-at-%s" % (label, cmd), setup=lambda ctx, full=full: (full(ctx), ctx.clipboard(ctx.canary)), expect=no_second_identity(where),
               calls=lambda ctx, cmd=cmd, where=where: [each_command(ctx, cmd, **denied(ctx, ctx.path("store", where)))])
        sc("%s-not-to-be-looked-at-first-save" % label, setup=lambda ctx, bare_store=bare_store: (bare_store(ctx), ctx.clipboard(ctx.canary)), expect=no_second_identity(where),
           calls=lambda ctx, where=where: [call(ctx, [b"-s"], tty=True, **denied(ctx, ctx.path("store", where)))])
    sc("backup-place-when-the-store-cannot-be-looked-at", setup=protected_store,
       expect=refused(lambda ctx: b"the backup cannot be written there: open " + ctx.root.pb("store") + b"/: permission denied", 0),
       calls=lambda ctx: [call(ctx, [b"--backup", ctx.root.pb("store", "copy.age")], tty=True, **denied(ctx, ctx.store))])
