"""C8, C9, C14 and D5: discovery, unreadable records, fzf flows, delete,
rename and freshness. The fzf substitute selects by name unless stated."""

import os

from . import scenario
from ..core import Call
from ..runner import Step
from .. import expect as E
from .. import fixtures

FZF_ARGS = lambda prompt: ["--delimiter=\t", "--with-nth=1", "--no-multi", "--prompt=" + prompt]  # noqa: E731


def pick(name: bytes):
    return {"fzf": {"default": {"do": "select_name", "name_hex": name.hex()}}}


def warn(ctx, rel):
    return b"Warning: skipping unreadable secret file " + E.goq(ctx.root.pb(rel)) + b"\n"


def kids(o):
    """The children other than age and age-keygen, in start order: in the
    port, age runs as recorded children (E7 (2)); the baseline has none."""
    return [c for c in o["children"] if c["tool"] not in ("age", "age-keygen")]


def fzf_lines(ctx, entries):
    """fzf input: name TAB path, sorted bytewise by name."""
    return [(n + b"\t" + ctx.root.pb("store", "secrets", f)).hex() for n, f in sorted(entries)]


# ------------------------------------------------------------ reveal flows


def reveal_fzf_basic():
    def setup(ctx):
        ctx.make_store(ctx.ident.file_bytes)
        for i, n in enumerate([b"zulu", b"Alpha", "émile".encode(), b"alpha", b"Zulu", b"mid dle"]):
            ctx.secret(n, ctx.value(n), "Fixt%04d" % (i + 1))

    def expect(ctx, obs):
        o = obs[0]
        E.exit_ok(ctx, o)
        E.stdout(ctx, o, b"")
        E.stderr(ctx, o, b"")
        E.clipboard(ctx, o, ctx.value(b"mid dle"))
        E.unchanged(ctx, o)
        E.children(ctx, o, ["fzf", "pbcopy"])
        f = kids(o)[0]
        if f["args"] != FZF_ARGS("secret> "):
            ctx.fail("fzf args %r" % f["args"])
        names = [b"zulu", b"Alpha", "émile".encode(), b"alpha", b"Zulu", b"mid dle"]
        want = fzf_lines(ctx, [(n, "secret.Fixt%04d.age" % (i + 1)) for i, n in enumerate(names)])
        if f.get("lines_hex") != want:
            ctx.fail("fzf input %r, expected %r" % ([bytes.fromhex(x) for x in f.get("lines_hex", [])],
                                                     [bytes.fromhex(x) for x in want]))
        if (f["session"], f["pgroup"], f["stdin"], f["stdout"], f["stderr"]) != ("binary", "binary", "fifo", "fifo", "binary-stderr"):
            ctx.fail("fzf process facts %r" % ((f["session"], f["pgroup"], f["stdin"], f["stdout"], f["stderr"]),))
        w = kids(o)[1]
        if (w["args"], w["stdin"], w["stdout"], w["stderr"]) != ([], "fifo", "binary-stdout", "binary-stderr"):
            ctx.fail("writer facts %r" % ((w["args"], w["stdin"], w["stdout"], w["stderr"]),))

    scenario("reveal-fzf-order-and-facts", setup=setup, calls=[Call([b"--timeout=0"], tools=pick(b"mid dle"))], expect=expect)


reveal_fzf_basic()


def fzf_outcome(name, tools, stderr, status=1, setup_extra=None, argv=(b"--timeout=0",)):
    def setup(ctx):
        ctx.standard_store()
        if setup_extra:
            setup_extra(ctx)

    def expect(ctx, obs):
        o = obs[0]
        E.status(ctx, o, "exit", status)
        E.stderr(ctx, o, stderr(ctx) if callable(stderr) else stderr)
        E.unchanged(ctx, o)
        E.children(ctx, o, ["fzf"])

    scenario(name, setup=setup, calls=lambda ctx: [Call(list(argv), tools=tools(ctx) if callable(tools) else tools)],
             expect=expect)


fzf_outcome("reveal-fzf-cancel-130", {"fzf": {"default": {"do": "exit", "code": 130}}}, E.err(b"no secret selected"))
fzf_outcome("reveal-fzf-nomatch-1", {"fzf": {"default": {"do": "exit", "code": 1}}}, E.err(b"no secret selected"))
fzf_outcome("reveal-fzf-error-2", {"fzf": {"default": {"do": "exit", "code": 2}}}, E.err(b"no secret selected"))
fzf_outcome("reveal-fzf-empty-output", {"fzf": {"default": {"do": "raw", "hex": ""}}}, E.err(b"invalid secret selection"))
fzf_outcome("reveal-fzf-no-tab", {"fzf": {"default": {"do": "raw", "hex": b"alpha\n".hex()}}}, E.err(b"invalid secret selection"))
fzf_outcome("reveal-fzf-empty-name", lambda ctx: {"fzf": {"default": {"do": "raw", "hex": (b"\t" + ctx.root.pb("store/secrets/secret.Fixt0001.age") + b"\n").hex()}}},
            E.err(b"invalid secret selection"))
fzf_outcome("reveal-fzf-empty-path", {"fzf": {"default": {"do": "raw", "hex": b"alpha\t\n".hex()}}}, E.err(b"invalid secret selection"))
fzf_outcome("reveal-fzf-output-then-fail", lambda ctx: {"fzf": {"default": {"do": "raw", "code": 1, "hex": (b"alpha\t" + ctx.root.pb("store/secrets/secret.Fixt0001.age") + b"\n").hex()}}},
            E.err(b"no secret selected"))


def fzf_missing(name, argv, extra=b""):
    def setup(ctx):
        ctx.standard_store()

    def expect(ctx, obs):
        o = obs[0]
        E.exit_fail(ctx, o)
        E.stderr(ctx, o, extra + E.FZF_MISSING)
        E.unchanged(ctx, o)
        E.no_children(ctx, o)

    scenario(name, setup=setup, calls=[Call(argv, subst=("pbcopy", "pbpaste"))], expect=expect)


fzf_missing("fzf-missing-reveal", [b"--timeout=0"])
fzf_missing("fzf-missing-delete", [b"-d"])
fzf_missing("fzf-missing-rename", [b"-r"])


def fzf_missing_name_reveal():
    def setup(ctx):
        ctx.standard_store()

    def expect(ctx, obs):
        o = obs[0]
        E.exit_ok(ctx, o)
        E.clipboard(ctx, o, ctx.value(b"alpha"))

    scenario("fzf-missing-exact-name-works", setup=setup, calls=[Call([b"--timeout=0", b"alpha"], subst=("pbcopy", "pbpaste"))],
             expect=expect)


fzf_missing_name_reveal()



# ------------------------------------------------------------ unreadable records


def corrupt(ctx, path):
    with open(path, "rb") as f:
        data = bytearray(f.read())
    data[-5] ^= 0xFF
    ctx.write(path, bytes(data))


def truncated(ctx, path):
    big = ctx.canary + b"x" * 200000
    p = ctx.secret(b"trunc", big, os.path.basename(path))
    with open(p, "rb") as f:
        data = f.read()
    ctx.write(p, data[:len(data) // 2])


UNREADABLE = {
    "damaged": lambda ctx, p: (ctx.secret(b"dmg", ctx.value(b"dmg"), os.path.basename(p)), corrupt(ctx, p)),
    "garbage": lambda ctx, p: ctx.write(p, b"this is not an age file\n"),
    "empty-file": lambda ctx, p: ctx.write(p, b""),
    "truncated-after-first-chunk": truncated,
    "armored": lambda ctx, p: ctx.secret(b"armor", ctx.value(b"armor"), os.path.basename(p), armor=True),
    "directory": lambda ctx, p: os.mkdir(p),
    "not-permitted": lambda ctx, p: (ctx.secret(b"noperm", ctx.value(b"noperm"), os.path.basename(p)), os.chmod(p, 0)),
    "dangling-link": lambda ctx, p: os.symlink("missing-target.age", p),
    "link-loop": lambda ctx, p: os.symlink(os.path.basename(p), p),
    "no-newline-payload": lambda ctx, p: ctx.secret(b"", b"", os.path.basename(p), raw_payload=b"just-a-name"),
    "empty-name-payload": lambda ctx, p: ctx.secret(b"", b"", os.path.basename(p), raw_payload=b"\n" + ctx.canary),
    "other-identity": lambda ctx, p: ctx.secret(b"stranger", ctx.value(b"stranger"), os.path.basename(p), ident=ctx.other_ident),
}


def unreadable_cases():
    for label, make in UNREADABLE.items():
        def setup(ctx, make=make):
            ctx.standard_store()  # alpha = Fixt0001, bravo = Fixt0002
            make(ctx, ctx.path("store", "secrets", "secret.Fixt0000.age"))

        def expect_fzf(ctx, obs):
            o = obs[0]
            E.exit_ok(ctx, o)
            E.stderr(ctx, o, warn(ctx, "store/secrets/secret.Fixt0000.age"))
            E.clipboard(ctx, o, ctx.value(b"bravo"))
            E.unchanged(ctx, o)
            want = fzf_lines(ctx, [(b"alpha", "secret.Fixt0001.age"), (b"bravo", "secret.Fixt0002.age")])
            if kids(o)[0].get("lines_hex") != want:
                ctx.fail("fzf input %r" % kids(o)[0].get("lines_hex"))

        scenario("unreadable-%s-fzf" % label, setup=setup, calls=[Call([b"--timeout=0"], tools=pick(b"bravo"))],
                 expect=expect_fzf)

        def expect_name(ctx, obs):
            o = obs[0]
            E.exit_ok(ctx, o)
            E.stderr(ctx, o, b"")
            E.clipboard(ctx, o, ctx.value(b"bravo"))
            E.unchanged(ctx, o)

        scenario("unreadable-%s-name" % label, setup=setup, calls=[Call([b"--timeout=0", b"bravo"])], expect=expect_name)


unreadable_cases()


def only_unreadable(name, argv, message, extra_stderr=True):
    def setup(ctx):
        ctx.make_store(ctx.ident.file_bytes)
        ctx.write(ctx.path("store", "secrets", "secret.Bad00001.age"), b"garbage")
        ctx.secret(b"stranger", b"v", "Bad00002", ident=ctx.other_ident)

    def expect(ctx, obs):
        o = obs[0]
        E.exit_fail(ctx, o)
        w = (warn(ctx, "store/secrets/secret.Bad00001.age") + warn(ctx, "store/secrets/secret.Bad00002.age")) if extra_stderr else b""
        E.stderr(ctx, o, w + E.err(message))
        E.unchanged(ctx, o)
        E.no_children(ctx, o)

    scenario(name, setup=setup, calls=[Call(argv)], expect=expect)


only_unreadable("only-unreadable-fzf", [b"--timeout=0"], b"no readable secrets found")
only_unreadable("only-unreadable-delete", [b"-d"], b"no readable secrets found")
only_unreadable("only-unreadable-rename", [b"-r"], b"no readable secrets found")
only_unreadable("only-unreadable-name", [b"--timeout=0", b"stranger"], b'secret "stranger" was not found', extra_stderr=False)


def no_secrets(name, prep, argv):
    def setup(ctx):
        prep(ctx)

    def expect(ctx, obs):
        o = obs[0]
        E.exit_fail(ctx, o)
        E.stderr(ctx, o, E.err(b"no secrets saved yet"))
        E.unchanged(ctx, o)
        E.no_children(ctx, o)

    scenario(name, setup=setup, calls=[Call(argv)], expect=expect)


for label, prep in [("no-store", lambda ctx: None),
                    ("no-secrets-dir", lambda ctx: os.makedirs(ctx.store)),
                    ("empty-secrets-dir", lambda ctx: ctx.make_store(ctx.ident.file_bytes)),
                    ("only-non-age", lambda ctx: (ctx.make_store(ctx.ident.file_bytes),
                                                  ctx.write(ctx.path("store", "secrets", "notes.txt"), b"x"),
                                                  ctx.write(ctx.path("store", "secrets", "secret.x.age.bak"), b"x")))]:
    for cmd, argv in (("fzf", [b"--timeout=0"]), ("name", [b"--timeout=0", b"x"]), ("delete", [b"-d"]), ("rename", [b"-r"])):
        no_secrets("nosecrets-%s-%s" % (label, cmd), prep, argv)

# ------------------------------------------------------------ discovery details (C8)


def discovery_variants():
    def setup(ctx):
        ctx.make_store(ctx.ident.file_bytes)
        ctx.secret(b"dotted", ctx.value(b"dotted"), ".secret.Left0001.age")  # a baseline temp leftover
        ctx.secret(b"plain", ctx.value(b"plain"), "secret.Fixt0001.age")
        ctx.secret(b"odd", ctx.value(b"odd"), "x.age")
        ctx.secret(b"ignored", ctx.value(b"ignored"), "secret.Fixt0002.ag")
        target = ctx.secret(b"linked", ctx.value(b"linked"), "secret.Real0001.age", store=ctx.path("elsewhere"))
        os.symlink(target, ctx.path("store", "secrets", "secret.Link0001.age"))

    def setup2(ctx):
        os.makedirs(ctx.path("elsewhere", "secrets"), exist_ok=True)
        setup(ctx)

    def expect(ctx, obs):
        o = obs[0]
        E.exit_ok(ctx, o)
        E.stderr(ctx, o, b"")
        E.clipboard(ctx, o, ctx.value(b"linked"))
        want = fzf_lines(ctx, [(b"dotted", ".secret.Left0001.age"), (b"plain", "secret.Fixt0001.age"),
                               (b"odd", "x.age"), (b"linked", "secret.Link0001.age")])
        got = kids(o)[0].get("lines_hex")
        if got != want:
            ctx.fail("fzf input %r, expected %r" % ([bytes.fromhex(x) for x in got or []], [bytes.fromhex(x) for x in want]))

    scenario("discovery-dotfiles-links-suffix", setup=setup2, calls=[Call([b"--timeout=0"], tools=pick(b"linked"))], expect=expect)


discovery_variants()


def duplicate_reveal(name, argv, tools=None):
    def setup(ctx):
        ctx.make_store(ctx.ident.file_bytes)
        ctx.secret(b"dup", ctx.canary + b"-third", "Fixt0003")
        ctx.secret(b"dup", ctx.canary + b"-first", "Fixt0001")
        ctx.secret(b"dup", ctx.canary + b"-second", "Fixt0002")

    def expect(ctx, obs):
        o = obs[0]
        E.exit_ok(ctx, o)
        E.clipboard(ctx, o, ctx.canary + b"-first")
        E.unchanged(ctx, o)

    scenario(name, setup=setup, calls=[Call(argv, tools=tools or {})], expect=expect)


duplicate_reveal("duplicates-reveal-name-lowest-path", [b"--timeout=0", b"dup"])
duplicate_reveal("duplicates-reveal-fzf-first-line", [b"--timeout=0"], {"fzf": {"default": {"do": "select_index", "index": 0}}})

# ------------------------------------------------------------ delete


def delete_basic():
    def setup(ctx):
        ctx.standard_store(names=(b"alpha", "日本 \"q\"".encode()))

    def expect(ctx, obs):
        o = obs[0]
        E.exit_ok(ctx, o)
        E.stdout(ctx, o, b"")
        E.stderr(ctx, o, b"Deleted " + E.goq("日本 \"q\"".encode()) + b".\n")
        E.tree_changes(ctx, o, removed=[rb"store/secrets/secret\.Fixt0002\.age"])
        E.children(ctx, o, ["fzf"])
        if kids(o)[0]["args"] != FZF_ARGS("delete secret> "):
            ctx.fail("fzf args %r" % kids(o)[0]["args"])

    scenario("delete-basic", setup=setup, calls=[Call([b"-d"], tools=pick("日本 \"q\"".encode()))], expect=expect)


delete_basic()


def never_offered_line():
    """D5 control: the baseline acts on any path fzf prints and deletes a
    never-offered bystander file. Red on the baseline by design (P2)."""

    def setup(ctx):
        ctx.standard_store()
        ctx.write(ctx.path("home", "bystander.txt"), b"keep me\n")

    def calls(ctx):
        line = b"ghost\t" + ctx.root.pb("home", "bystander.txt") + b"\n"
        return [Call([b"-d"], tools={"fzf": {"default": {"do": "raw", "hex": line.hex()}}})]

    def expect(ctx, obs):
        o = obs[0]
        E.exit_ok(ctx, o)
        E.stderr(ctx, o, b'Deleted "ghost".\n')
        E.tree_changes(ctx, o, removed=[rb"home/bystander\.txt"])

    def expect_port(ctx, obs):
        o = obs[0]
        E.exit_fail(ctx, o)
        E.stderr(ctx, o, E.err(b"invalid secret selection"))
        E.unchanged(ctx, o)

    scenario("d5-never-offered-line-delete", setup=setup, calls=calls, expect=expect, expect_port=expect_port,
             tags=("d-row", "D5", "control"))


never_offered_line()


def offered_path_other_name():
    """D5: the path of an offered record with a different name: the baseline
    uses the printed name in its message; the port uses the record's own."""

    def setup(ctx):
        ctx.standard_store()

    def calls(ctx):
        line = b"impostor\t" + ctx.root.pb("store/secrets/secret.Fixt0001.age") + b"\n"
        return [Call([b"-d"], tools={"fzf": {"default": {"do": "raw", "hex": line.hex()}}})]

    def expect(ctx, obs):
        o = obs[0]
        E.exit_ok(ctx, o)
        E.stderr(ctx, o, b'Deleted "impostor".\n' if ctx.side == "baseline" else b'Deleted "alpha".\n')
        E.tree_changes(ctx, o, removed=[rb"store/secrets/secret\.Fixt0001\.age"])

    scenario("d5-offered-path-other-name", setup=setup, calls=calls, expect=expect, tags=("d-row", "D5"))


offered_path_other_name()


def delete_fails():
    """Removing fails: the secrets directory is not writable for the remove."""

    def setup(ctx):
        ctx.standard_store()
        os.chmod(ctx.secrets, 0o500)

    def expect(ctx, obs):
        o = obs[0]
        E.exit_fail(ctx, o)
        E.stderr(ctx, o, E.err(b'failed to delete "alpha": remove ' + ctx.root.pb("store/secrets/secret.Fixt0001.age") + b": permission denied"))
        E.unchanged(ctx, o)

    scenario("delete-fails-readonly-dir", setup=setup, calls=[Call([b"-d"], tools=pick(b"alpha"))], expect=expect, tags=("D8",))


delete_fails()

# ------------------------------------------------------------ rename


def rename_case(name, new_stdin, *, status=0, stderr, changed=(), records=None, pick_name=b"alpha", extra=None):
    def setup(ctx):
        ctx.standard_store(names=(b"alpha", b"bravo"))
        if extra:
            extra(ctx)

    def expect(ctx, obs):
        o = obs[0]
        E.status(ctx, o, "exit", status)
        E.stdout(ctx, o, b"")
        E.stderr(ctx, o, stderr(ctx) if callable(stderr) else stderr)
        E.tree_changes(ctx, o, changed=list(changed))
        if records:
            E.records(ctx, o, records(ctx))
        E.children(ctx, o, ["fzf"])
        if kids(o)[0]["args"] != FZF_ARGS("rename secret> "):
            ctx.fail("fzf args %r" % kids(o)[0]["args"])

    scenario(name, setup=setup, calls=[Call([b"-r"], stdin=new_stdin, tools=pick(pick_name))], expect=expect)


rename_case("rename-basic", b"charlie \xe2\x98\x83\n",
            stderr=b'New secret name: Renamed "alpha" to "charlie \xe2\x98\x83".\n',
            changed=[rb"store/secrets/secret\.Fixt0001\.age"],
            records=lambda ctx: {b"charlie \xe2\x98\x83": ctx.value(b"alpha"), b"bravo": ctx.value(b"bravo")})
rename_case("rename-collision", b"bravo\n", status=1, stderr=b"New secret name: " + E.err(b'secret "bravo" already exists'))
rename_case("rename-same-name", b"alpha\n", stderr=b'New secret name: Secret is already named "alpha".\n')
rename_case("rename-empty-name", b"\n", status=1, stderr=b"New secret name: " + E.err(b"secret name must not be empty"))
rename_case("rename-tab-name", b"x\ty\n", status=1, stderr=b"New secret name: " + E.err(b"secret name must not contain tabs or newlines"))
rename_case("rename-eof", b"", status=1, stderr=b"New secret name: " + E.err(b"secret name must not be empty"))
rename_case("rename-onto-unreadable-name", b"stranger\n",
            stderr=lambda ctx: warn(ctx, "store/secrets/secret.Fixt0009.age") + b'New secret name: Renamed "alpha" to "stranger".\n',
            changed=[rb"store/secrets/secret\.Fixt0001\.age"],
            extra=lambda ctx: ctx.secret(b"stranger", b"x", "Fixt0009", ident=ctx.other_ident))
rename_case("rename-collision-with-duplicate", b"bravo\n", status=1, stderr=b"New secret name: " + E.err(b'secret "bravo" already exists'),
            extra=lambda ctx: ctx.secret(b"bravo", b"x", "Fixt0009"))


def rename_preserves_bytes():
    def setup(ctx):
        ctx.make_store(ctx.ident.file_bytes)
        ctx.secret(b"multi", ctx.canary + b"\nline\n\n", "Fixt0001")

    def expect(ctx, obs):
        o = obs[0]
        E.exit_ok(ctx, o)
        E.record_at(ctx, o, "store/secrets/secret.Fixt0001.age", b"renamed", ctx.canary + b"\nline\n\n")
        E.mode(ctx, o, b"store/secrets/secret.Fixt0001.age", "0600")

    scenario("rename-preserves-value-bytes", setup=setup, calls=[Call([b"-r"], stdin=b"renamed\n", tools=pick(b"multi"))],
             expect=expect)


rename_preserves_bytes()

# ------------------------------------------------------------ freshness (C14)


def fresh_reveal_after_fzf():
    def setup(ctx):
        ctx.standard_store()

    def calls(ctx):
        def change():
            ctx.secret(b"bravo", ctx.canary + b"-updated", "Fixt0002")

        tools = {"fzf": {"default": {"do": "select_name", "name_hex": b"bravo".hex(), "hold": "fzf"}}}
        return [Call([b"--timeout=0"], tools=tools,
                     steps=[Step("wait_hold", "fzf"), Step("call", change), Step("release", "fzf")])]

    def expect(ctx, obs):
        o = obs[0]
        E.exit_ok(ctx, o)
        E.clipboard(ctx, o, ctx.canary + b"-updated")

    scenario("c14-reveal-decrypts-after-fzf", setup=setup, calls=calls, expect=expect)


fresh_reveal_after_fzf()


def fresh_rename_after_prompt():
    def setup(ctx):
        ctx.standard_store()

    def calls(ctx):
        def change():
            ctx.secret(b"alpha", ctx.canary + b"-updated", "Fixt0001")

        return [Call([b"-r"], stdin=b"", keep_stdin_open=True, tools=pick(b"alpha"),
                     steps=[Step("wait_stderr", rb"New secret name: $"), Step("call", change),
                            Step("send_stdin", b"renamed\n"), Step("close_stdin")])]

    def expect(ctx, obs):
        o = obs[0]
        E.exit_ok(ctx, o)
        E.stderr(ctx, o, b'New secret name: Renamed "alpha" to "renamed".\n')
        E.record_at(ctx, o, "store/secrets/secret.Fixt0001.age", b"renamed", ctx.canary + b"-updated")

    scenario("c14-rename-decrypts-after-prompt", setup=setup, calls=calls, expect=expect)


fresh_rename_after_prompt()


def fresh_rename_collision_after_prompt():
    """The collision lookup also happens after the prompt."""

    def setup(ctx):
        ctx.standard_store()

    def calls(ctx):
        def add():
            ctx.secret(b"late", b"v", "Fixt0007")

        return [Call([b"-r"], stdin=b"", keep_stdin_open=True, tools=pick(b"alpha"),
                     steps=[Step("wait_stderr", rb"New secret name: $"), Step("call", add),
                            Step("send_stdin", b"late\n"), Step("close_stdin")])]

    def expect(ctx, obs):
        o = obs[0]
        E.exit_fail(ctx, o)
        E.stderr(ctx, o, b"New secret name: " + E.err(b'secret "late" already exists'))

    scenario("c14-rename-collision-after-prompt", setup=setup, calls=calls, expect=expect)


fresh_rename_collision_after_prompt()


def fresh_delete_path():
    """Delete removes the chosen path even if it was rewritten meanwhile."""

    def setup(ctx):
        ctx.standard_store()

    def calls(ctx):
        def change():
            ctx.secret(b"renamed-elsewhere", b"v", "Fixt0001")

        tools = {"fzf": {"default": {"do": "select_name", "name_hex": b"alpha".hex(), "hold": "fzf"}}}
        return [Call([b"-d"], tools=tools, steps=[Step("wait_hold", "fzf"), Step("call", change), Step("release", "fzf")])]

    def expect(ctx, obs):
        o = obs[0]
        E.exit_ok(ctx, o)
        E.stderr(ctx, o, b'Deleted "alpha".\n')
        # The path chosen before the rewrite is the one removed.
        E.tree_changes(ctx, o, removed=[rb"store/secrets/secret\.Fixt0001\.age"])

    scenario("c14-delete-removes-chosen-path", setup=setup, calls=calls, expect=expect)


fresh_delete_path()


def stored_name_with_tab():
    """C4: a stored name may contain TAB (only entered names are checked);
    the fzf line then has two tabs and the baseline cuts at the first."""

    def setup(ctx):
        ctx.make_store(ctx.ident.file_bytes)
        ctx.secret(b"a\tb", ctx.value(b"a\tb"), "Fixt0001")
        ctx.secret(b"plain", ctx.value(b"plain"), "Fixt0002")

    def calls(ctx):
        line = b"a\tb\t" + ctx.root.pb("store/secrets/secret.Fixt0001.age") + b"\n"
        return [Call([b"--timeout=0"], tools={"fzf": {"default": {"do": "raw", "hex": line.hex()}}})]

    def expect(ctx, obs):
        o = obs[0]
        E.exit_fail(ctx, o)
        if ctx.side == "port":
            # D5: the path after the first TAB ("b\t<path>") is no offered record.
            E.stderr(ctx, o, E.err(b"invalid secret selection"))
            return
        # name "a", path "b\t<path>": the decrypt of that path fails
        E.stderr(ctx, o, b'Error: failed to decrypt "a": open b\t' + ctx.root.pb("store/secrets/secret.Fixt0001.age") + b": no such file or directory\n")

    scenario("c4-stored-name-with-tab-fzf", setup=setup, calls=calls, expect=expect, tags=("D5",))


stored_name_with_tab()


def stored_name_with_tab_exact():
    def setup(ctx):
        ctx.make_store(ctx.ident.file_bytes)
        ctx.secret(b"a\tb", ctx.value(b"a\tb"), "Fixt0001")

    def expect(ctx, obs):
        o = obs[0]
        E.exit_fail(ctx, o)
        E.stderr(ctx, o, E.err(b"secret name must not contain tabs or newlines"))

    scenario("c4-stored-name-with-tab-exact", setup=setup, calls=[Call([b"--timeout=0", b"a\tb"])], expect=expect)


stored_name_with_tab_exact()


def fifo_record():
    """D12: a FIFO among the records. The baseline opens it and blocks; that
    hang is its expected outcome here (SAFE-7 names this case)."""

    def setup(ctx):
        ctx.standard_store()
        os.mkfifo(ctx.path("store", "secrets", "secret.Fifo0001.age"), 0o600)

    def expect(ctx, obs):
        o = obs[0]
        if ctx.side == "baseline":
            E.status(ctx, o, "timeout", None)
        else:
            E.exit_ok(ctx, o)
            E.clipboard(ctx, o, ctx.value(b"bravo"))
            E.clipboard_writes(ctx, o, [ctx.value(b"bravo")])
            E.children(ctx, o, ["pbcopy"])

    # The baseline blocks for ever: a short deadline. The port must finish; its
    # deadline only bounds a run on a loaded machine.
    scenario("d12-fifo-record-name", setup=setup,
             calls=lambda ctx: [Call([b"--timeout=0", b"bravo"], deadline=4 if ctx.side == "baseline" else 20)],
             expect=expect,
             tags=("d-row", "D12", "baseline_timeout"))


fifo_record()


# ------------------------------------------------------------ both locales (INV-06, C3)

def locale_flows():
    utf8 = "C.UTF-8" if not E.IS_DARWIN else "en_US.UTF-8"
    names = ["日本語 \"q\"".encode(), b"bad \xff name", "café \U0001F511".encode(), b"tab\x01ctl"]
    for loc_label, loc in (("C", "C"), ("utf8", utf8)):
        def setup(ctx):
            ctx.make_store(ctx.ident.file_bytes)
            for i, n in enumerate(names):
                ctx.secret(n, ctx.value(n), "Fixt%04d" % (i + 1))
            ctx.write(ctx.path("store", "secrets", "secret.Bad00001.age"), b"garbage")

        def calls(ctx, loc=loc):
            env = {"LC_ALL": loc, "LANG": loc}
            return [Call([b"--timeout=0", names[1]], env=env),
                    Call([b"--timeout=0"], env=env, tools=pick(names[0])),
                    Call([b"-d"], env=env, tools=pick(names[2])),
                    Call([b"-r"], stdin=names[3] + b"-\xe9\n", env=env, tools=pick(names[3]))]

        def expect(ctx, obs):
            w = warn(ctx, "store/secrets/secret.Bad00001.age")
            E.exit_ok(ctx, obs[0], 0)
            E.clipboard(ctx, obs[0], ctx.value(names[1]), 0)
            E.exit_ok(ctx, obs[1], 1)
            E.stderr(ctx, obs[1], w, 1)
            E.clipboard(ctx, obs[1], ctx.value(names[0]), 1)
            E.exit_ok(ctx, obs[2], 2)
            E.stderr(ctx, obs[2], w + b"Deleted " + E.goq(names[2]) + b".\n", 2)
            E.exit_ok(ctx, obs[3], 3)
            E.stderr(ctx, obs[3], w + b"New secret name: Renamed " + E.goq(names[3]) + b" to " + E.goq(names[3] + b"-\xe9") + b".\n", 3)
            want = fzf_lines(ctx, [(n, "secret.Fixt%04d.age" % (i + 1)) for i, n in enumerate(names)])
            got = kids(obs[1])[0].get("lines_hex")
            if got != want:
                ctx.fail("fzf input under %s differs" % ctx.scenario.name)

        scenario("locale-%s-flows" % loc_label, setup=setup, calls=calls, expect=expect, tags=("INV-06",))


locale_flows()
