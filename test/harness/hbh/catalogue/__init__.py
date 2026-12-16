"""The scenario catalogue. Each module appends to SCENARIOS through `scenario`."""

import importlib
import pkgutil

from ..core import Call, Scenario

SCENARIOS: list[Scenario] = []


def scenario(name, setup=None, calls=None, expect=None, **kw):
    """Register a scenario; `calls` may be a list of Call or a function of ctx."""
    if any(s.name == name for s in SCENARIOS):
        raise ValueError("duplicate scenario " + name)
    if expect is None:
        raise ValueError("scenario %s has no expectations" % name)
    sc = Scenario(name=name, setup=setup or (lambda ctx: None),
                  calls=calls if callable(calls) else (lambda ctx, c=calls: c),
                  expect=expect or (lambda ctx, obs: None), **kw)
    SCENARIOS.append(sc)
    return sc


def load_all():
    for m in pkgutil.iter_modules(__path__):
        importlib.import_module(__name__ + "." + m.name)
    return list(SCENARIOS)
