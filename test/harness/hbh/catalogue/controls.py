"""Harness controls in the catalogue: SAFE-4 refusals. Each refusal control
runs `--version` so that, were the check ever to let it through, the binary
would still touch nothing."""

import os

from . import scenario
from ..core import Call


def refusal(name, make_call):
    def expect(ctx, obs):
        o = obs[0]
        if "refused" not in o or "SAFE-4" not in o["refused"]:
            ctx.fail("expected a SAFE-4 refusal, got %r" % {k: o.get(k) for k in ("refused", "status")})

    scenario("control-safe4-" + name, calls=lambda ctx: [make_call(ctx)], expect=expect,
             tags=("expect_refusal", "control"))


refusal("path-entry-outside", lambda ctx: Call([b"--version"], path_override=b"/usr/bin:" + ctx.root.pb("sub", "bin")))
refusal("path-entry-sibling", lambda ctx: (os.makedirs(ctx.root.p("..", "outside-" + os.path.basename(ctx.root.path)), exist_ok=True),
                                           Call([b"--version"], extra_path=(os.path.join(os.path.dirname(ctx.root.path), "outside-" + os.path.basename(ctx.root.path)),)))[1])
refusal("relative-entry-escaping", lambda ctx: Call([b"--version"], path_override=b"../../.." + b":" + ctx.root.pb("sub", "bin")))
refusal("home-outside", lambda ctx: Call([b"--version"], env={"HOME": "/"}))
refusal("tmpdir-outside", lambda ctx: Call([b"--version"], env={"TMPDIR": "/tmp"}))
refusal("store-outside", lambda ctx: Call([b"--version"], env={"SECRET_STORE_DIR": "/nonexistent/store"}))
refusal("display-real", lambda ctx: Call([b"--version"], env={"DISPLAY": ":0"}))
refusal("wayland-real", lambda ctx: Call([b"--version"], env={"WAYLAND_DISPLAY": "wayland-1"}))
refusal("session-variable", lambda ctx: Call([b"--version"], env={"DBUS_SESSION_BUS_ADDRESS": "unix:path=/run/user/1000/bus"}))
