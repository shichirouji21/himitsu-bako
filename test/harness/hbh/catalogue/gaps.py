"""Scenarios that close gaps in the comparison: baseline messages no other
scenario reached, check order, Go-rejected argument forms, C13 lookups that
actually happen, identity variants, leftover and link records, tools that
exit without reading, records that vanish."""

import os
import re
import sys

from . import scenario
from ..core import Call
from ..runner import Step
from .. import expect as E
from .records import pick, warn

IS_LINUX = sys.platform != "darwin"
S = E.err


def p(ctx, rel):
    return ctx.root.pb(rel)


# ------------------------------------------------------------ C1: messages no scenario reached

def secrets_dir_unreadable():
    def setup(ctx):
        ctx.standard_store()
        os.chmod(ctx.store, 0)

    def expect(ctx, obs):
        o = obs[0]
        E.exit_fail(ctx, o)
        E.stderr(ctx, o, S(b"could not read secrets directory: stat " + p(ctx, "store/secrets") + b": permission denied"))
        E.unchanged(ctx, o)

    scenario("c1msg-could-not-read-secrets-directory", setup=setup, calls=[Call([b"--timeout=0", b"alpha"])], expect=expect)


secrets_dir_unreadable()


def identity_write_fails():
    def setup(ctx):
        os.makedirs(ctx.secrets)
        os.symlink("missing-dir/key.txt", ctx.path("store", "identity.txt"))
        ctx.clipboard(ctx.canary)

    def expect(ctx, obs):
        o = obs[0]
        E.exit_fail(ctx, o)
        if ctx.side == "port":
            # D6: a link that cannot be followed at identity.txt in a store without secrets is refused.
            E.stderr(ctx, o, S(b"identity file " + E.goq(p(ctx, "store/identity.txt"))
                               + b" is a symbolic link to a missing file; restore its target or remove the link"))
            E.tree_changes(ctx, o, changed=[rb"store", rb"store/secrets"])
            return
        E.stderr(ctx, o, b"Creating local age identity at " + p(ctx, "store/identity.txt") + b"\n"
                 + S(b"failed to write age identity: open " + p(ctx, "store/identity.txt") + b": no such file or directory"))

    scenario("c1msg-failed-to-write-age-identity", setup=setup, calls=[Call([b"-s"], stdin=b"x\n")], expect=expect,
             tags=("d-row", "D6"))


identity_write_fails()


def no_newline_payload(ctx):
    ctx.secret(b"", b"", "Fixt0001", raw_payload=b"no newline here")


def invalid_payload_reveal():
    def setup(ctx):
        ctx.standard_store()

    def calls(ctx):
        tools = {"fzf": {"default": {"do": "select_name", "name_hex": b"alpha".hex(), "hold": "fzf"}}}
        return [Call([b"--timeout=0"], tools=tools,
                     steps=[Step("wait_hold", "fzf"), Step("call", lambda: no_newline_payload(ctx)), Step("release", "fzf")])]

    def expect(ctx, obs):
        o = obs[0]
        E.exit_fail(ctx, o)
        E.stderr(ctx, o, S(b'secret "alpha" has invalid payload'))
        E.no_pending(ctx, o)

    scenario("c1msg-invalid-payload-reveal", setup=setup, calls=calls, expect=expect)


invalid_payload_reveal()


def invalid_payload_rename():
    def setup(ctx):
        ctx.standard_store()

    def calls(ctx):
        return [Call([b"-r"], stdin=b"", keep_stdin_open=True, tools=pick(b"alpha"),
                     steps=[Step("wait_stderr", rb"New secret name: $"), Step("call", lambda: no_newline_payload(ctx)),
                            Step("send_stdin", b"renamed\n"), Step("close_stdin")])]

    def expect(ctx, obs):
        o = obs[0]
        E.exit_fail(ctx, o)
        E.stderr(ctx, o, b"New secret name: " + S(b'secret "alpha" has invalid payload'))

    scenario("c1msg-invalid-payload-rename", setup=setup, calls=calls, expect=expect)


invalid_payload_rename()


def rename_unwritable():
    """C8 and the `failed to rename` message: rename does not set modes first."""

    def setup(ctx):
        ctx.standard_store()
        os.chmod(ctx.secrets, 0o500)

    def expect(ctx, obs):
        o = obs[0]
        E.exit_fail(ctx, o)
        # The temporary file's name differs (D8): .secret.<8>.age for the baseline, .hb-new-<16> for the port.
        tmp = rb"\.secret\.[A-Za-z0-9]{8}\.age" if ctx.side == "baseline" else rb"\.hb-new-[A-Za-z0-9]{16}"
        E.stderr_re(ctx, o, rb"New secret name: Error: failed to rename \"alpha\": open "
                    + re.escape(p(ctx, "store/secrets")) + rb"/" + tmp + rb": permission denied\n")
        E.unchanged(ctx, o)

    scenario("c1msg-failed-to-rename-unwritable-dir", setup=setup,
             calls=[Call([b"-r"], stdin=b"renamed\n", tools=pick(b"alpha"))], expect=expect, tags=("D8",))


rename_unwritable()


def read_name_fails():
    def setup(ctx):
        ctx.standard_store()
        ctx.clipboard(ctx.canary)
        os.makedirs(ctx.path("a-directory"))

    def expect(ctx, obs):
        o = obs[0]
        E.exit_fail(ctx, o)
        E.stderr(ctx, o, b"Secret name: " + S(b"failed to read secret name: read /dev/stdin: is a directory"))
        E.unchanged(ctx, o)

    scenario("c1msg-failed-to-read-secret-name", setup=setup,
             calls=lambda ctx: [Call([b"-s"], stdin_path=ctx.path("a-directory"))], expect=expect, tags=("D8",))


read_name_fails()


def vanished(name, argv, stdin, steps_for, message):
    """C8: the chosen record disappears while fzf or the prompt waits."""

    def setup(ctx):
        ctx.standard_store()

    def calls(ctx):
        return [Call(argv, stdin=stdin, keep_stdin_open=stdin is not None, tools=steps_for[0], steps=steps_for[1](ctx))]

    def expect(ctx, obs):
        o = obs[0]
        E.exit_fail(ctx, o)
        E.stderr(ctx, o, message(ctx))

    scenario(name, setup=setup, calls=calls, expect=expect)


vanished("c8-record-vanishes-while-fzf-waits", [b"--timeout=0"], None,
         ({"fzf": {"default": {"do": "select_name", "name_hex": b"alpha".hex(), "hold": "fzf"}}},
          lambda ctx: [Step("wait_hold", "fzf"), Step("call", lambda: os.remove(ctx.path("store/secrets/secret.Fixt0001.age"))),
                       Step("release", "fzf")]),
         lambda ctx: S(b'failed to decrypt "alpha": open ' + p(ctx, "store/secrets/secret.Fixt0001.age") + b": no such file or directory"))
vanished("c8-record-vanishes-while-prompt-waits", [b"-r"], b"",
         (pick(b"alpha"),
          lambda ctx: [Step("wait_stderr", rb"New secret name: $"),
                       Step("call", lambda: os.remove(ctx.path("store/secrets/secret.Fixt0001.age"))),
                       Step("send_stdin", b"renamed\n"), Step("close_stdin")]),
         lambda ctx: b"New secret name: " + S(b'failed to decrypt "alpha": open ' + p(ctx, "store/secrets/secret.Fixt0001.age")
                                               + b": no such file or directory"))

# ------------------------------------------------------------ C3: check order and Go-rejected forms

if IS_LINUX:
    REL_XDG = {"XDG_CONFIG_HOME": "rel/xdg"}
    XDG_ERR = S(b"could not resolve user config directory: path in $XDG_CONFIG_HOME is relative")
    for i, (argv, msg) in enumerate([
            ([b"--timeout=-1"], S(b"--timeout must not be negative")),  # timeout before store location
            ([b"-s", b"-d"], S(b"choose only one action")),
            ([b"-s", b"name"], XDG_ERR),  # store location before action-with-name
            ([b"-d", b"x"], XDG_ERR),
            ([b""], XDG_ERR)]):
        scenario("c3-order-store-location-%d" % i, setup=lambda ctx: None,
                 calls=[Call(argv, env=REL_XDG, base_store=False)],
                 expect=lambda ctx, obs, msg=msg: (E.exit_fail(ctx, obs[0]), E.stderr(ctx, obs[0], msg), E.unchanged(ctx, obs[0])),
                 machines=("linux",))


def ferr(line):
    return lambda ctx: E.flag_error(ctx.side, line)


for i, (argv, line) in enumerate([
        ([b"-h", b"--bogus"], b"flag provided but not defined: -bogus"),  # parse error before help
        ([b"--bogus", b"-h"], b"flag provided but not defined: -bogus"),
        ([b"-v", b"--timeout=x"], b'invalid value "x" for flag -timeout: parse error'),  # parse error before version
        ([b"-sd"], b"flag provided but not defined: -sd"),  # no bundled short flags
        ([b"-vh"], b"flag provided but not defined: -vh"),
        ([b"--sav"], b"flag provided but not defined: -sav"),  # no unique prefixes
        ([b"--vers"], b"flag provided but not defined: -vers"),
        ([b"--timeout5"], b"flag provided but not defined: -timeout5"),  # no attached values
        ([b"-t", b"5"], b"flag provided but not defined: -t"),
        ([b"-t=5"], b"flag provided but not defined: -t"),
        ([b"--timeout:5"], b"flag provided but not defined: -timeout:5"),
        ([b"-RTS"], b"flag provided but not defined: -RTS"),  # a leading -RTS
        ([b"-RTS", b"-v"], b"flag provided but not defined: -RTS"),
        ([b"--version=yes"], b'invalid boolean value "yes" for -version: parse error'),
        ([b"-s-"], b"flag provided but not defined: -s-")]):
    scenario("c3-go-rejects-%d" % i, setup=lambda ctx: None, calls=[Call(argv)],
             expect=lambda ctx, obs, line=line: (E.exit_fail(ctx, obs[0]), E.stdout(ctx, obs[0], b""),
                                                 E.stderr(ctx, obs[0], ferr(line)(ctx)), E.unchanged(ctx, obs[0])),
             note=b" ".join(argv).decode())


def identity_before_name():
    """Identity checks come before name validation."""
    for i, name in enumerate([b"", b"a\tb"]):
        def setup(ctx):
            ctx.standard_store()
            os.remove(ctx.path("store", "identity.txt"))

        scenario("c3-identity-before-name-%d" % i, setup=setup, calls=[Call([name])],
                 expect=lambda ctx, obs: (E.exit_fail(ctx, obs[0]),
                                          E.stderr(ctx, obs[0], E.no_identity(ctx.root.pb("store")) if E.protects(ctx) else
                                                   S(b"open " + p(ctx, "store/identity.txt") + b": no such file or directory"))))


identity_before_name()


def long_actions():
    def setup(ctx):
        ctx.standard_store()
        ctx.clipboard(ctx.canary)

    scenario("c3-long-save", setup=setup, calls=[Call([b"--save"], stdin=b"long\n")],
             expect=lambda ctx, obs: (E.exit_ok(ctx, obs[0]), E.stderr(ctx, obs[0], b'Secret name: Saved "long".\n'),
                                      E.records(ctx, obs[0], {b"alpha": ctx.value(b"alpha"), b"bravo": ctx.value(b"bravo"), b"long": ctx.canary})))
    scenario("c3-long-delete", setup=setup, calls=[Call([b"--delete"], tools=pick(b"bravo"))],
             expect=lambda ctx, obs: (E.exit_ok(ctx, obs[0]), E.stderr(ctx, obs[0], b'Deleted "bravo".\n'),
                                      E.tree_changes(ctx, obs[0], removed=[rb"store/secrets/secret\.Fixt0002\.age"])))
    scenario("c3-long-rename", setup=setup, calls=[Call([b"--rename"], stdin=b"carol\n", tools=pick(b"bravo"))],
             expect=lambda ctx, obs: (E.exit_ok(ctx, obs[0]), E.stderr(ctx, obs[0], b'New secret name: Renamed "bravo" to "carol".\n'),
                                      E.record_at(ctx, obs[0], "store/secrets/secret.Fixt0002.age", b"carol", ctx.value(b"bravo"))))


long_actions()

# ------------------------------------------------------------ C4: C13 lookups that actually happen


def c13_skip_on_real_lookup():
    def setup(ctx):
        ctx.standard_store()
        ctx.clipboard(ctx.canary)

    def calls(ctx):
        d = ctx.path("sub", "first")
        os.makedirs(os.path.join(d, "pbpaste"))  # a directory named like the reader
        ctx.write(os.path.join(d, "pbcopy"), b"not executable\n", mode=0o600)  # a non-executable writer
        path = os.fsencode(d) + b":" + ctx.root.pb("sub", "bin") + b":" + os.fsencode(ctx.tools.age_dir)
        return [Call([b"-s"], stdin=b"x\n", subst=("pbcopy", "pbpaste"), path_override=path),
                Call([b"--timeout=0", b"alpha"], subst=("pbcopy", "pbpaste"), path_override=path)]

    def expect(ctx, obs):
        E.exit_ok(ctx, obs[0], 0)
        E.children(ctx, obs[0], ["pbpaste"], 0)
        E.exit_ok(ctx, obs[1], 1)
        E.children(ctx, obs[1], ["pbcopy"], 1)
        E.clipboard(ctx, obs[1], ctx.value(b"alpha"), 1)

    scenario("c13-skips-dir-and-non-executable-on-lookup", setup=setup, calls=calls, expect=expect)


c13_skip_on_real_lookup()


def c13_first_hit_decides():
    """fzf through a relative entry first, and also in a later absolute entry:
    the first hit decides, so fzf is unavailable."""

    def setup(ctx):
        ctx.standard_store()

    def calls(ctx):
        from ..sandbox import install_substitutes
        install_substitutes(ctx.root, ctx.tools, names=("fzf",), bindir=ctx.path("cwd", "relbin"))
        path = b"relbin:" + ctx.root.pb("sub", "bin") + b":" + os.fsencode(ctx.tools.age_dir)
        return [Call([b"--timeout=0"], subst=("pbcopy", "pbpaste", "fzf"), path_override=path)]

    def expect(ctx, obs):
        o = obs[0]
        E.exit_fail(ctx, o)
        E.stderr(ctx, o, E.FZF_MISSING)
        E.no_children(ctx, o)

    scenario("c13-relative-first-hit-decides-fzf", setup=setup, calls=calls, expect=expect)


c13_first_hit_decides()

# ------------------------------------------------------------ C5: identity variants


def second_key_record():
    """Only the first key counts: a record encrypted to the second key is unreadable."""

    def setup(ctx):
        ctx.make_store(ctx.ident.key_line + b"\n" + ctx.other_ident.key_line + b"\n")
        ctx.secret(b"alpha", ctx.value(b"alpha"), "Fixt0001")
        ctx.secret(b"second", ctx.value(b"second"), "Fixt0002", ident=ctx.other_ident)

    scenario("c11-second-key-record-name", setup=setup, calls=[Call([b"--timeout=0", b"second"])],
             expect=lambda ctx, obs: (E.exit_fail(ctx, obs[0]), E.stderr(ctx, obs[0], S(b'secret "second" was not found')),
                                      E.unchanged(ctx, obs[0])))
    scenario("c11-second-key-record-fzf", setup=setup, calls=[Call([b"--timeout=0"], tools=pick(b"alpha"))],
             expect=lambda ctx, obs: (E.exit_ok(ctx, obs[0]), E.stderr(ctx, obs[0], warn(ctx, "store/secrets/secret.Fixt0002.age")),
                                      E.clipboard(ctx, obs[0], ctx.value(b"alpha"))))


second_key_record()


def wrong_identity_delete_rename():
    for cmd, argv, stdin in (("delete", [b"-d"], b""), ("rename", [b"-r"], b"x\n")):
        def setup(ctx):
            ctx.standard_store()
            ctx.write(ctx.path("store", "identity.txt"), ctx.other_ident.file_bytes)

        def expect(ctx, obs):
            o = obs[0]
            E.exit_fail(ctx, o)
            E.stderr(ctx, o, warn(ctx, "store/secrets/secret.Fixt0001.age") + warn(ctx, "store/secrets/secret.Fixt0002.age")
                     + S(b"no readable secrets found"))
            E.unchanged(ctx, o)
            E.no_children(ctx, o)

        scenario("c11-wrong-identity-" + cmd, setup=setup, calls=[Call(argv, stdin=stdin)], expect=expect)


wrong_identity_delete_rename()

# ------------------------------------------------------------ C6: leftover and link records


def leftover_and_link_store(ctx):
    ctx.make_store(ctx.ident.file_bytes)
    os.makedirs(ctx.path("elsewhere", "secrets"), exist_ok=True)
    ctx.secret(b"dup", ctx.canary + b"-left", ".secret.Left0001.age")
    ctx.secret(b"dup", ctx.canary + b"-fixt", "Fixt0001")
    target = ctx.secret(b"linked", ctx.value(b"linked"), "secret.Real0001.age", store=ctx.path("elsewhere"))
    os.symlink(target, ctx.path("store", "secrets", "secret.Link0001.age"))
    ctx.clipboard(ctx.canary + b"-new")


def c6_cases():
    scenario("c8-save-rewrites-leftover-and-removes-duplicate", setup=leftover_and_link_store,
             calls=[Call([b"-s"], stdin=b"dup\n")],
             expect=lambda ctx, obs: (E.exit_ok(ctx, obs[0]),
                                      E.tree_changes(ctx, obs[0], changed=[rb"store/secrets/\.secret\.Left0001\.age"],
                                                     removed=[rb"store/secrets/secret\.Fixt0001\.age"]),
                                      E.record_at(ctx, obs[0], "store/secrets/.secret.Left0001.age", b"dup", ctx.canary + b"-new")))
    scenario("c8-delete-link-record-removes-link-only", setup=leftover_and_link_store,
             calls=[Call([b"-d"], tools=pick(b"linked"))],
             expect=lambda ctx, obs: (E.exit_ok(ctx, obs[0]), E.stderr(ctx, obs[0], b'Deleted "linked".\n'),
                                      E.tree_changes(ctx, obs[0], removed=[rb"store/secrets/secret\.Link0001\.age"])))
    scenario("c8-rename-link-record-replaces-link", setup=leftover_and_link_store,
             calls=[Call([b"-r"], stdin=b"relinked\n", tools=pick(b"linked"))],
             expect=lambda ctx, obs: (E.exit_ok(ctx, obs[0]),
                                      E.tree_changes(ctx, obs[0], changed=[rb"store/secrets/secret\.Link0001\.age"]),
                                      _is_regular(ctx, obs[0], b"store/secrets/secret.Link0001.age"),
                                      E.record_at(ctx, obs[0], "store/secrets/secret.Link0001.age", b"relinked", ctx.value(b"linked"))))
    scenario("c8-delete-leftover-record", setup=leftover_and_link_store,
             calls=[Call([b"-d"], tools={"fzf": {"default": {"do": "select_index", "index": 0}}})],
             expect=lambda ctx, obs: (E.exit_ok(ctx, obs[0]), E.stderr(ctx, obs[0], b'Deleted "dup".\n'),
                                      E.tree_changes(ctx, obs[0], removed=[rb"store/secrets/\.secret\.Left0001\.age"])))
    scenario("c8-rename-leftover-record", setup=leftover_and_link_store,
             calls=[Call([b"-r"], stdin=b"fresh\n", tools={"fzf": {"default": {"do": "select_index", "index": 0}}})],
             expect=lambda ctx, obs: (E.exit_ok(ctx, obs[0]),
                                      E.tree_changes(ctx, obs[0], changed=[rb"store/secrets/\.secret\.Left0001\.age"]),
                                      E.record_at(ctx, obs[0], "store/secrets/.secret.Left0001.age", b"fresh", ctx.canary + b"-left")))


def _is_regular(ctx, o, rel):
    f = o["tree"].get(rel)
    if not f or f["kind"] != "file":
        ctx.fail("%r is %r, expected a regular file" % (rel, f))


c6_cases()

# ------------------------------------------------------------ C7: tools that exit without reading their input


def unread_writer(name, code, value_len):
    def setup(ctx):
        ctx.make_store(ctx.ident.file_bytes)
        ctx.secret(b"big", ctx.canary * (value_len // len(ctx.canary) + 1), "Fixt0001")

    def expect(ctx, obs):
        o = obs[0]
        E.status(ctx, o, "exit", 0 if code == 0 else 1)
        E.stderr(ctx, o, b"" if code == 0 else S(b"exit status %d" % code))
        E.clipboard(ctx, o, None)
        E.no_pending(ctx, o)

    scenario(name, setup=setup,
             calls=[Call([b"--timeout=0", b"big"], tools={"pbcopy": {"default": {"do": "exit_unread", "code": code}}})],
             expect=expect)


unread_writer("c10-writer-exits-0-unread-1mib", 0, 1024 * 1024)
unread_writer("c10-writer-exits-3-unread-1mib", 3, 1024 * 1024)


def unread_fzf():
    n = 120

    def setup(ctx):
        ctx.make_store(ctx.ident.file_bytes)
        for i in range(n):
            nm = b"long-name-%03d-" % i + b"x" * 600
            ctx.secret(nm, ctx.value(b"%d" % i), "L%07d" % i)

    def calls(ctx):
        nm = b"long-name-007-" + b"x" * 600
        line = nm + b"\t" + ctx.root.pb("store/secrets/secret.L0000007.age") + b"\n"
        return [Call([b"--timeout=0"], tools={"fzf": {"default": {"do": "raw_unread", "hex": line.hex()}}})]

    def expect(ctx, obs):
        o = obs[0]
        E.exit_ok(ctx, o)
        E.clipboard(ctx, o, ctx.value(b"7"))

    scenario("c9-fzf-answers-without-reading-large-list", setup=setup, calls=calls, expect=expect)


unread_fzf()
