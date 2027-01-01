"""E3: the argument grammar (C1) compared on generated argument lists.

A fixed-seed generator draws argument lists from the token space C1 names
(single- and double-dash spellings, `=` and separate values, boolean forms,
base-prefixed and underscore integers, `--`, `-`, joined positionals, RTS
look-alikes, undefined and malformed flags) against three store states. Each
run's outcome is put into a C1 class by the texts of the baseline; an outcome
in no class fails the scenario. Under --compare both binaries must agree in
every field, and main.py reports how many cases reached each class: a class
with none fails the run.

No list contains the baseline's hidden entry (checked below). Names never
match a record and fzf cancels, so no reveal succeeds and nothing schedules a
clear; save meets end of input at its prompt."""

import random
import re

from . import scenario
from ..core import Call

SEED = 20261216
CASES = 240

FLAG_TOKENS = [
    "-s", "--s", "-save", "--save", "-d", "--delete", "-delete", "-r", "--r", "--rename",
    "-h", "--h", "-help", "--help", "-version", "--version",
    "--save=true", "--save=false", "-s=1", "-s=0", "--delete=T", "--rename=F", "-d=t", "--save=yes",
    "-x", "--bogus", "-sd", "---s", "-=x", "--=", "--timeout=", "-timeout=x",
]
TIMEOUT_VALUES = ["0", "-1", "00", "0x0", "0_0", "-0", "010", "0x10", "1_000", "abc", "", "9223372036854775808", "-0b1"]
NAMES = ["ghost", "a b", "+RTS", "-RTS", "--RTS", "-", "x\ty", "ghost two", "\xffname"]

CLASSES = ["help", "version", "flag-error", "choose-one-action", "negative-timeout", "action-with-name",
           "no-secrets", "name-validation", "not-found", "fzf-cancel", "save-prompt"]

for t in FLAG_TOKENS + TIMEOUT_VALUES + NAMES:
    assert "clear" not in t.lower(), t  # never the baseline's hidden --clear-after entry


def draw(rng):
    argv = []
    for _ in range(rng.randint(0, 4)):
        k = rng.random()
        if k < 0.45:
            argv.append(rng.choice(FLAG_TOKENS))
        elif k < 0.65:
            v = rng.choice(TIMEOUT_VALUES)
            if rng.random() < 0.5:
                argv.append(rng.choice(["-timeout=", "--timeout="]) + v)
            else:
                argv += [rng.choice(["-timeout", "--timeout"]), v]
        elif k < 0.75:
            argv.append("--")
        else:
            argv.append(rng.choice(NAMES))
    return [a.encode("utf-8", "surrogateescape") if "\xff" not in a else a.encode("latin-1") for a in argv]


PATTERNS = [
    ("help", rb"Usage: "),
    ("flag-error", rb"(flag provided but not defined|invalid value|invalid boolean value|flag needs an argument|bad flag syntax)"),
    ("choose-one-action", rb"Error: choose only one action\n$"),
    ("negative-timeout", rb"Error: --timeout must not be negative\n$"),
    ("action-with-name", rb"Error: -[sdr] does not accept a secret name\n$"),
    ("no-secrets", rb"Error: no secrets saved yet\n$"),
    ("save-prompt", rb"Error: this needs a terminal: the program asks whether to make a backup [^\n]*\n$"),  # macOS: a first save's first question
    ("name-validation", rb"Error: secret name must not (be empty|contain tabs or newlines)\n$"),
    ("not-found", rb'Error: secret ".*" was not found\n$'),
    ("fzf-cancel", rb"Error: no secret selected\n$"),
]


def classify(o, argv):
    out, err, status = o["stdout"], o["stderr"], o["status"]
    if status == ["exit", 0] and re.fullmatch(rb"himitsu-bako \d+\.\d+\.\d+\n", out) and err == b"":
        return "version"
    if status == ["exit", 0] and err.startswith(b"Usage: ") and out == b"":
        return "help"
    if b"Secret name: " in err and status == ["exit", 1]:
        return "save-prompt"
    for name, pat in PATTERNS[1:]:
        if status == ["exit", 1] and re.search(pat, err, re.S):
            return name
    return None


def case(i, argv, state):
    def setup(ctx):
        if state == "standard":
            ctx.standard_store()
        elif state == "identity-only":
            ctx.make_store(ctx.ident.file_bytes)
        ctx.clipboard(ctx.canary)

    def expect(ctx, obs):
        o = obs[0]
        cls = classify(o, argv)
        o["c1_class"] = cls
        if cls is None:
            ctx.fail("outcome in no C1 class: status %r stdout %r stderr %r" % (o["status"], o["stdout"][:200],
                                                                               o["stderr"][:300]))
        if o["clipboard_writes"]:
            ctx.fail("a generated argument list revealed a secret")

    scenario("c1-gen-%03d" % i, setup=setup,
             calls=[Call(argv, stdin=b"", tools={"fzf": {"default": {"do": "exit", "code": 130}}})],
             expect=expect, tags=("E3", "c1-gen"), note=repr(argv) + " " + state)


_rng = random.Random(SEED)
for _i in range(CASES):
    case(_i, draw(_rng), _rng.choice(["standard", "none", "identity-only"]))
