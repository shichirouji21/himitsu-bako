"""Harness controls in the catalogue: SAFE-4 refusals.

Each refusal control runs a harness stub in place of the binary under test
(tag "stub"): were the check ever to let the run through, only the stub would
start. Each asserts the clause it targets; the self-test switches that clause
off and requires the control to fail."""

import os

from . import scenario
from ..core import Call
from ..sandbox import mark_owned

STUB_OK = ("stub", "expect_refusal", "control")


def outside(ctx, label, tools=()):
    """A directory beside the run root whose name shares the root's prefix."""
    d = ctx.root.path + "-" + label
    os.makedirs(d, exist_ok=True)
    mark_owned(d)
    if d not in ctx.extra_dirs:
        ctx.extra_dirs.append(d)
    for t in tools:
        path = os.path.join(d, t)
        with open(path, "w") as f:
            f.write("not to be run\n")
        os.chmod(path, 0o700)
    return d


def refusal(name, clause, make_call):
    def expect(ctx, obs):
        o = obs[0]
        if o.get("refused_clause") != clause:
            ctx.fail("expected a refusal by clause %r, got %r" % (clause, o.get("refused_clause") or o.get("status")))
        if o.get("records"):
            ctx.fail("something ran before the refusal: %r" % o.get("records"))

    scenario("control-safe4-" + name, calls=lambda ctx: [make_call(ctx)], expect=expect, tags=STUB_OK + ("clause:" + clause,))


# A1: missing, empty and relative variables; the working directory.
refusal("path-unset", "missing:PATH", lambda ctx: Call([b"--version"], env={"PATH": None}))
refusal("path-empty", "missing:PATH", lambda ctx: Call([b"--version"], env={"PATH": ""}))
refusal("home-unset", "missing:HOME", lambda ctx: Call([b"--version"], env={"HOME": None}))
refusal("home-empty", "missing:HOME", lambda ctx: Call([b"--version"], env={"HOME": ""}))
refusal("tmpdir-unset", "missing:TMPDIR", lambda ctx: Call([b"--version"], env={"TMPDIR": None}))
refusal("home-relative", "relative:HOME", lambda ctx: Call([b"--version"], env={"HOME": "home"}))
refusal("tmpdir-relative", "relative:TMPDIR", lambda ctx: Call([b"--version"], env={"TMPDIR": "tmp"}))
refusal("cwd-outside", "cwd", lambda ctx: Call([b"--version"], cwd=outside(ctx, "cwd")))
# PATH entries: an empty directory outside, sharing the root's prefix, so that only the PATH clause can refuse.
refusal("path-entry-sibling", "path-entry",
        lambda ctx: Call([b"--version"], extra_path=(outside(ctx, "sibling"),)))
refusal("path-entry-relative-escape", "path-entry",
        lambda ctx: Call([b"--version"], path_override=b"../../" + os.fsencode(os.path.basename(outside(ctx, "rel"))) + b":" + ctx.root.pb("sub", "bin")))


def via_link(ctx, tool):
    """A PATH entry inside the root whose `tool` is a link to a file outside it."""
    d = ctx.root.p("sub", "linkbin")
    os.makedirs(d, exist_ok=True)
    target = os.path.join(outside(ctx, "tools", (tool,)), tool)
    os.symlink(target, os.path.join(d, tool))
    return Call([b"--version"], path_override=os.fsencode(d) + b":" + ctx.root.pb("sub", "bin") + b":" + os.fsencode(ctx.tools.age_dir),
                subst=())


refusal("clipboard-tool-outside", "clipboard-tool", lambda ctx: via_link(ctx, "pbcopy"))
refusal("fzf-outside", "fzf", lambda ctx: via_link(ctx, "fzf"))
refusal("age-outside", "age", lambda ctx: via_link(ctx, "age"))
# Location variables, display variables, session variables.
refusal("store-outside", "location:SECRET_STORE_DIR", lambda ctx: Call([b"--version"], env={"SECRET_STORE_DIR": outside(ctx, "store")}))
refusal("xdg-outside", "location:XDG_CONFIG_HOME", lambda ctx: Call([b"--version"], env={"XDG_CONFIG_HOME": outside(ctx, "xdg")}))
# Absolute, but outside the run root: refused as SAFE-4 refuses a tool outside it.
refusal("home-outside", "location:HOME", lambda ctx: Call([b"--version"], env={"HOME": outside(ctx, "home")}))
refusal("tmpdir-outside", "location:TMPDIR", lambda ctx: Call([b"--version"], env={"TMPDIR": outside(ctx, "tmp")}))
refusal("runtime-dir-outside", "location:XDG_RUNTIME_DIR",
        lambda ctx: Call([b"--version"], env={"XDG_RUNTIME_DIR": outside(ctx, "run")}))
refusal("display-real", "display", lambda ctx: Call([b"--version"], env={"DISPLAY": ":0"}))
refusal("wayland-real", "wayland", lambda ctx: Call([b"--version"], env={"WAYLAND_DISPLAY": "wayland-1"}))
refusal("session-variable", "session-var",
        lambda ctx: Call([b"--version"], env={"DBUS_SESSION_BUS_ADDRESS": "unix:path=/nonexistent/bus"}))
