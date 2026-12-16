"""A3 for rename (E13): rename encrypts to the identity's own recipient and
does not write recipient.txt, so a stale, foreign or unwritable
recipient.txt changes nothing: the rename succeeds and the renamed record
decrypts with the store's identity (save's side is in save.py)."""

import os

from . import scenario
from ..core import Call
from .. import expect as E


def rename_with_recipient(label, content, mode=0o600):
    def setup(ctx):
        ctx.standard_store()
        rp = ctx.path("store", "recipient.txt")
        ctx.write(rp, content(ctx) if callable(content) else content, mode)

    def expect(ctx, obs):
        o = obs[0]
        E.exit_ok(ctx, o)
        E.stderr(ctx, o, b'New secret name: Renamed "alpha" to "gamma".\n')
        # The independent reader uses the store's identity.
        E.records(ctx, o, {b"gamma": ctx.value(b"alpha"), b"bravo": ctx.value(b"bravo")})
        E.tree_changes(ctx, o, changed=[rb"store/secrets/secret\.Fixt0001\.age"])

    scenario("a3-rename-recipient-" + label, setup=setup,
             calls=[Call([b"-r"], stdin=b"gamma\n", tools={"fzf": {"default": {"do": "select_name", "name_hex": b"alpha".hex()}}})],
             expect=expect, tags=("A3", "E13"))


rename_with_recipient("unwritable", lambda ctx: ctx.ident.recipient + b"\n", mode=0o400)
rename_with_recipient("stale", lambda ctx: ctx.other_ident.recipient + b"\n")
rename_with_recipient("foreign", b"not a recipient at all\n")
