"""C2 signals, C12 auto-clear and the cleaner's observable results, an
unusable secrets/ (C8), and C6 store location."""

import os
import signal
import sys

from . import scenario
from ..core import Call
from ..runner import Step
from .. import expect as E

IS_DARWIN = sys.platform == "darwin"

# ------------------------------------------------------------ C2: signals at a prompt


def signal_at_prompt(sig, argv, prompt, tools=None):
    def setup(ctx):
        ctx.standard_store()
        ctx.clipboard(ctx.canary)

    def expect(ctx, obs):
        o = obs[0]
        E.status(ctx, o, "signal", int(sig))
        E.stdout(ctx, o, b"")
        E.stderr(ctx, o, prompt)
        E.unchanged(ctx, o)
        E.no_pending(ctx, o)

    label = "save" if argv == [b"-s"] else "rename"
    scenario("c2-%s-at-%s-prompt" % (sig.name.lower(), label), setup=setup,
             calls=[Call(argv, stdin=b"", keep_stdin_open=True, tools=tools or {},
                         steps=[Step("wait_stderr", prompt.replace(b" ", rb"\ ") + b"$"), Step("signal", int(sig))])],
             expect=expect)


for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
    signal_at_prompt(sig, [b"-s"], b"Secret name: ")
    signal_at_prompt(sig, [b"-r"], b"New secret name: ", tools={"fzf": {"default": {"do": "select_name", "name_hex": b"alpha".hex()}}})


# ------------------------------------------------------------ C12: auto-clear


# Settling and the clear's window follow CL4: the clear comes within 10 s of the deadline,
# also on a loaded machine; settling waits that long (it ends as soon as the cleaner is gone).
def reveal_clears(name, argv, *, value=None, clip_after=None, settle=13.0, expect_writes, notice, children,
                  env=None, tools=None, tags=(), clear_after=None, port=None, pending_grace=0.0):
    def setup(ctx):
        ctx.make_store(ctx.ident.file_bytes)
        ctx.secret(b"alpha", value(ctx) if value else ctx.value(b"alpha"), "Fixt0001")

    def calls(ctx):
        after = None
        if clip_after is not None:
            def after():
                ctx.clipboard(clip_after(ctx))
        return [Call(argv, settle=settle, after_exit=after, env=env, tools=tools or {}, pending_grace=pending_grace)]

    def expect(ctx, obs):
        o = obs[0]
        E.exit_ok(ctx, o)
        E.stderr(ctx, o, notice(ctx) if callable(notice) else notice)
        E.clipboard_writes(ctx, o, expect_writes(ctx))
        E.children(ctx, o, children)
        E.unchanged(ctx, o)
        if clear_after is not None:
            # The clear comes N seconds after the reveal, not merely at some point
            # (time of the clearing write relative to the command's end).
            t = o["clipboard_write_times"][-1] if len(o["clipboard_write_times"]) >= 2 else None
            if t is None or not (clear_after - 0.5 <= t <= clear_after + 10.0):
                ctx.fail("clear at %r s after the command ended, expected about %s s" % (t, clear_after))

    scenario(name, setup=setup, calls=calls, expect=expect, tags=tuple(tags), expect_port=port)


def pending_cleaner(ctx, o):
    """The one process alive at the command's end is the port's cleaner."""
    pend = o["pending"]
    if len(pend) != 1 or pend[0]["argv"][1:] != ["--internal-clipboard-cleaner"]:
        ctx.fail("expected the cleaner pending, got %r" % [p["argv"] for p in pend])


def overflow_port(ctx, obs):
    """D13: the port waits a timeout beyond the runtime's largest delay in full."""
    o = obs[0]
    E.exit_ok(ctx, o)
    E.stderr(ctx, o, b"Clipboard will be cleared in 9223372036854775807s.\n")
    E.clipboard_writes(ctx, o, [ctx.value(b"alpha")])
    E.clipboard(ctx, o, ctx.value(b"alpha"))
    E.children(ctx, o, ["pbcopy"])
    E.unchanged(ctx, o)
    pending_cleaner(ctx, o)


reveal_clears("c12-clears-after-timeout", [b"--timeout=1", b"alpha"], notice=b"Clipboard will be cleared in 1s.\n",
              expect_writes=lambda ctx: [ctx.value(b"alpha"), b""], children=["pbcopy", "pbpaste", "pbcopy"], clear_after=1)
reveal_clears("c12-clears-after-3s", [b"--timeout=3", b"alpha"], notice=b"Clipboard will be cleared in 3s.\n", settle=15,
              expect_writes=lambda ctx: [ctx.value(b"alpha"), b""], children=["pbcopy", "pbpaste", "pbcopy"], clear_after=3)
reveal_clears("c12-default-30s", [b"alpha"], notice=b"Clipboard will be cleared in 30s.\n", settle=42,
              expect_writes=lambda ctx: [ctx.value(b"alpha"), b""], children=["pbcopy", "pbpaste", "pbcopy"], clear_after=30)
reveal_clears("c12-changed-clipboard-kept", [b"--timeout=2", b"alpha"], notice=b"Clipboard will be cleared in 2s.\n",
              clip_after=lambda ctx: b"something else", expect_writes=lambda ctx: [ctx.value(b"alpha")],
              children=["pbcopy", "pbpaste"])
reveal_clears("c12-prefix-of-secret-kept", [b"--timeout=2", b"alpha"], notice=b"Clipboard will be cleared in 2s.\n",
              clip_after=lambda ctx: ctx.value(b"alpha")[:-1], expect_writes=lambda ctx: [ctx.value(b"alpha")],
              children=["pbcopy", "pbpaste"])
reveal_clears("c12-empty-secret-not-cleared", [b"--timeout=1", b"alpha"], value=lambda ctx: b"",
              notice=b"Clipboard will be cleared in 1s.\n", expect_writes=lambda ctx: [b""], children=["pbcopy"],
              pending_grace=1.0)
reveal_clears("c12-multiline-secret-cleared", [b"--timeout=1", b"alpha"], value=lambda ctx: ctx.canary + b"\nx\n\n",
              notice=b"Clipboard will be cleared in 1s.\n", expect_writes=lambda ctx: [ctx.canary + b"\nx\n\n", b""],
              children=["pbcopy", "pbpaste", "pbcopy"])
reveal_clears("c12-big-secret-cleared", [b"--timeout=1", b"alpha"], value=lambda ctx: ctx.canary * 20000,
              notice=b"Clipboard will be cleared in 1s.\n", expect_writes=lambda ctx: [ctx.canary * 20000, b""],
              children=["pbcopy", "pbpaste", "pbcopy"])
reveal_clears("c12-reader-fails-at-deadline", [b"--timeout=1", b"alpha"], notice=b"Clipboard will be cleared in 1s.\n",
              expect_writes=lambda ctx: [ctx.value(b"alpha")], children=["pbcopy", "pbpaste"],
              tools={"pbpaste": {"default": {"do": "exit", "code": 1}}})
reveal_clears("c12-overflowing-timeout-clears-at-once", [b"--timeout=9223372036854775807", b"alpha"], settle=5,
              notice=b"Clipboard will be cleared in 9223372036854775807s.\n",
              expect_writes=lambda ctx: [ctx.value(b"alpha"), b""], children=["pbcopy", "pbpaste", "pbcopy"],
              tags=("d-row", "D13", "allow_leftovers"), port=overflow_port)
reveal_clears("c12-timeout-zero-no-cleaner", [b"--timeout=0", b"alpha"], notice=b"",
              expect_writes=lambda ctx: [ctx.value(b"alpha")], children=["pbcopy"])


BACKENDS = {
    # label: (substitutes, environment) choosing that backend on both sides
    "pb": (("pbcopy", "pbpaste"), {}),
    "wl": (("wl-copy", "wl-paste"), {"WAYLAND_DISPLAY": "hb-fake-wayland"}),
    "xclip": (("xclip",), {"DISPLAY": ":1999"}),
    "xsel": (("xsel",), {"DISPLAY": ":1999"}),
}


def backend_clears(label):
    """The cleaner's reader and writer for each backend, compared with
    1.1.0's (arguments, stdio, environment) at the deadline."""
    tools, env = BACKENDS[label]

    def expect(ctx, obs):
        o = obs[0]
        E.exit_ok(ctx, o)
        E.stderr(ctx, o, b"Clipboard will be cleared in 1s.\n")
        E.clipboard_writes(ctx, o, [ctx.value(b"alpha"), b""])
        late = [c["tool"] for c in o["children"] if not c["parent_is_binary"] and c["tool"] not in ("age", "age-keygen")]
        if len(late) != 2:
            ctx.fail("expected the cleaner's reader and writer, got %r" % late)

    scenario("c12-backend-%s-clears" % label, setup=lambda ctx: ctx.standard_store(names=(b"alpha",)),
             calls=[Call([b"--timeout=1", b"alpha"], subst=tools + ("age", "age-keygen"), env=env, settle=13)],
             expect=expect)


for _b in BACKENDS:
    backend_clears(_b)


def empty_secret_cleaner_ends():
    """C-1: with an empty secret both versions schedule a cleaner, and it ends
    at once: a second after the reveal, with a 9 s timeout, none is pending."""
    def setup(ctx):
        ctx.make_store(ctx.ident.file_bytes)
        ctx.secret(b"alpha", b"", "Fixt0001")

    def expect(ctx, obs):
        o = obs[0]
        E.exit_ok(ctx, o)
        E.stderr(ctx, o, b"Clipboard will be cleared in 9s.\n")
        E.clipboard_writes(ctx, o, [b""])
        E.children(ctx, o, ["pbcopy"])
        E.no_pending(ctx, o)

    scenario("c12-empty-secret-cleaner-ends-at-once", setup=setup,
             calls=[Call([b"--timeout=9", b"alpha"], pending_grace=1.0, settle=1)], expect=expect)


empty_secret_cleaner_ends()


def cleaner_facts():
    """What the baseline's cleaner looks like while it waits: its own session,
    the null device for its standard streams (CL2)."""

    def setup(ctx):
        ctx.standard_store(names=(b"alpha",))

    def expect(ctx, obs):
        o = obs[0]
        E.exit_ok(ctx, o)
        pend = o["pending"]
        if len(pend) != 1:
            ctx.fail("expected one pending cleaner, got %r" % [p["argv"] for p in pend])
            return
        c = pend[0]
        if c["sid"] != c["pid"] or c["pgid"] != c["pid"]:
            ctx.fail("cleaner is not in its own session: %r" % c)
        if c["ppid"] not in (1, None) and c["ppid"] == o["binary_pid"]:
            ctx.fail("cleaner still a child of the command")
        if ctx.side == "baseline":
            if c["argv"][1:3] != ["--clear-after", "3"]:
                ctx.fail("baseline cleaner argv %r" % c["argv"])
        else:
            # The hidden entry, argv exactly one argument; the command's own environment (E7 (2)).
            if c["argv"][1:] != ["--internal-clipboard-cleaner"]:
                ctx.fail("port cleaner argv %r" % c["argv"])
            if sorted(c["env"]) != sorted(o["command_env"]):
                ctx.fail("port cleaner environment differs from the command's: %r"
                         % sorted(set(c["env"]) ^ set(o["command_env"]))[:6])
        std = {fd: kind_path for fd, *kind_path in c["fds"] if fd in (0, 1, 2)}
        # The baseline's cleaner reads a file; the port's stdin is the handoff pipe (CL1, CL2).
        want = {0: "/dev/null"} if ctx.side == "baseline" else {}
        for fd in (0, 1, 2):
            if ctx.side == "port" and fd == 0:
                if fd not in std or std[fd][0] != "pipe":
                    ctx.fail("port cleaner fd 0 is %r, expected the handoff pipe" % (std.get(fd),))
                continue
            if fd not in std or std[fd][1] != "/dev/null":
                ctx.fail("cleaner fd %d is %r, expected the null device" % (fd, std.get(fd)))
        if ctx.side == "port":
            # CL2: nothing of the parent's: not its stdout or stderr (pipes_held: still open after the
            # command ended), no file of the run root. The cleaner's own runtime opens its own descriptors.
            if o["pipes_held"]:
                ctx.fail("the command's stdout or stderr is still held after it ended (by the cleaner?)")
            root = ctx.root.path + "/"
            ours = [f for f in c["fds"] if f[0] > 2 and isinstance(f[2], str) and f[2].startswith(root)]
            if ours:
                ctx.fail("port cleaner holds files of the run root: %r" % ours)

    scenario("cleaner-pending-facts", setup=setup, calls=[Call([b"--timeout=3", b"alpha"], settle=15)], expect=expect)


cleaner_facts()


def baseline_stages_plaintext():
    """Control for the leak detector (E7(4)): the baseline's pending cleaner
    keeps the revealed value in $TMPDIR. The detector must see it."""

    def setup(ctx):
        ctx.standard_store(names=(b"alpha",))

    def expect(ctx, obs):
        o = obs[0]
        E.exit_ok(ctx, o)
        hits = [h for h in o["secret_hits"] if h.startswith("canary in /tmp/himitsu-bako-clear-")]
        if ctx.side == "baseline" and not hits:
            ctx.fail("the detector did not find the baseline's staged plaintext: %r" % o["secret_hits"])
        if ctx.side == "port" and o["secret_hits"]:
            ctx.fail("plaintext found: %r" % o["secret_hits"])

    scenario("e7-control-baseline-tmpfile", setup=setup, calls=[Call([b"--timeout=30", b"alpha"], settle=0.3)],
             expect=expect, tags=("allow_secret_hits", "allow_leftovers", "control"))


baseline_stages_plaintext()


def scheduling_fails(name, tmpdir_setup, message):
    def setup(ctx):
        ctx.standard_store(names=(b"alpha",))
        tmpdir_setup(ctx)

    def expect(ctx, obs):
        o = obs[0]
        E.exit_ok(ctx, o)
        E.clipboard(ctx, o, ctx.value(b"alpha"))
        E.stderr_re(ctx, o, message(ctx))
        E.no_pending(ctx, o)

    def expect_port(ctx, obs):
        # D1: the port stages nothing in $TMPDIR, so its clear is scheduled as usual.
        o = obs[0]
        E.exit_ok(ctx, o)
        E.clipboard(ctx, o, ctx.value(b"alpha"))
        E.stderr(ctx, o, b"Clipboard will be cleared in 5s.\n")
        pending_cleaner(ctx, o)

    scenario(name, setup=setup, calls=[Call([b"--timeout=5", b"alpha"], settle=1)], expect=expect,
             expect_port=expect_port, tags=("d-row", "D1", "allow_leftovers"))


scheduling_fails("c12-schedule-fails-tmpdir-readonly", lambda ctx: os.chmod(ctx.path("tmp"), 0o500),
                 lambda ctx: rb"Warning: could not schedule clipboard clear: open " + ctx.root.pb("tmp").replace(b".", rb"\.")
                 + rb"/himitsu-bako-clear-[0-9]+: permission denied\n")

# ------------------------------------------------------------ C8: secrets/ unlistable or not a directory

UNUSABLE_CMDS = {"name": ([b"--timeout=0", b"alpha"], b""), "fzf": ([b"--timeout=0"], b""),
            "delete": ([b"-d"], b""), "rename": ([b"-r"], b"renamed\n"), "save": ([b"-s"], b"alpha\n")}


def unusable_secrets(label, make):
    for cmd, (argv, stdin) in UNUSABLE_CMDS.items():
        def setup(ctx, make=make):
            ctx.standard_store()
            ctx.clipboard(ctx.canary + b"-unusable")
            make(ctx)

        scenario("c8-secrets-%s-%s" % (label, cmd), setup=setup,
                 calls=[Call(argv, stdin=stdin, tools={"fzf": {"default": {"do": "select_name", "name_hex": b"alpha".hex()}}})],
                 expect=lambda ctx, obs, cmd=cmd, label=label: unusable_expect(ctx, obs[0], cmd, label), tags=("C8",))


def unusable_expect(ctx, o, cmd, label):
    if label == "unlistable-0300":
        if cmd == "save":
            # The baseline sets secrets/ to 0700 before listing: an ordinary overwrite.
            E.exit_ok(ctx, o)
            E.stderr(ctx, o, b'Secret name: Saved "alpha".\n')
            E.records(ctx, o, {b"alpha": ctx.canary + b"-unusable", b"bravo": ctx.value(b"bravo")})
            E.mode(ctx, o, b"store/secrets", "0700")
        else:
            E.exit_fail(ctx, o)
            E.stderr(ctx, o, E.err(b"no secrets saved yet"))
            E.unchanged(ctx, o)
    elif label == "regular-file":
        E.exit_fail(ctx, o)
        if cmd == "save":
            E.stderr(ctx, o, E.err(b"could not create store directory: mkdir " + ctx.root.pb("store/secrets") + b": not a directory"))
        else:
            E.stderr(ctx, o, E.err(b"no secrets saved yet"))
        E.unchanged(ctx, o)


def make_file(ctx):
    import shutil
    shutil.rmtree(ctx.secrets)
    ctx.write(ctx.secrets, b"not a directory\n")


unusable_secrets("unlistable-0300", lambda ctx: os.chmod(ctx.secrets, 0o300))
unusable_secrets("regular-file", make_file)

# ------------------------------------------------------------ C6: store location


def location(name, env, store_rel, *, cwd_rel=None, prefix_dirs=(), status=0, message=None, base_store=False, tags=(),
             shown=None):
    """Save with the given environment; the store must appear at store_rel
    (relative to the root) or the message is printed."""

    def setup(ctx):
        ctx.clipboard(ctx.canary)
        for d in prefix_dirs:
            os.makedirs(ctx.path(d), exist_ok=True)
        if store_rel:
            ctx.notes["store_dir"] = ctx.path(store_rel)

    def calls(ctx):
        e = {k: (v(ctx) if callable(v) else v) for k, v in env.items()}
        return [Call([b"-s"], stdin=b"loc\n", env=e, base_store=base_store, cwd=ctx.path(cwd_rel) if cwd_rel else None)]

    def expect(ctx, obs):
        o = obs[0]
        if status == 0 and E.protects(ctx):
            # The location shows all the same: its directories are made before the question.
            return E.first_save_refused(ctx, o, os.path.normpath(store_rel))
        E.status(ctx, o, "exit", status)
        if status == 0:
            ident = shown if shown is not None else os.path.normpath(ctx.root.pb(store_rel, "identity.txt"))
            E.stderr(ctx, o, b"Creating local age identity at " + ident + b'\nSecret name: Saved "loc".\n')
            E.records(ctx, o, {b"loc": ctx.canary})
        else:
            E.stderr(ctx, o, message(ctx))
            E.unchanged(ctx, o)

    scenario(name, setup=setup, calls=calls, expect=expect, tags=tuple(tags))


if IS_DARWIN:
    location("c6-default-macos", {}, "home/Library/Application Support/himitsu-bako")
    location("c6-macos-ignores-xdg", {"XDG_CONFIG_HOME": lambda ctx: ctx.root.pb("xdg")},
             "home/Library/Application Support/himitsu-bako")
else:
    location("c6-default-linux", {}, "home/.config/himitsu-bako")
    location("c6-linux-xdg", {"XDG_CONFIG_HOME": lambda ctx: ctx.root.pb("xdg")}, "xdg/himitsu-bako")
    location("c6-linux-xdg-empty", {"XDG_CONFIG_HOME": ""}, "home/.config/himitsu-bako")
    location("c6-linux-xdg-relative", {"XDG_CONFIG_HOME": "rel/xdg"}, None, status=1,
             message=lambda ctx: E.err(b"could not resolve user config directory: path in $XDG_CONFIG_HOME is relative"))
    location("c6-linux-xdg-trailing-slash", {"XDG_CONFIG_HOME": lambda ctx: ctx.root.pb("xdg") + b"//"}, "xdg/himitsu-bako")

location("c6-env-store", {"SECRET_STORE_DIR": lambda ctx: ctx.root.pb("custom", "st")}, "custom/st")
location("c6-env-store-relative", {"SECRET_STORE_DIR": "rel/st"}, "cwd/rel/st", shown=b"rel/st/identity.txt")
location("c6-env-store-relative-unclean", {"SECRET_STORE_DIR": "./rel//x/../st/"}, "cwd/rel/st", shown=b"rel/st/identity.txt")
location("c6-env-store-dot-dot", {"SECRET_STORE_DIR": lambda ctx: ctx.root.pb("a") + b"/./b/../c//"}, "a/c",
         prefix_dirs=("a/b",))
location("c6-env-store-empty-falls-back", {"SECRET_STORE_DIR": ""},
         "home/Library/Application Support/himitsu-bako" if IS_DARWIN else "home/.config/himitsu-bako")
location("c6-env-store-dash-relative", {"SECRET_STORE_DIR": "-dash/st"}, "cwd/-dash/st", tags=("A9",), shown=b"-dash/st/identity.txt")
location("c6-env-store-non-ascii", {"SECRET_STORE_DIR": lambda ctx: ctx.root.b + "/st\u00e9 \u2603".encode()}, "st\u00e9 \u2603")
location("c6-env-store-glob-chars", {"SECRET_STORE_DIR": lambda ctx: ctx.root.pb("g[a]b*?")}, "g[a]b*?", tags=("D7",))


def glob_store_reveal():
    """D7: the baseline reads the store path as a pattern when listing:
    g[a]b matches gab, not g[a]b."""

    def setup(ctx):
        ctx.standard_store(store=ctx.path("g[a]b"))
        ctx.notes["store_dir"] = ctx.path("g[a]b")

    def expect(ctx, obs):
        o = obs[0]
        if ctx.side == "baseline":
            E.exit_fail(ctx, o)
            E.stderr(ctx, o, E.err(b"no secrets saved yet"))
        else:
            E.exit_ok(ctx, o)
            E.stderr(ctx, o, b"")
            E.clipboard(ctx, o, ctx.value(b"alpha"))
            E.clipboard_writes(ctx, o, [ctx.value(b"alpha")])
            E.children(ctx, o, ["pbcopy"])

    def calls(ctx):
        return [Call([b"--timeout=0", b"alpha"], env={"SECRET_STORE_DIR": ctx.root.pb("g[a]b")}, base_store=False)]

    scenario("d7-glob-store-path-reveal", setup=setup, calls=calls, expect=expect, tags=("d-row", "D7"))


glob_store_reveal()


# ------------------------------------------------------------ class I: PATH or HOME taken away (SAFE-3)
# These run only inside an isolated build on Linux (main.py --class-i).

def path_gone(name, path_value, argv, stdin, message, children=()):
    def setup(ctx):
        ctx.standard_store()
        ctx.clipboard(ctx.canary)

    def calls(ctx):
        env = {"PATH": path_value}
        return [Call(argv, stdin=stdin, env=env, skip_safe4=True)]

    def expect(ctx, obs):
        o = obs[0]
        E.exit_fail(ctx, o)
        E.stderr(ctx, o, message(ctx))
        E.unchanged(ctx, o)
        E.children(ctx, o, list(children))

    scenario(name, setup=setup, calls=calls, expect=expect, tags=("class_i", "D2"), machines=("linux",))


# D9: without a PATH the port finds no age, and says so where the command first
# needs it (a reveal before its decryption, a save before its prompt); the
# baseline decrypts in-process and fails later on the clipboard tool.
AGE_MISSING = E.err(b"age is not installed. Install age, for example: brew install age, apt install age, or dnf install age")
path_gone("classi-path-unset-reveal", None, [b"--timeout=0", b"alpha"], b"",
          lambda ctx: E.NO_WRITER[ctx.side] if ctx.side == "baseline" else AGE_MISSING)
path_gone("classi-path-empty-reveal", "", [b"--timeout=0", b"alpha"], b"",
          lambda ctx: E.NO_WRITER[ctx.side] if ctx.side == "baseline" else AGE_MISSING)
path_gone("classi-path-unset-save", None, [b"-s"], b"x\n",
          lambda ctx: b"Secret name: " + E.NO_READER[ctx.side] if ctx.side == "baseline" else AGE_MISSING)
path_gone("classi-path-unset-fzf", None, [b"--timeout=0"], b"", lambda ctx: E.FZF_MISSING)
path_gone("classi-path-colon-only", ":", [b"--timeout=0", b"alpha"], b"",
          lambda ctx: E.NO_WRITER[ctx.side] if ctx.side == "baseline" else AGE_MISSING)


def home_gone(name, env, status, message=None, store_rel=None):
    def setup(ctx):
        ctx.clipboard(ctx.canary)
        if store_rel:
            ctx.notes["store_dir"] = ctx.path(store_rel)

    def calls(ctx):
        e = {k: (v(ctx) if callable(v) else v) for k, v in env.items()}
        return [Call([b"-s"], stdin=b"h\n", env=e, base_store=False, skip_safe4=True)]

    def expect(ctx, obs):
        o = obs[0]
        E.status(ctx, o, "exit", status)
        if status:
            E.stderr(ctx, o, message)
            E.unchanged(ctx, o)
        else:
            E.records(ctx, o, {b"h": ctx.canary})

    scenario(name, setup=setup, calls=calls, expect=expect, tags=("class_i",), machines=("linux",))


home_gone("classi-home-unset", {"HOME": None}, 1,
          E.err(b"could not resolve user config directory: neither $XDG_CONFIG_HOME nor $HOME are defined"))
home_gone("classi-home-empty", {"HOME": ""}, 1,
          E.err(b"could not resolve user config directory: neither $XDG_CONFIG_HOME nor $HOME are defined"))
home_gone("classi-home-unset-xdg-set", {"HOME": None, "XDG_CONFIG_HOME": lambda ctx: ctx.root.pb("xdg")}, 0,
          store_rel="xdg/himitsu-bako")
home_gone("classi-home-unset-store-set", {"HOME": None, "SECRET_STORE_DIR": lambda ctx: ctx.root.pb("st")}, 0, store_rel="st")


# ------------------------------------------------------------ Linux: a store path with invalid UTF-8 bytes
def invalid_utf8_store():
    def setup(ctx):
        ctx.clipboard(ctx.canary)
        ctx.notes["store_dir"] = os.fsdecode(ctx.root.b + b"/st\xff\xfe-x")

    def calls(ctx):
        return [Call([b"-s"], stdin=b"u\n", env={"SECRET_STORE_DIR": ctx.root.b + b"/st\xff\xfe-x"}, base_store=False),
                Call([b"--timeout=0", b"u"], env={"SECRET_STORE_DIR": ctx.root.b + b"/st\xff\xfe-x"}, base_store=False)]

    def expect(ctx, obs):
        s, r = obs
        E.exit_ok(ctx, s, 0)
        E.stderr(ctx, s, b"Creating local age identity at " + ctx.root.b + b"/st\xff\xfe-x/identity.txt\nSecret name: Saved \"u\".\n", 0)
        E.records(ctx, s, {b"u": ctx.canary}, 0)
        E.exit_ok(ctx, r, 1)
        E.clipboard(ctx, r, ctx.canary, 1)

    scenario("c6-env-store-invalid-utf8", setup=setup, calls=calls, expect=expect, machines=("linux",))


invalid_utf8_store()
