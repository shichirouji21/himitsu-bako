"""C11, D4, D6, A2: identity problems on every command and identity-file
variants. The cause after "contains an invalid age identity:" may differ (D8);
everything before it is the baseline's text."""

import os
import re

from . import scenario
from ..core import Call
from .. import expect as E
from .. import fixtures

PLUGIN_SUBST = ("pbcopy", "pbpaste", "fzf", "age-plugin-pq", "age-plugin-tag", "age-plugin-tagpq",
                "age-plugin-batchpass", "age-plugin-yubikey", "age-plugin-foo")

COMMANDS = {
    "name": ([b"--timeout=0", b"alpha"], b""),
    "fzf": ([b"--timeout=0"], b""),
    "delete": ([b"-d"], b""),
    "rename": ([b"-r"], b"renamed\n"),
}


def ident_path(ctx):
    return ctx.root.pb("store", "identity.txt")


def problem(label, make, message, save_message=None, save_creates=False):
    """`make(ctx)` breaks the identity of a store holding alpha and bravo."""
    for cmd, (argv, stdin) in COMMANDS.items():
        def setup(ctx, make=make):
            ctx.standard_store()
            make(ctx)

        def expect(ctx, obs, message=message):
            o = obs[0]
            E.exit_fail(ctx, o)
            m = message(ctx)
            if isinstance(m, re.Pattern):
                E.stderr_re(ctx, o, m.pattern)
            else:
                E.stderr(ctx, o, m)
            E.unchanged(ctx, o)
            E.no_children(ctx, o)

        scenario("identity-%s-%s" % (label, cmd), setup=setup,
                 calls=[Call(argv, stdin=stdin, subst=PLUGIN_SUBST, tools={"fzf": {"default": {"do": "select_index"}}})],
                 expect=expect, tags=("D8",) if label == "invalid" else ())

    def setup_s(ctx, make=make):
        ctx.standard_store()
        make(ctx)
        ctx.clipboard(ctx.canary)

    def expect_s(ctx, obs):
        o = obs[0]
        if save_creates:
            return save_creates(ctx, o)
        E.exit_fail(ctx, o)
        m = (save_message or message)(ctx)
        if isinstance(m, re.Pattern):
            E.stderr_re(ctx, o, m.pattern)
        else:
            E.stderr(ctx, o, m)
        E.unchanged(ctx, o)
        E.no_children(ctx, o)

    scenario("identity-%s-save" % label, setup=setup_s, calls=[Call([b"-s"], stdin=b"newname\n", subst=PLUGIN_SUBST)],
             expect=expect_s, tags=("D4",) if label == "missing" else ())


def invalid_re(ctx):
    return re.compile(re.escape(b"Error: identity file " + E.goq(ident_path(ctx)) + b" contains an invalid age identity: ") + rb".+\n")


def missing_save(ctx, o):
    """D4: the baseline makes a new identity although secrets exist (the
    old ones become unreadable); the port refuses."""
    if ctx.side == "port":
        E.exit_fail(ctx, o)
        E.stderr(ctx, o, E.no_identity(ctx.root.pb("store")) if E.protects(ctx) else
                 E.err(b"identity file " + E.goq(ident_path(ctx)) + b" is missing but the store contains secrets; "
                               b"restore the identity file, or move the old secret files away to start a new store"))
        E.unchanged(ctx, o)
        E.children(ctx, o, [], ignore=())  # refused before any tool starts
        return
    E.exit_ok(ctx, o)
    E.stderr(ctx, o, b"Creating local age identity at " + ident_path(ctx) + b"\nSecret name: Saved \"newname\".\n")
    E.tree_changes(ctx, o, added=[rb"store/identity\.txt", rb"store/secrets/secret\.[A-Za-z0-9]{8}\.age"],
                   changed=[rb"store/recipient\.txt"])


problem("missing", lambda ctx: os.remove(ctx.path("store", "identity.txt")),
        lambda ctx: E.no_identity(ctx.root.pb("store")) if E.protects(ctx) else E.err(b"open " + ident_path(ctx) + b": no such file or directory"),
        save_creates=missing_save)
problem("empty", lambda ctx: ctx.write(ctx.path("store", "identity.txt"), b""),
        lambda ctx: E.err(b"identity file " + E.goq(ident_path(ctx)) + b" does not contain an age identity"))
problem("comments-only", lambda ctx: ctx.write(ctx.path("store", "identity.txt"), b"# created: x\n\n   \n# public key: y\n"),
        lambda ctx: E.err(b"identity file " + E.goq(ident_path(ctx)) + b" does not contain an age identity"))
problem("invalid", lambda ctx: ctx.write(ctx.path("store", "identity.txt"), b"not-a-key\n"), invalid_re)
problem("unreadable", lambda ctx: os.chmod(ctx.path("store", "identity.txt"), 0),
        lambda ctx: E.err(b"open " + ident_path(ctx) + b": permission denied"))
problem("directory", lambda ctx: (os.remove(ctx.path("store", "identity.txt")), os.mkdir(ctx.path("store", "identity.txt"))),
        lambda ctx: E.err(b"read " + ident_path(ctx) + b": is a directory"), )


def wrong_case_key(ctx):
    ctx.write(ctx.path("store", "identity.txt"), ctx.ident.key_line.lower() + b"\n")


def damaged_checksum(ctx):
    k = bytearray(ctx.ident.key_line)
    k[-1] = ord("Q") if k[-1] != ord("Q") else ord("P")
    ctx.write(ctx.path("store", "identity.txt"), bytes(k) + b"\n")


def plugin_line(ctx):
    ctx.write(ctx.path("store", "identity.txt"),
              b"AGE-PLUGIN-FOO-1QYQSZQGPQYQSZQGPQYQSZQGPQYQSZQGPQYQSZQGPQYQSZQGPQYQS3PGXNK\n" + ctx.ident.key_line + b"\n")


def pq_line(ctx):
    key = fixtures.pq_key_line(ctx.tools)
    ctx.write(ctx.path("store", "identity.txt"), key + b"\n" + ctx.ident.key_line + b"\n")


problem("wrong-case", wrong_case_key, invalid_re)
problem("damaged-checksum", damaged_checksum, invalid_re)
problem("plugin-line-first", plugin_line, invalid_re)
problem("pq-line-first", pq_line, invalid_re)


# --- variants that work: the first non-empty, non-# line, trimmed, is the key
def variant(label, content):
    for cmd in ("name", "save"):
        def setup(ctx, content=content):
            ctx.standard_store()
            ctx.write(ctx.path("store", "identity.txt"), content(ctx))
            ctx.clipboard(ctx.canary)

        def expect(ctx, obs, cmd=cmd):
            o = obs[0]
            E.exit_ok(ctx, o)
            if cmd == "name":
                E.clipboard(ctx, o, ctx.value(b"alpha"))
                E.unchanged(ctx, o)
            else:
                E.stderr(ctx, o, b'Secret name: Saved "newname".\n')
                E.records(ctx, o, {b"alpha": ctx.value(b"alpha"), b"bravo": ctx.value(b"bravo"), b"newname": ctx.canary})
                E.tree_changes(ctx, o, added=[rb"store/secrets/secret\.[A-Za-z0-9]{8}\.age"])
            for c in o["children"]:
                if c["tool"].startswith("age-plugin-"):
                    ctx.fail("a plugin ran: %r" % c)

        argv, stdin = ([b"--timeout=0", b"alpha"], b"") if cmd == "name" else ([b"-s"], b"newname\n")
        scenario("identity-variant-%s-%s" % (label, cmd), setup=setup, calls=[Call(argv, stdin=stdin, subst=PLUGIN_SUBST)],
                 expect=expect)


K = lambda ctx: ctx.ident.key_line  # noqa: E731
variant("age-keygen-comments", lambda ctx: b"# created: 2026-12-15T00:00:00Z\n# public key: " + ctx.ident.recipient + b"\n" + K(ctx) + b"\n")
variant("crlf", lambda ctx: K(ctx) + b"\r\n")
variant("surrounding-space", lambda ctx: b"\n \t" + K(ctx) + b" \t\n\n")
variant("no-final-newline", lambda ctx: K(ctx))
variant("text-after-key", lambda ctx: K(ctx) + b"\nthis line is junk\n")
variant("second-key-after", lambda ctx: K(ctx) + b"\n" + ctx.other_ident.key_line + b"\n")
variant("plugin-line-after", lambda ctx: K(ctx) + b"\nAGE-PLUGIN-FOO-1QYQSZQGPQYQSZQGPQYQSZQGPQYQSZQGPQYQSZQGPQYQSZQGPQYQS3PGXNK\n")
variant("comment-with-hash-indent", lambda ctx: b"   # indented comment\n" + K(ctx) + b"\n")


# --- a wrong but valid identity
def wrong_identity(cmd, argv, stdin, expect_fn):
    def setup(ctx):
        ctx.standard_store()
        ctx.write(ctx.path("store", "identity.txt"), ctx.other_ident.file_bytes)
        ctx.clipboard(ctx.canary)

    scenario("identity-wrong-%s" % cmd, setup=setup, calls=[Call(argv, stdin=stdin)], expect=expect_fn)


def _w_name(ctx, obs):
    o = obs[0]
    E.exit_fail(ctx, o)
    E.stderr(ctx, o, E.err(b'secret "alpha" was not found'))
    E.unchanged(ctx, o)


def _w_fzf(ctx, obs):
    o = obs[0]
    E.exit_fail(ctx, o)
    w = b"".join(b"Warning: skipping unreadable secret file " + E.goq(ctx.root.pb("store/secrets/secret.Fixt%04d.age" % i)) + b"\n"
                 for i in (1, 2))
    E.stderr(ctx, o, w + E.err(b"no readable secrets found"))
    E.unchanged(ctx, o)


def _w_save(ctx, obs):
    o = obs[0]
    E.exit_ok(ctx, o)
    E.stderr(ctx, o, b'Secret name: Saved "alpha".\n')
    # No match is readable, so a new file appears; recipient.txt follows the wrong identity.
    E.tree_changes(ctx, o, added=[rb"store/secrets/secret\.[A-Za-z0-9]{8}\.age"], changed=[rb"store/recipient\.txt"])


wrong_identity("name", [b"--timeout=0", b"alpha"], b"", _w_name)
wrong_identity("fzf", [b"--timeout=0"], b"", _w_fzf)
wrong_identity("save", [b"-s"], b"alpha\n", _w_save)


# --- D6: a dangling identity link in a store without secrets
def dangling_identity_link():
    def setup(ctx):
        os.makedirs(ctx.secrets)
        os.symlink("elsewhere/key.txt", ctx.path("store", "identity.txt"))
        os.makedirs(ctx.path("store", "elsewhere"))
        ctx.clipboard(ctx.canary)

    def expect(ctx, obs):
        o = obs[0]
        if ctx.side == "port":
            # D6: refused, and the link is left alone (the directory step has run).
            E.exit_fail(ctx, o)
            E.stderr(ctx, o, E.err(b"identity file " + E.goq(ctx.root.pb("store", "identity.txt"))
                                   + b" is a symbolic link to a missing file; restore its target or remove the link"))
            E.tree_changes(ctx, o, changed=[rb"store", rb"store/secrets"])
            E.children(ctx, o, [], ignore=())
            return
        # The baseline writes the new key through the link.
        E.exit_ok(ctx, o)
        E.tree_changes(ctx, o, added=[rb"store/elsewhere/key\.txt", rb"store/recipient\.txt",
                                      rb"store/secrets/secret\.[A-Za-z0-9]{8}\.age"],
                       changed=[rb"store", rb"store/secrets"])

    scenario("d6-dangling-identity-link-save", setup=setup, calls=[Call([b"-s"], stdin=b"x\n")], expect=expect,
             tags=("d-row", "D6"))


dangling_identity_link()


def recipient_written_on_existing_identity():
    """C7: a first save into a store with an identity but no recipient.txt."""

    def setup(ctx):
        ctx.make_store(ctx.ident.file_bytes, recipient=False)
        ctx.clipboard(ctx.canary)

    def expect(ctx, obs):
        o = obs[0]
        E.exit_ok(ctx, o)
        E.stderr(ctx, o, b'Secret name: Saved "x".\n')
        E.tree_changes(ctx, o, added=[rb"store/recipient\.txt", rb"store/secrets/secret\.[A-Za-z0-9]{8}\.age"])
        E.mode(ctx, o, b"store/recipient.txt", "0600")

    scenario("save-existing-identity-no-recipient", setup=setup, calls=[Call([b"-s"], stdin=b"x\n")], expect=expect)


recipient_written_on_existing_identity()


# ------------------------------------------------------------ C11's trim is Go's strings.TrimSpace
# Unicode white space by rune at both ends; a byte that does not begin a valid
# rune is not white space (and makes the key line "mixed case" for age).

variant("unicode-space-around", lambda ctx: b"\xc2\xa0" + K(ctx) + b"\xe2\x80\x83\n")
variant("nbsp-only-first-line", lambda ctx: b"\xc2\xa0\n" + K(ctx) + b"\n")
variant("ideographic-space-and-nel", lambda ctx: b"\xe3\x80\x80" + K(ctx) + b"\xc2\x85\n")


def mixed_case(ctx):
    return E.err(b"identity file " + E.goq(ident_path(ctx)) + b" contains an invalid age identity: malformed secret key: mixed case")


problem("invalid-byte-a0-before", lambda ctx: ctx.write(ctx.path("store", "identity.txt"), b"\xa0" + K(ctx) + b"\n"), mixed_case)
problem("invalid-byte-85-after", lambda ctx: ctx.write(ctx.path("store", "identity.txt"), K(ctx) + b"\x85\n"), mixed_case)
problem("zero-width-space-before", lambda ctx: ctx.write(ctx.path("store", "identity.txt"), b"\xe2\x80\x8b" + K(ctx) + b"\n"),
        invalid_re)
