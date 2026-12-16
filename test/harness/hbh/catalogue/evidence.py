"""Evidence the cp-store review found missing (Lead #30, EV-2 to EV-7):
a tool failure on one record among readable ones (A5); the commit's rename
failing (E5); D4 with a dangling link; D5 for rename; D16 with three files
of one name; D11 with a directory in argv[0]; D15 with TMPDIR equal to the
runtime directory and with an empty secret; the branches of Go's %q (C3)."""

import os
import re

from . import scenario
from ..core import Call
from ..runner import Step
from .. import expect as E

PORT = ("port",)


def pick(name):
    return {"fzf": {"default": {"do": "select_name", "name_hex": name.hex()}}}


def temps(o):
    return [p for p in o["tree"] if os.path.basename(p).startswith(b".hb-")]


# ------------------------------------------------------------ EV-2: one record's tool failure

def store_abc(ctx):
    ctx.standard_store(names=(b"alpha", b"bravo", b"charlie"))
    ctx.clipboard(ctx.canary + b"-new")


for label, argv, stdin, tools, prefix, kids in (
        ("name", [b"--timeout=0", b"alpha"], b"", {}, b"", []),
        ("fzf", [b"--timeout=0"], b"", pick(b"alpha"), b"", []),
        ("delete", [b"-d"], b"", pick(b"alpha"), b"", []),
        ("rename", [b"-r"], b"gamma\n", pick(b"alpha"), b"", []),
        ("save", [b"-s"], b"delta\n", {}, b"Secret name: ", ["pbpaste"])):
    def expect(ctx, obs, prefix=prefix, kids=kids):
        o = obs[0]
        E.exit_fail(ctx, o)
        E.stderr(ctx, o, prefix + E.err(b"age failed: exit status 2"))
        E.unchanged(ctx, o)
        E.children(ctx, o, kids)
        E.clipboard_writes(ctx, o, [])

    # Discovery decrypts three records; its second decrypt (whichever record) fails.
    scenario("a5-one-record-tool-failure-" + label, setup=store_abc,
             calls=[Call(argv, stdin=stdin,
                         tools=dict(tools, age={"steps": {"decrypt": {"calls": {"2": {"do": "exit", "code": 2}}}}}))],
             expect=expect, sides=PORT, tags=("A5", "EV-2"))


# ------------------------------------------------------------ EV-3: the commit's rename fails

def commit_rename_fails(command):
    """While the verification is held, the harness replaces the target with a
    directory: the rename onto it fails, the temporary file goes, and nothing
    else changes."""
    def setup(ctx):
        ctx.standard_store()
        ctx.clipboard(ctx.canary + b"-new")

    def calls(ctx):
        target = ctx.path("store", "secrets", "secret.Fixt0001.age")

        def replace():
            os.remove(target)
            os.mkdir(target)

        tools = {"age": {"steps": {"verify": {"default": {"hold": "verify"}}}}}
        argv, stdin = ([b"-s"], b"alpha\n") if command == "save" else ([b"-r"], b"gamma\n")
        if command == "rename":
            tools.update(pick(b"alpha"))
        return [Call(argv, stdin=stdin, tools=tools,
                     steps=[Step("wait_hold", "verify", timeout=20), Step("call", replace), Step("release", "verify")])]

    def expect(ctx, obs):
        o = obs[0]
        E.exit_fail(ctx, o)
        secrets = re.escape(ctx.root.pb("store", "secrets"))
        cause = (rb"rename " + secrets + rb"/\.hb-new-[A-Za-z0-9]{16} " + secrets
                 + rb"/secret\.Fixt0001\.age: (is a directory|file exists|directory not empty)\n")
        if command == "save":
            E.stderr_re(ctx, o, rb"Secret\ name:\ Error: " + cause)
        else:
            E.stderr_re(ctx, o, rb'New\ secret\ name:\ Error: failed to rename "alpha": ' + cause)
        if temps(o):
            ctx.fail("temporary files left: %r" % temps(o))
        E.tree_changes(ctx, o, changed=[rb"store/secrets/secret\.Fixt0001\.age"])
        E.records(ctx, o, {b"bravo": ctx.value(b"bravo")}, unreadable=1)
        E.no_pending(ctx, o)

    scenario("e5-%s-commit-rename-fails" % command, setup=setup, calls=calls, expect=expect, sides=PORT,
             tags=("E5", "EV-3"))


commit_rename_fails("save")
commit_rename_fails("rename")


# ------------------------------------------------------------ EV-4: D4 with a dangling link

def d4_dangling_with_secrets():
    """identity.txt is a link to a missing file while secrets exist: D4 (a
    dangling link counts as missing): the port refuses and writes nothing;
    the baseline writes a new key through the link."""
    def setup(ctx):
        ctx.standard_store()
        os.remove(ctx.path("store", "identity.txt"))
        os.symlink("nowhere.txt", ctx.path("store", "identity.txt"))
        ctx.clipboard(ctx.canary + b"-new")

    def expect(ctx, obs):
        o = obs[0]
        ip = ctx.root.pb("store", "identity.txt")
        if ctx.side == "port":
            E.exit_fail(ctx, o)
            E.stdout(ctx, o, b"")
            E.stderr(ctx, o, E.err(b"identity file " + E.goq(ip) + b" is missing but the store contains secrets; "
                                   b"restore the identity file, or move the old secret files away to start a new store"))
            E.unchanged(ctx, o)
            E.children(ctx, o, [], ignore=())
            E.clipboard_writes(ctx, o, [])
            return
        E.exit_ok(ctx, o)
        E.stderr(ctx, o, b"Creating local age identity at " + ip + b"\nSecret name: Saved \"gamma\".\n")
        E.tree_changes(ctx, o, added=[rb"store/nowhere\.txt", rb"store/secrets/secret\.[A-Za-z0-9]{8}\.age"],
                       changed=[rb"store/recipient\.txt"])

    scenario("d4-dangling-identity-link-with-secrets", setup=setup, calls=[Call([b"-s"], stdin=b"gamma\n")],
             expect=expect, tags=("d-row", "D4", "EV-4"))


d4_dangling_with_secrets()


# ------------------------------------------------------------ EV-5: D5 for rename; D16 with three files

def d5_rename_never_offered():
    """fzf prints a path that was never offered (a ciphertext not named
    *.age): the baseline renames that file; the port refuses (D5)."""
    def setup(ctx):
        ctx.standard_store()
        ctx.secret(b"stray", ctx.value(b"stray"), "secret.Stray001.txt")

    def calls(ctx):
        line = b"alpha\t" + ctx.root.pb("store", "secrets", "secret.Stray001.txt") + b"\n"
        return [Call([b"-r"], stdin=b"gamma\n", tools={"fzf": {"default": {"do": "raw", "hex": line.hex()}}})]

    def expect(ctx, obs):
        o = obs[0]
        if ctx.side == "port":
            E.exit_fail(ctx, o)
            E.stdout(ctx, o, b"")
            E.stderr(ctx, o, E.err(b"invalid secret selection"))
            E.unchanged(ctx, o)
            E.children(ctx, o, ["fzf"])
            return
        E.exit_ok(ctx, o)
        E.stderr(ctx, o, b'New secret name: Renamed "alpha" to "gamma".\n')
        E.tree_changes(ctx, o, changed=[rb"store/secrets/secret\.Stray001\.txt"])

    scenario("d5-rename-never-offered-path", setup=setup, calls=calls, expect=expect, tags=("d-row", "D5", "EV-5"))


d5_rename_never_offered()


def d16_three_files():
    """Three records named dup: the save rewrites the lowest path and removes
    the other two, each after its second look (C8, D16)."""
    def setup(ctx):
        ctx.make_store(ctx.ident.file_bytes)
        for i in (1, 2, 3):
            ctx.secret(b"dup", ctx.canary + b"-%d" % i, "Fixt000%d" % i)
        ctx.clipboard(ctx.canary + b"-new")

    def expect(ctx, obs):
        o = obs[0]
        E.exit_ok(ctx, o)
        E.stderr(ctx, o, b'Secret name: Saved "dup".\n')
        E.records(ctx, o, {b"dup": ctx.canary + b"-new"})
        E.tree_changes(ctx, o, changed=[rb"store/secrets/secret\.Fixt0001\.age"],
                       removed=[rb"store/secrets/secret\.Fixt0002\.age", rb"store/secrets/secret\.Fixt0003\.age"])

    scenario("d16-three-files-one-name", setup=setup, calls=[Call([b"-s"], stdin=b"dup\n")], expect=expect,
             tags=("C8", "D16", "EV-5"))


d16_three_files()


# ------------------------------------------------------------ EV-6: D11 and D15 edges

def d11_argv0_with_directory():
    def expect(ctx, obs):
        o = obs[0]
        E.exit_ok(ctx, o)
        E.stdout(ctx, o, b"")
        # D11: the port shows the base name where the baseline shows argv[0].
        prog = b"/opt/hb/bin/himitsu-bako" if ctx.side == "baseline" else b"himitsu-bako"
        E.stderr(ctx, o, E.usage(ctx.side, prog))

    scenario("d11-argv0-with-directory", calls=[Call([b"-h"], argv0=b"/opt/hb/bin/himitsu-bako")], expect=expect,
             tags=("d-row", "D11", "EV-6"))


d11_argv0_with_directory()


def d15_edge(label, env, value):
    """wl-copy's environment: no difference from the command's own."""
    def setup(ctx):
        ctx.make_store(ctx.ident.file_bytes)
        ctx.secret(b"alpha", value(ctx), "Fixt0001")

    def expect(ctx, obs):
        o = obs[0]
        E.exit_ok(ctx, o)
        w = [c for c in o["children"] if c["tool"] == "wl-copy"]
        if len(w) != 1 or w[0]["env_delta"] != []:
            ctx.fail("wl-copy environment %r, expected no difference" % [c["env_delta"] for c in w])
        E.clipboard_writes(ctx, o, [value(ctx)])

    scenario("e10-d15-" + label, setup=setup,
             calls=lambda ctx: [Call([b"--timeout=0", b"alpha"], subst=("wl-copy", "wl-paste", "age", "age-keygen"),
                                     env=env(ctx))],
             expect=expect, tags=("E10", "D15", "EV-6"))


# TMPDIR already is the runtime directory: the override changes nothing.
d15_edge("tmpdir-is-runtime-dir", lambda ctx: {"TMPDIR": ctx.path("run")}, lambda ctx: ctx.value(b"alpha"))
# An empty secret gets no override.
d15_edge("empty-secret", lambda ctx: {}, lambda ctx: b"")


# ------------------------------------------------------------ EV-7: Go's %q branches (C3)

QUOTED = [
    ("bell", b"bell\x07"), ("backspace", b"bs\x08"), ("formfeed", b"ff\x0c"), ("vtab", b"vt\x0b"),
    ("nul", b"nul\x00x"), ("del", b"del\x7f"),
    ("tag-above-ffff", b"tag\xf3\xa0\x80\x81"),  # U+E0001 (Cf): not printable, \U000e0001
    ("private-above-ffff", b"pua\xf3\xb0\x80\x80"),  # U+F0000 (Co)
    ("invalid-four-byte", b"bad\xf4\x90\x80\x80"),  # above U+10FFFF
    ("overlong-four-byte", b"ovl\xf0\x80\x80\x80"),
    ("printable-above-ffff", b"emoji\xf0\x9f\x98\x80"),  # U+1F600: printable, kept
]

for label, name in QUOTED:
    def setup(ctx, name=name):
        ctx.make_store(ctx.ident.file_bytes)
        ctx.secret(name, ctx.value(b"q"), "Fixt0001")
        ctx.secret(b"other", ctx.value(b"other"), "Fixt0002")

    def expect(ctx, obs, name=name):
        o = obs[0]
        E.exit_ok(ctx, o)
        E.stderr(ctx, o, b"Deleted " + E.goq(name) + b".\n")
        E.tree_changes(ctx, o, removed=[rb"store/secrets/secret\.Fixt0001\.age"])

    scenario("c3-quote-%s" % label, setup=setup, calls=[Call([b"-d"], tools=pick(name))], expect=expect,
             tags=("C3", "EV-7"))
