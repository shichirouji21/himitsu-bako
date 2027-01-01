"""Smoke scenarios: the harness itself end to end on the simplest flows."""

import os

from . import scenario
from ..core import Call
from .. import expect as E


def _version(ctx, obs):
    o = obs[0]
    E.exit_ok(ctx, o)
    E.stdout(ctx, o, E.VERSION[ctx.side])
    E.stderr(ctx, o, b"")
    E.unchanged(ctx, o)
    E.no_children(ctx, o)


scenario("smoke-version", calls=[Call([b"--version"])], expect=_version)


def _save_setup(ctx):
    ctx.clipboard(ctx.canary + b"\nline two\n")


def _save(ctx, obs):
    o = obs[0]
    if E.protects(ctx):
        return E.first_save_refused(ctx, o)
    E.exit_ok(ctx, o)
    E.stdout(ctx, o, b"")
    E.stderr(ctx, o, b"Creating local age identity at " + ctx.root.pb("store", "identity.txt") + b"\n"
             b"Secret name: Saved \"alpha\".\n")
    E.records(ctx, o, {b"alpha": ctx.canary + b"\nline two\n"})
    E.children(ctx, o, ["pbpaste"])
    E.mode(ctx, o, b"store", "0700")
    E.mode(ctx, o, b"store/secrets", "0700")
    E.mode(ctx, o, b"store/identity.txt", "0600")
    E.mode(ctx, o, b"store/recipient.txt", "0600")
    E.new_identity_files(ctx)


scenario("smoke-save-new-store", setup=_save_setup, calls=[Call([b"-s"], stdin=b"alpha\n")], expect=_save)


def _reveal_setup(ctx):
    ctx.standard_store()


def _reveal(ctx, obs):
    o = obs[0]
    E.exit_ok(ctx, o)
    E.stdout(ctx, o, b"")
    E.stderr(ctx, o, b"")
    E.clipboard(ctx, o, ctx.value(b"bravo"))
    E.unchanged(ctx, o)
    E.children(ctx, o, ["pbcopy"])


# macOS: the frameworks that the program is linked with add this variable to an environment that lacks it. Every other
# scenario shows that no child finds it then (core.age_child_problems); here the user has it, with a value of its form.
GIVEN = b"0x%X:0x1:0xE" % os.getuid()


def _given(ctx, obs):
    _reveal(ctx, obs)
    for c in obs[0]["children"]:
        if c["env_delta"]:
            ctx.fail("%s's environment differs from the command's: %r" % (c["tool"], c["env_delta"]))


scenario("smoke-variable-of-the-frameworks-given", setup=_reveal_setup, expect=_given, machines=("darwin",), sides=("port",),
         calls=[Call([b"--timeout=0", b"bravo"], env={"__CF_USER_TEXT_ENCODING": GIVEN})])
scenario("smoke-reveal-by-name", setup=_reveal_setup, calls=[Call([b"--timeout=0", b"bravo"])], expect=_reveal)
