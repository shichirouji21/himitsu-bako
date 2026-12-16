"""Q9 / E14: the binary driven through the pinned real fzf on a pseudo-terminal
the harness made, with substitute clipboard tools and a throwaway store."""

import os

from . import scenario
from ..core import Call
from ..runner import Step
from .. import expect as E

CLIP = ("pbcopy", "pbpaste", "wl-copy", "wl-paste", "xclip", "xsel")


def real_fzf_call(ctx, argv, query, extra_steps=(), stdin_after=None):
    # fzf is ready once it shows its match counter (3/3); after the query it shows 1/3.
    steps = [Step("wait_tty", rb"3/3", timeout=15),
             Step("send_tty", query),
             Step("wait_tty", rb"1/3", timeout=10),
             Step("send_tty", b"\r")]
    steps += list(extra_steps)
    return Call(argv, stdin=None, tty=True, subst=CLIP, allow_fzf=True, extra_path=(ctx.tools.fzf_dir,),
                env={"TERM": "xterm"}, steps=steps, deadline=30)


def setup(ctx):
    ctx.standard_store(names=(b"alpha", b"bravo", b"charlie"))


def reveal_expect(ctx, obs):
    o = obs[0]
    E.exit_ok(ctx, o)
    E.stdout(ctx, o, b"")
    E.clipboard(ctx, o, ctx.value(b"bravo"))
    E.unchanged(ctx, o)
    if o["tty_len"] == 0:
        ctx.fail("fzf drew nothing on the terminal")


scenario("q9-real-fzf-reveal", setup=setup,
         calls=lambda ctx: [real_fzf_call(ctx, [b"--timeout=0"], b"bravo")], expect=reveal_expect,
         tags=("serial", "pty"))


def delete_expect(ctx, obs):
    o = obs[0]
    E.exit_ok(ctx, o)
    E.stderr(ctx, o, b'Deleted "charlie".\n')
    E.tree_changes(ctx, o, removed=[rb"store/secrets/secret\.Fixt0003\.age"])


scenario("q9-real-fzf-delete", setup=setup,
         calls=lambda ctx: [real_fzf_call(ctx, [b"-d"], b"charlie")], expect=delete_expect, tags=("serial", "pty"))


def rename_expect(ctx, obs):
    o = obs[0]
    E.exit_ok(ctx, o)
    E.stderr(ctx, o, b'New secret name: Renamed "alpha" to "delta".\n')
    E.record_at(ctx, o, "store/secrets/secret.Fixt0001.age", b"delta", ctx.value(b"alpha"))


scenario("q9-real-fzf-rename", setup=setup,
         calls=lambda ctx: [real_fzf_call(ctx, [b"-r"], b"alpha",
                                          extra_steps=[Step("wait_stderr", rb"New secret name: $"),
                                                       Step("send_tty", b"delta\n")])],
         expect=rename_expect, tags=("serial", "pty"))


def cancel_expect(ctx, obs):
    o = obs[0]
    E.exit_fail(ctx, o)
    E.stderr(ctx, o, E.err(b"no secret selected"))
    E.unchanged(ctx, o)


scenario("q9-real-fzf-escape-cancels", setup=setup,
         calls=lambda ctx: [Call([b"--timeout=0"], stdin=None, tty=True, subst=CLIP, allow_fzf=True,
                                 extra_path=(ctx.tools.fzf_dir,), env={"TERM": "xterm"}, deadline=30,
                                 steps=[Step("wait_tty", rb"3/3", timeout=15), Step("send_tty", b"\x1b")])],
         expect=cancel_expect, tags=("serial", "pty"))
