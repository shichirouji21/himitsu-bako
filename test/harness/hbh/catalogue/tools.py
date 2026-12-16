"""C10, C13, A8, D2, D3 (baseline side): clipboard tool selection, arguments,
stdio, failures, PATH resolution, and a writer that keeps descriptors."""

import os

from . import scenario
from ..core import Call
from .. import expect as E

READ_ARGS = {"pbpaste": [], "wl-paste": ["--no-newline"], "xclip": ["-selection", "clipboard", "-out"],
             "xsel": ["--clipboard", "--output"]}
WRITE_ARGS = {"pbcopy": [], "wl-copy": [], "xclip": ["-selection", "clipboard", "-in"], "xsel": ["--clipboard", "--input"]}


def backend(label, subst, reader, writer, env=None, port_reader=None, port_writer=None):
    """Save then reveal with only `subst` installed; the baseline picks the
    first available tool in its order, separately for reader and writer."""

    def setup(ctx):
        ctx.standard_store(names=(b"alpha",))
        ctx.clipboard(ctx.canary)

    def calls(ctx):
        return [Call([b"-s"], stdin=b"saved\n", subst=subst, env=env),
                Call([b"--timeout=0", b"alpha"], subst=subst, env=env)]

    def expect(ctx, obs):
        s, r = obs
        E.exit_ok(ctx, s, 0)
        E.exit_ok(ctx, r, 1)
        E.records(ctx, s, {b"alpha": ctx.value(b"alpha"), b"saved": ctx.canary}, 0)
        E.clipboard(ctx, r, ctx.value(b"alpha"), 1)
        rd = port_reader if (ctx.side == "port" and port_reader) else reader
        wr = port_writer if (ctx.side == "port" and port_writer) else writer
        for i, (o, tool, args, role) in enumerate(((s, rd, READ_ARGS, "read"), (r, wr, WRITE_ARGS, "write"))):
            kids = [c for c in o["children"] if c["tool"] not in ("age", "age-keygen")]
            if len(kids) != 1 or kids[0]["tool"] != tool or kids[0]["args"] != args[tool] or kids[0].get("role") != role:
                ctx.fail("call %d: expected %s %r, got %r" % (i, tool, args[tool], [(k["tool"], k["args"]) for k in kids]))
                continue
            k = kids[0]
            want_io = ("null", "fifo", "binary-stderr") if role == "read" else ("fifo", "binary-stdout", "binary-stderr")
            if (k["stdin"], k["stdout"], k["stderr"]) != want_io or k["extra_fds"]:
                ctx.fail("call %d: %s stdio %r extra %r" % (i, tool, (k["stdin"], k["stdout"], k["stderr"]), k["extra_fds"]))
            # D15: the port gives wl-copy, writing a non-empty secret, TMPDIR = the runtime directory.
            want_env = ["~TMPDIR"] if (ctx.side == "port" and tool == "wl-copy") else []
            if k["env_delta"] != want_env or k["session"] != "binary" or k["pgroup"] != "binary":
                ctx.fail("call %d: %s env/session %r %s %s" % (i, tool, k["env_delta"], k["session"], k["pgroup"]))

    scenario("backend-%s" % label, setup=setup, calls=calls, expect=expect)


backend("pb-first", ("pbcopy", "pbpaste", "wl-copy", "wl-paste", "xclip", "xsel"), "pbpaste", "pbcopy")
backend("wl-over-x11", ("wl-copy", "wl-paste", "xclip", "xsel"), "wl-paste", "wl-copy")
backend("xclip-over-xsel", ("xclip", "xsel"), "xclip", "xclip")
backend("xsel-only", ("xsel",), "xsel", "xsel")
backend("mixed-reader-wl-writer-xclip", ("wl-paste", "xclip"), "wl-paste", "xclip")
backend("mixed-reader-xsel-writer-pbcopy", ("pbcopy", "xsel"), "xsel", "pbcopy")
# D3's state on the baseline: Wayland tools and an X11 tool, DISPLAY set, no WAYLAND_DISPLAY,
# no wayland-0: the baseline still picks wl-clipboard (the port picks the X11 tool).
backend("d3-state-baseline-order", ("wl-copy", "wl-paste", "xclip"), "wl-paste", "wl-copy",
        env={"DISPLAY": ":1999"}, port_reader="xclip", port_writer="xclip")


def missing_tools(name, argv, stdin, subst, message):
    def setup(ctx):
        ctx.standard_store()
        ctx.clipboard(ctx.canary)

    def expect(ctx, obs):
        o = obs[0]
        E.exit_fail(ctx, o)
        E.stderr(ctx, o, message(ctx))
        E.unchanged(ctx, o)

    scenario(name, setup=setup, calls=[Call(argv, stdin=stdin, subst=subst)], expect=expect, tags=("d-row", "D2"))


missing_tools("tools-no-reader-save", [b"-s"], b"x\n", ("pbcopy", "wl-copy"), lambda ctx: b"Secret name: " + E.NO_READER[ctx.side])
missing_tools("tools-no-writer-reveal", [b"--timeout=0", b"alpha"], b"", ("pbpaste", "wl-paste"), lambda ctx: E.NO_WRITER[ctx.side])
missing_tools("tools-none-reveal-fzf", [b"--timeout=0"], b"", ("fzf",), lambda ctx: E.NO_WRITER[ctx.side])


def tool_failure(name, argv, stdin, tool, action, message, children):
    def setup(ctx):
        ctx.standard_store()
        ctx.clipboard(ctx.canary)

    def expect(ctx, obs):
        o = obs[0]
        E.exit_fail(ctx, o)
        E.stderr(ctx, o, message)
        E.unchanged(ctx, o)
        E.children(ctx, o, children)
        E.no_pending(ctx, o)

    scenario(name, setup=setup, calls=[Call(argv, stdin=stdin, tools={tool: {"default": action}})], expect=expect)


tool_failure("tools-reader-exit-3", [b"-s"], b"x\n", "pbpaste", {"do": "exit", "code": 3},
             b"Secret name: " + E.err(b"exit status 3"), ["pbpaste"])
tool_failure("tools-reader-exit-255", [b"-s"], b"x\n", "pbpaste", {"do": "exit", "code": 255},
             b"Secret name: " + E.err(b"exit status 255"), ["pbpaste"])
tool_failure("tools-writer-exit-4-no-cleaner", [b"--timeout=5", b"alpha"], b"", "pbcopy", {"do": "exit", "code": 4},
             E.err(b"exit status 4"), ["pbcopy"])
tool_failure("tools-reader-killed", [b"-s"], b"x\n", "pbpaste", {"do": "signal", "sig": 9},
             b"Secret name: " + E.err(b"signal: killed"), ["pbpaste"])
tool_failure("tools-writer-terminated", [b"--timeout=0", b"alpha"], b"", "pbcopy", {"do": "signal", "sig": 15},
             E.err(b"signal: terminated"), ["pbcopy"])


def reader_output_given(name, data, expect_value):
    def setup(ctx):
        ctx.standard_store(names=(b"alpha",))

    def expect(ctx, obs):
        o = obs[0]
        if expect_value is None:
            E.exit_fail(ctx, o)
            E.stderr(ctx, o, b"Secret name: " + E.err(b"clipboard is empty"))
        else:
            E.exit_ok(ctx, o)
            E.records(ctx, o, {b"alpha": ctx.value(b"alpha"), b"x": expect_value})

    scenario(name, setup=setup, calls=[Call([b"-s"], stdin=b"x\n", tools={"pbpaste": {"default": {"do": "output_hex", "hex": data.hex()}}})],
             expect=expect)


reader_output_given("tools-reader-big-output", b"v" * (3 * 65536 + 7), b"v" * (3 * 65536 + 7))
reader_output_given("tools-reader-only-newline", b"\n", b"\n")


def relative_path_entry():
    """C13: pbpaste/pbcopy found first through a relative PATH entry are
    unavailable to the baseline, which then takes the next tool in order."""

    def setup(ctx):
        ctx.standard_store(names=(b"alpha",))
        ctx.clipboard(ctx.canary)

    def calls(ctx):
        from ..sandbox import install_substitutes
        install_substitutes(ctx.root, ctx.tools, names=("pbcopy", "pbpaste"), bindir=ctx.path("cwd", "relbin"))
        # Their recorder writes beside them: a start through the relative entry leaves a record (Lead #23 D4).
        for d in ("records", "calls"):
            os.makedirs(ctx.path("cwd", d), exist_ok=True)
        path = b"relbin:" + ctx.root.pb("sub", "bin") + b":" + os.fsencode(ctx.tools.age_dir)
        return [Call([b"-s"], stdin=b"x\n", subst=("pbcopy", "pbpaste", "wl-copy", "wl-paste"), path_override=path),
                Call([b"--timeout=0", b"alpha"], subst=("pbcopy", "pbpaste", "wl-copy", "wl-paste"), path_override=path)]

    def expect(ctx, obs):
        E.exit_ok(ctx, obs[0], 0)
        E.children(ctx, obs[0], ["wl-paste"], 0)
        E.exit_ok(ctx, obs[1], 1)
        E.children(ctx, obs[1], ["wl-copy"], 1)
        ran = os.listdir(ctx.path("cwd", "records"))
        if ran:
            ctx.fail("a tool reached through the relative PATH entry was started: %r" % ran)

    scenario("c13-relative-entry-skips-tool", setup=setup, calls=calls, expect=expect)


relative_path_entry()


def empty_entry():
    """An empty PATH entry means the current directory: a relative hit."""

    def setup(ctx):
        ctx.standard_store(names=(b"alpha",))

    def calls(ctx):
        from ..sandbox import install_substitutes
        install_substitutes(ctx.root, ctx.tools, names=("pbcopy",), bindir=ctx.path("cwd"))
        path = b":" + ctx.root.pb("sub", "bin") + b":" + os.fsencode(ctx.tools.age_dir)
        return [Call([b"--timeout=0", b"alpha"], subst=("pbcopy", "xclip"), path_override=path)]

    def expect(ctx, obs):
        E.exit_ok(ctx, obs[0])
        E.children(ctx, obs[0], ["xclip"])

    scenario("c13-empty-entry-is-relative", setup=setup, calls=calls, expect=expect)


empty_entry()




def forking_writer():
    """A8: a writer that forks a background process keeping stdout and stderr
    does not delay the command's exit."""

    def setup(ctx):
        ctx.standard_store(names=(b"alpha",))

    def expect(ctx, obs):
        o = obs[0]
        E.exit_ok(ctx, o)
        E.clipboard(ctx, o, ctx.value(b"alpha"))
        # The command did not wait: the background writer (alive 8 s) was still
        # running when the command ended. Independent of machine load.
        bg = [p for p in o["pending"] if any(a.endswith("/pbcopy") for a in p["argv"])]
        if not bg or o["elapsed"] >= 8.0:
            ctx.fail("the command waited for the background writer: %.2fs, background alive at exit: %s"
                     % (o["elapsed"], bool(bg)))
        if not o["pipes_held"]:
            ctx.fail("the background writer was expected to keep the descriptors (control)")

    scenario("a8-forking-writer", setup=setup,
             calls=[Call([b"--timeout=0", b"alpha"], settle=12, tools={"pbcopy": {"default": {"do": "fork_keep", "seconds": 8}}})],
             expect=expect)


forking_writer()


def env_passed_unchanged():
    """C10/A7: tools get the command's own environment, odd variables included."""

    def setup(ctx):
        ctx.standard_store(names=(b"alpha",))
        ctx.clipboard(ctx.canary)

    env = {"HB_ODD": "v\xff", "LANG": "C", "EMPTY": "", "WITH=EQUALS": None}

    def expect(ctx, obs):
        for i, o in enumerate(obs):
            E.exit_ok(ctx, o, i)
            for c in o["children"]:
                if c["env_delta"]:
                    ctx.fail("call %d: %s env differs: %r" % (i, c["tool"], c["env_delta"]))

    scenario("c10-env-unchanged", setup=setup,
             calls=[Call([b"-s"], stdin=b"x\n", env={"HB_ODD": b"v\xff", "LANG": "C", "EMPTY": ""}),
                    Call([b"--timeout=0", b"alpha"], env={"HB_ODD": b"v\xff", "EMPTY": ""})],
             expect=expect)


env_passed_unchanged()
