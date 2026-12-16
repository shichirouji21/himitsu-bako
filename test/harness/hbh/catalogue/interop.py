"""E4: interoperability. Every chain uses both binaries: the store and its
identity are created by one side, a writer saves, updates, renames and
deletes, and a reader reveals, for each choice of creator, writer and reader
in {baseline, port}. After every call the harness's own reader (the pinned
age, by absolute path) recovers every record: names and value bytes are
compared, never ciphertext. A 1 MiB value travels the same way."""

from . import scenario
from ..core import Call
from .. import expect as E

SIDES = {"B": "baseline", "P": "port"}


def pick(name):
    return {"fzf": {"default": {"do": "select_name", "name_hex": name.hex()}}}


def chain(c, w, r):
    creator, writer, reader = SIDES[c], SIDES[w], SIDES[r]

    def values(ctx):
        v1, v2, v3 = ctx.canary + b"-v1", ctx.canary + b"-v2", ctx.canary + b"-v3"
        unit = ctx.canary + b"-big-"
        big = (unit * (2 ** 20 // len(unit) + 1))[: 2 ** 20]
        return v1, v2, v3, big

    def setup(ctx):
        ctx.clipboard(values(ctx)[0])

    def calls(ctx):
        v1, v2, v3, big = values(ctx)

        def then_clip(value):
            return lambda: ctx.clipboard(value)

        return [
            Call([b"-s"], stdin=b"alpha\n", by=creator, after_exit=then_clip(v2)),      # 0 store, identity, alpha=v1
            Call([b"-s"], stdin=b"bravo\n", by=writer, after_exit=then_clip(v3)),       # 1 bravo=v2
            Call([b"-s"], stdin=b"alpha\n", by=writer, after_exit=then_clip(big)),      # 2 alpha=v3 (update)
            Call([b"-s"], stdin=b"big\n", by=writer, deadline=60),                      # 3 big=1 MiB
            Call([b"--timeout=0", b"alpha"], by=reader),                                # 4
            Call([b"--timeout=0", b"bravo"], by=reader),                                # 5
            Call([b"--timeout=0", b"big"], by=reader, deadline=60),                     # 6
            Call([b"-r"], stdin=b"charlie\n", by=writer, tools=pick(b"bravo")),         # 7 bravo -> charlie
            Call([b"--timeout=0", b"charlie"], by=reader),                              # 8
            Call([b"--timeout=0", b"bravo"], by=reader),                                # 9 not found
            Call([b"-d"], by=writer, tools=pick(b"alpha")),                             # 10 delete alpha
            Call([b"--timeout=0"], by=reader, tools=pick(b"charlie")),                  # 11 through fzf
            Call([b"--timeout=0", b"alpha"], by=reader),                                # 12 not found
        ]

    def expect(ctx, obs):
        v1, v2, v3, big = values(ctx)
        if len(obs) != 13:
            ctx.fail("%d observations, expected 13" % len(obs))
            return
        stores = [
            {b"alpha": v1},
            {b"alpha": v1, b"bravo": v2},
            {b"alpha": v3, b"bravo": v2},
        ] + [{b"alpha": v3, b"bravo": v2, b"big": big}] * 4 \
          + [{b"alpha": v3, b"charlie": v2, b"big": big}] * 3 \
          + [{b"charlie": v2, b"big": big}] * 3
        for i, o in enumerate(obs):
            E.records(ctx, o, stores[i], i)
            if i in (9, 12):
                E.exit_fail(ctx, o, i)
                E.stderr(ctx, o, E.err(b'secret "%s" was not found' % (b"bravo" if i == 9 else b"alpha")), i)
            else:
                E.exit_ok(ctx, o, i)
        for i, want in ((4, v3), (5, v2), (6, big), (8, v2), (11, v2)):
            E.clipboard(ctx, obs[i], want, i)
        # The identity the creator made stays the store's identity throughout.
        ids = {o["tree"].get(b"store/identity.txt", {}).get("sha256") for o in obs}
        if len(ids) != 1 or None in ids:
            ctx.fail("identity.txt changed along the chain: %r" % ids)

    scenario("e4-chain-c%s-w%s-r%s" % (c, w, r), setup=setup, calls=calls, expect=expect, sides=("interop",),
             tags=("E4",))


for c in "BP":
    for w in "BP":
        for r in "BP":
            chain(c, w, r)
