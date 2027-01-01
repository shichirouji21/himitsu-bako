"""C4, C5, C7 and C3 quoting through save: names, payload bytes, modes,
layout, overwrite and duplicates, recipient.txt, and the order of effects."""

import os

from . import scenario
from ..core import Call
from .. import expect as E

SECRET_RE = rb"store/secrets/secret\.[A-Za-z0-9]{8}\.age"


def save_ok(name, stored_name, value=None, *, store="existing", stdin=None, umask=0o022, env=None,
            locale=None, extra_names=(), tags=()):
    """Save into a new or an existing store; everything about the result is stated."""

    def setup(ctx):
        if store == "existing":
            ctx.standard_store(names=extra_names or (b"alpha",))
        ctx.clipboard(value(ctx) if callable(value) else (value if value is not None else ctx.canary))

    def calls(ctx):
        e = dict(env or {})
        if locale:
            e.update(locale)
        return [Call([b"-s"], stdin=stdin if stdin is not None else stored_name + b"\n", umask=umask, env=e)]

    def expect(ctx, obs):
        o = obs[0]
        if store != "existing" and E.protects(ctx):
            return E.first_save_refused(ctx, o)
        v = value(ctx) if callable(value) else (value if value is not None else ctx.canary)
        E.exit_ok(ctx, o)
        E.stdout(ctx, o, b"")
        prefix = b"" if store == "existing" else b"Creating local age identity at " + ctx.root.pb("store", "identity.txt") + b"\n"
        E.stderr(ctx, o, prefix + b"Secret name: Saved " + E.goq(stored_name) + b".\n")
        want = {n: ctx.value(n) for n in (extra_names or (b"alpha",))} if store == "existing" else {}
        want[stored_name] = v
        E.records(ctx, o, want)
        E.children(ctx, o, ["pbpaste"])
        if store == "existing":
            E.tree_changes(ctx, o, added=[SECRET_RE])
        else:
            E.tree_changes(ctx, o, added=[rb"store", rb"store/secrets", rb"store/identity.txt", rb"store/recipient.txt", SECRET_RE])
            E.new_identity_files(ctx)
        for d in (b"store", b"store/secrets"):
            E.mode(ctx, o, d, "0700")
        for f in o["tree"]:
            if f.startswith(b"store/secrets/") or (store != "existing" and f in (b"store/identity.txt", b"store/recipient.txt")):
                E.mode(ctx, o, f, "0600")

    scenario(name, setup=setup, calls=calls, expect=expect, tags=tuple(tags))


UTF8 = {"LC_ALL": "C.UTF-8" if not E.IS_DARWIN else "en_US.UTF-8"}
CLOC = {"LC_ALL": "C"}

# --- names (C4) and their quoting in messages (C3), under both locales
NAMES = [
    (b"plain", b"alpha2"),
    (b"spaces", b"  lead and trail  "),
    (b"only-space", b" "),
    (b"unicode", "日本語 の 名前".encode()),
    (b"emoji", "key \U0001F511 x".encode()),
    (b"combining", "é café".encode()),
    (b"quote-backslash", b'a"b\\c'),
    (b"controls", b"a\x01b\x1bc\x7fd"),
    (b"invalid-utf8", b"bad \xff\xfe name"),
    (b"latin1", b"caf\xe9"),
    (b"nbsp-and-format", "a b​c­d".encode()),
    (b"dash-start", b"-s"),
    (b"long", b"n" * 300),
]
for label, n in NAMES:
    for loc_label, loc in (("utf8", UTF8), ("C", CLOC)):
        save_ok("save-name-%s-%s" % (label.decode(), loc_label), n, locale=loc)

# typed-line handling: only trailing CR/LF go
for i, (typed, stored) in enumerate([(b"crlf\r\n", b"crlf"), (b"multi\r\r\n", b"multi"), (b"eof-no-newline", b"eof-no-newline"),
                                     (b"first\nsecond\n", b"first"), (b"trail-lf\n\n", b"trail-lf"),
                                     (b"cr-only\r", b"cr-only")]):
    save_ok("save-typed-line-%d" % i, stored, stdin=typed)

# --- rejected names: after the prompt, nothing saved
def rejected(name, stdin, message):
    def setup(ctx):
        ctx.standard_store(names=(b"alpha",))
        ctx.clipboard(ctx.canary)

    def expect(ctx, obs):
        o = obs[0]
        E.exit_fail(ctx, o)
        E.stderr(ctx, o, b"Secret name: " + E.err(message))
        E.unchanged(ctx, o)
        E.no_children(ctx, o)

    scenario(name, setup=setup, calls=[Call([b"-s"], stdin=stdin)], expect=expect)


rejected("save-reject-empty-line", b"\n", b"secret name must not be empty")
rejected("save-reject-eof", b"", b"secret name must not be empty")
rejected("save-reject-crlf-only", b"\r\n", b"secret name must not be empty")
rejected("save-reject-tab", b"a\tb\n", b"secret name must not contain tabs or newlines")
rejected("save-reject-inner-cr", b"a\rb\n", b"secret name must not contain tabs or newlines")
rejected("save-reject-trailing-tab", b"ab\t\n", b"secret name must not contain tabs or newlines")

# --- payload bytes (C5)
VALUES = [
    ("multiline", lambda c: c.canary + b"\nline 2\nline 3"),
    ("trailing-newlines", lambda c: c.canary + b"\n\n\n"),
    ("leading-newline", lambda c: b"\n" + c.canary),
    ("crlf", lambda c: c.canary + b"\r\nx\r\n"),
    ("nul-bytes", lambda c: c.canary + b"\x00a\x00"),
    ("invalid-utf8", lambda c: c.canary + b"\xff\xfe\x80"),
    ("one-byte", lambda c: b"x" + c.canary[:0]),
    ("one-mib", lambda c: (c.canary + b"\n") * (1024 * 1024 // (len(c.canary) + 1) + 1)),
    ("tab-in-value", lambda c: c.canary + b"\tvalue"),
]
for label, v in VALUES:
    save_ok("save-value-%s" % label, b"val-" + label.encode(), value=v)


def empty_clipboard(name, clip):
    def setup(ctx):
        ctx.standard_store(names=(b"alpha",))
        ctx.clipboard(clip)

    def expect(ctx, obs):
        o = obs[0]
        E.exit_fail(ctx, o)
        E.stderr(ctx, o, b"Secret name: " + E.err(b"clipboard is empty"))
        E.unchanged(ctx, o)
        E.children(ctx, o, ["pbpaste"])

    scenario(name, setup=setup, calls=[Call([b"-s"], stdin=b"newname\n")], expect=expect)


empty_clipboard("save-empty-clipboard", b"")
empty_clipboard("save-never-written-clipboard", None)

# --- new store under umask 000 and 077; existing store under 0277 and loose modes (C7, INV-03)
save_ok("save-new-store-umask-000", b"alpha", store="new", umask=0o000)
save_ok("save-new-store-umask-077", b"alpha", store="new", umask=0o077)
save_ok("save-existing-umask-277", b"newname", umask=0o277)


def loose_modes():
    def setup(ctx):
        ctx.standard_store(names=(b"alpha",))
        os.chmod(ctx.store, 0o755)
        os.chmod(ctx.secrets, 0o777)
        os.chmod(ctx.path("store", "recipient.txt"), 0o644)
        os.chmod(ctx.path("store", "identity.txt"), 0o640)
        ctx.clipboard(ctx.canary)

    def expect(ctx, obs):
        o = obs[0]
        E.exit_ok(ctx, o)
        E.stderr(ctx, o, b'Secret name: Saved "fresh".\n')
        E.mode(ctx, o, b"store", "0700")
        E.mode(ctx, o, b"store/secrets", "0700")
        E.mode(ctx, o, b"store/recipient.txt", "0600")
        E.mode(ctx, o, b"store/identity.txt", "0640")  # an existing identity is never touched
        E.mode(ctx, o, b"store/secrets/secret.Fixt0001.age", "0600")
        E.tree_changes(ctx, o, added=[SECRET_RE], changed=[rb"store", rb"store/secrets", rb"store/recipient.txt"])

    scenario("save-loose-modes", setup=setup, calls=[Call([b"-s"], stdin=b"fresh\n", umask=0o022)], expect=expect)


loose_modes()

# --- overwrite and duplicates (C7, C8)


def overwrite():
    def setup(ctx):
        ctx.standard_store(names=(b"alpha", b"bravo"))
        ctx.clipboard(ctx.canary + b"-new")

    def expect(ctx, obs):
        o = obs[0]
        E.exit_ok(ctx, o)
        E.stderr(ctx, o, b'Secret name: Saved "bravo".\n')
        E.tree_changes(ctx, o, changed=[rb"store/secrets/secret\.Fixt0002\.age"])
        E.records(ctx, o, {b"alpha": ctx.value(b"alpha"), b"bravo": ctx.canary + b"-new"})
        E.mode(ctx, o, b"store/secrets/secret.Fixt0002.age", "0600")

    scenario("save-overwrite", setup=setup, calls=[Call([b"-s"], stdin=b"bravo\n")], expect=expect)


overwrite()


def duplicates(name, extra_setup=None, expect_removed=(rb"store/secrets/secret\.Fixt0003\.age", rb"store/secrets/secret\.Fixt0004\.age")):
    def setup(ctx):
        ctx.make_store(ctx.ident.file_bytes)
        ctx.secret(b"alpha", ctx.value(b"alpha"), "Fixt0001")
        ctx.secret(b"dup", ctx.canary + b"-d2", "Fixt0002")
        ctx.secret(b"dup", ctx.canary + b"-d3", "Fixt0003")
        ctx.secret(b"dup", ctx.canary + b"-d4", "Fixt0004")
        if extra_setup:
            extra_setup(ctx)
        ctx.clipboard(ctx.canary + b"-new")

    def expect(ctx, obs):
        o = obs[0]
        E.exit_ok(ctx, o)
        E.stderr(ctx, o, b'Secret name: Saved "dup".\n')
        E.tree_changes(ctx, o, changed=[rb"store/secrets/secret\.Fixt0002\.age"], removed=list(expect_removed))
        E.record_at(ctx, o, "store/secrets/secret.Fixt0002.age", b"dup", ctx.canary + b"-new")

    scenario(name, setup=setup, calls=[Call([b"-s"], stdin=b"dup\n")], expect=expect)


duplicates("save-duplicates-removed")

# --- recipient.txt is output only and rewritten on every save (A3, C7)


def recipient_case(name, content, mode=0o600, status=0, message=None, link=False):
    def setup(ctx):
        ctx.standard_store(names=(b"alpha",))
        rp = ctx.path("store", "recipient.txt")
        os.remove(rp)
        if link:
            os.symlink("identity.txt", rp)
        else:
            ctx.write(rp, content(ctx) if callable(content) else content, mode)
        ctx.clipboard(ctx.canary)

    def expect(ctx, obs):
        o = obs[0]
        E.status(ctx, o, "exit", status)
        if status == 0:
            E.stderr(ctx, o, b'Secret name: Saved "newone".\n')
            # The new record is encrypted to the identity's recipient whatever the file said.
            E.records(ctx, o, {b"alpha": ctx.value(b"alpha"), b"newone": ctx.canary})
        else:
            E.stderr(ctx, o, E.err(message(ctx)))
            E.unchanged(ctx, o)

    scenario(name, setup=setup, calls=[Call([b"-s"], stdin=b"newone\n")], expect=expect)


recipient_case("save-recipient-stale", lambda ctx: ctx.other_ident.recipient + b"\n")
recipient_case("save-recipient-foreign", b"not a recipient at all\n")
recipient_case("save-recipient-unwritable", lambda ctx: ctx.ident.recipient + b"\n", mode=0o400, status=1,
               message=lambda ctx: b"failed to write age recipient: open " + ctx.root.pb("store", "recipient.txt") + b": permission denied")


def recipient_stale_rewritten():
    def setup(ctx):
        ctx.standard_store(names=(b"alpha",))
        ctx.write(ctx.path("store", "recipient.txt"), ctx.other_ident.recipient + b"\n")
        ctx.clipboard(ctx.canary)

    def expect(ctx, obs):
        o = obs[0]
        E.exit_ok(ctx, o)
        f = o["tree"][b"store/recipient.txt"]
        if f.get("sha256") != __import__("hashlib").sha256(ctx.ident.recipient + b"\n").hexdigest():
            ctx.fail("recipient.txt was not rewritten from the identity")

    scenario("save-recipient-rewritten-from-identity", setup=setup, calls=[Call([b"-s"], stdin=b"n2\n")], expect=expect)


recipient_stale_rewritten()


def recipient_link_to_identity():
    """W3 / D12: the baseline writes the recipient through the link and so
    overwrites the key; the port refuses. Baseline outcome recorded here."""

    def setup(ctx):
        ctx.standard_store(names=(b"alpha",))
        rp = ctx.path("store", "recipient.txt")
        os.remove(rp)
        os.symlink("identity.txt", rp)
        ctx.clipboard(ctx.canary)

    def expect(ctx, obs):
        o = obs[0]
        if ctx.side == "port":
            # W3 / D12: refused before anything is written; the key is untouched.
            E.exit_fail(ctx, o)
            E.stderr(ctx, o, E.err(b"recipient file " + E.goq(ctx.root.pb("store", "recipient.txt"))
                                   + b" is the identity file; remove it and save again"))
            E.unchanged(ctx, o)
            E.children(ctx, o, [])  # age-keygen -y only (the recipient); no reader
            return
        E.exit_ok(ctx, o)
        E.stderr(ctx, o, b'Secret name: Saved "newone".\n')
        import hashlib
        f = o["tree"][b"store/identity.txt"]
        if f.get("sha256") != hashlib.sha256(ctx.ident.recipient + b"\n").hexdigest():
            ctx.fail("expected the baseline to overwrite identity.txt with the recipient line, got %r" % f)

    scenario("save-recipient-link-to-identity", setup=setup, calls=[Call([b"-s"], stdin=b"newone\n")], expect=expect,
             tags=("d-row", "W3"))


recipient_link_to_identity()

# --- order of effects: directories, identity, recipient, prompt, clipboard, lookup, write (C7)


def order_identity_before_prompt():
    def setup(ctx):
        ctx.clipboard(ctx.canary)

    def expect(ctx, obs):
        o = obs[0]
        if E.protects(ctx):
            return E.first_save_refused(ctx, o)
        E.exit_fail(ctx, o)
        E.stderr(ctx, o, b"Creating local age identity at " + ctx.root.pb("store", "identity.txt") + b"\n"
                 b"Secret name: " + E.err(b"secret name must not be empty"))
        E.tree_changes(ctx, o, added=[rb"store", rb"store/secrets", rb"store/identity.txt", rb"store/recipient.txt"])
        E.no_children(ctx, o)

    scenario("save-order-identity-before-prompt", setup=setup, calls=[Call([b"-s"], stdin=b"")], expect=expect)


order_identity_before_prompt()


def order_prompt_before_reader():
    def setup(ctx):
        ctx.standard_store(names=(b"alpha",))

    def expect(ctx, obs):
        o = obs[0]
        E.exit_fail(ctx, o)
        E.stderr(ctx, o, b"Secret name: " + E.NO_READER[ctx.side])
        E.unchanged(ctx, o)

    scenario("save-order-prompt-before-reader", setup=setup, calls=[Call([b"-s"], stdin=b"x\n", subst=())], expect=expect,
             tags=("d-row", "D2"))


order_prompt_before_reader()


def unwritable_secrets_dir():
    """The baseline sets secrets/ to 0700 before writing, so an owner-unwritable
    secrets/ is made writable again."""

    def setup(ctx):
        ctx.standard_store(names=(b"alpha",))
        os.chmod(ctx.secrets, 0o500)
        ctx.clipboard(ctx.canary)

    def expect(ctx, obs):
        o = obs[0]
        E.exit_ok(ctx, o)
        E.mode(ctx, o, b"store/secrets", "0700")
        E.records(ctx, o, {b"alpha": ctx.value(b"alpha"), b"w": ctx.canary})

    scenario("save-unwritable-secrets-dir", setup=setup, calls=[Call([b"-s"], stdin=b"w\n")], expect=expect)


unwritable_secrets_dir()


def store_is_file():
    def setup(ctx):
        ctx.write(ctx.store, b"not a dir\n")
        ctx.clipboard(ctx.canary)

    def expect(ctx, obs):
        o = obs[0]
        E.exit_fail(ctx, o)
        E.stderr(ctx, o, E.err(b"could not create store directory: mkdir " + ctx.root.pb("store") + b": not a directory"))
        E.unchanged(ctx, o)

    scenario("save-store-is-file", setup=setup, calls=[Call([b"-s"], stdin=b"x\n")], expect=expect, tags=("D8",))


store_is_file()
