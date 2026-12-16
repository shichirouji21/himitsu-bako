"""C1, C2, C3: argument grammar, precedence, streams and the flag package's
messages. Expected texts follow the baseline source and Go's flag package."""

from . import scenario
from ..core import Call
from .. import expect as E

S = E.err  # Error: <text>\n


def simple(name, argv, *, store=False, status=0, stdout=b"", stderr=b"", stderr_port=None,
           children=(), unchanged=True, stdin=b"", env=None, settle=0.0, clipboard=None, tags=(), note=""):
    """A one-call scenario with fully stated expectations. `stderr` may be a
    function of the side (for texts that differ by an allowed D-row)."""

    def setup(ctx):
        if store:
            ctx.standard_store()

    def expect(ctx, obs):
        o = obs[0]
        E.status(ctx, o, "exit", status)
        E.stdout(ctx, o, stdout(ctx) if callable(stdout) else stdout)
        want = stderr(ctx) if callable(stderr) else stderr
        E.stderr(ctx, o, want)
        E.children(ctx, o, list(children))
        if unchanged:
            E.unchanged(ctx, o)
        if clipboard is not None:
            E.clipboard(ctx, o, clipboard(ctx))

    scenario(name, setup=setup, calls=[Call(argv, stdin=stdin, env=env, settle=settle)], expect=expect,
             tags=tuple(tags), note=note)


usage = lambda ctx: E.usage(ctx.side)  # noqa: E731


def ferr(line):
    return lambda ctx: E.flag_error(ctx.side, line)


# --- help and version, and their precedence
for i, argv in enumerate([[b"-h"], [b"--help"], [b"-help"], [b"--h"], [b"-h=true"], [b"-h", b"-v"],
                          [b"-h", b"-s", b"-d"], [b"--timeout=-5", b"-h"], [b"-v", b"-h"]]):
    simple("cli-help-%d" % i, argv, stderr=usage, note="help wins: " + b" ".join(argv).decode())

for i, argv in enumerate([[b"-v"], [b"--version"], [b"-version"], [b"-v=true"], [b"-h=false", b"-v"],
                          [b"-v", b"-s", b"-d"], [b"-v", b"--timeout=-1"], [b"-v", b"some", b"name"]]):
    simple("cli-version-%d" % i, argv, stdout=lambda ctx: E.VERSION[ctx.side],
           note="version: " + b" ".join(argv).decode())

# --- action and timeout checks, in the baseline's order
simple("cli-two-actions", [b"-s", b"-d"], status=1, stderr=S(b"choose only one action"))
simple("cli-three-actions", [b"-s", b"-d", b"-r"], status=1, stderr=S(b"choose only one action"))
simple("cli-two-actions-before-timeout", [b"-s", b"-r", b"--timeout=-1"], status=1, stderr=S(b"choose only one action"))
simple("cli-negative-timeout", [b"--timeout=-1", b"-s"], status=1, stderr=S(b"--timeout must not be negative"))
simple("cli-negative-timeout-next-arg", [b"--timeout", b"-3"], status=1, stderr=S(b"--timeout must not be negative"))
simple("cli-save-with-name", [b"-s", b"x"], status=1, stderr=S(b"-s does not accept a secret name"))
simple("cli-delete-with-name", [b"-d", b"x"], status=1, stderr=S(b"-d does not accept a secret name"))
simple("cli-rename-with-name", [b"-r", b"x", b"y"], status=1, stderr=S(b"-r does not accept a secret name"))
simple("cli-repeated-action-is-one", [b"-s", b"-s", b"x"], status=1, stderr=S(b"-s does not accept a secret name"))
simple("cli-action-false-then-name", [b"-s=false", b"--timeout=0", b"ghost"], store=True, status=1,
       stderr=S(b'secret "ghost" was not found'))

# --- flag package errors: library line, usage, Error: line
simple("cli-undefined-flag", [b"--bogus"], status=1, stderr=ferr(b"flag provided but not defined: -bogus"))
simple("cli-undefined-single-dash", [b"-x"], status=1, stderr=ferr(b"flag provided but not defined: -x"))
simple("cli-undefined-after-good", [b"--timeout=0", b"--nope=1"], status=1, stderr=ferr(b"flag provided but not defined: -nope"))
simple("cli-bad-syntax-3-dashes", [b"---x"], status=1, stderr=ferr(b"bad flag syntax: ---x"))
simple("cli-bad-syntax-dash-equals", [b"-=x"], status=1, stderr=ferr(b"bad flag syntax: -=x"))
simple("cli-bad-syntax-dashdash-equals", [b"--=x"], status=1, stderr=ferr(b"bad flag syntax: --=x"))
simple("cli-timeout-needs-arg", [b"--timeout"], status=1, stderr=ferr(b"flag needs an argument: -timeout"))
simple("cli-timeout-suffix", [b"--timeout=5s"], status=1, stderr=ferr(b'invalid value "5s" for flag -timeout: parse error'))
simple("cli-timeout-empty", [b"--timeout="], status=1, stderr=ferr(b'invalid value "" for flag -timeout: parse error'))
simple("cli-timeout-space", [b"--timeout= 5"], status=1, stderr=ferr(b'invalid value " 5" for flag -timeout: parse error'))
simple("cli-timeout-range", [b"--timeout=99999999999999999999"], status=1,
       stderr=ferr(b'invalid value "99999999999999999999" for flag -timeout: value out of range'))
simple("cli-timeout-float", [b"-timeout", b"1.5"], status=1, stderr=ferr(b'invalid value "1.5" for flag -timeout: parse error'))
simple("cli-timeout-bad-underscore", [b"--timeout=1__0"], status=1, stderr=ferr(b'invalid value "1__0" for flag -timeout: parse error'))
simple("cli-bool-bad-value", [b"-s=maybe"], status=1, stderr=ferr(b'invalid boolean value "maybe" for -s: parse error'))
simple("cli-bool-bad-value-long", [b"--delete=yes"], status=1, stderr=ferr(b'invalid boolean value "yes" for -delete: parse error'))
simple("cli-bool-empty-value", [b"-v="], status=1, stderr=ferr(b'invalid boolean value "" for -v: parse error'))

# --- accepted forms (observed through what the command then does)
for i, (argv, n) in enumerate([
        ([b"--timeout=0x0"], 0), ([b"--timeout=00"], 0), ([b"--timeout=0b0"], 0), ([b"--timeout=0o0"], 0),
        ([b"-timeout=0"], 0), ([b"-timeout", b"0"], 0), ([b"--timeout", b"0"], 0), ([b"--timeout=+0"], 0),
        ([b"--timeout=-0"], 0), ([b"--timeout=0_0"], 0), ([b"--timeout=0X0"], 0)]):
    simple("cli-timeout-zero-form-%d" % i, argv + [b"bravo"], store=True, children=["pbcopy"],
           clipboard=lambda ctx: ctx.value(b"bravo"), note="timeout parses to 0: " + argv[-1].decode())

for i, (argv, secs) in enumerate([([b"--timeout=010"], 8), ([b"--timeout=0x2"], 2), ([b"--timeout=0_1"], 1),
                                  ([b"--timeout=+1"], 1), ([b"--timeout=1_0"], 10), ([b"--timeout=0b11"], 3)]):
    simple("cli-timeout-value-%d" % i, argv + [b"bravo"], store=True, children=["pbcopy", "pbpaste", "pbcopy"],
           stderr=b"Clipboard will be cleared in %ds.\n" % secs, settle=secs + 12,
           clipboard=lambda ctx: b"", note="timeout value %s = %d" % (argv[0].decode(), secs))

simple("cli-bool-forms", [b"-d=false", b"--rename=false", b"-save=FALSE", b"--timeout=0", b"bravo"], store=True,
       children=["pbcopy"], clipboard=lambda ctx: ctx.value(b"bravo"))
simple("cli-bool-true-forms", [b"-v=1"], stdout=lambda ctx: E.VERSION[ctx.side])
simple("cli-bool-T", [b"--version=T"], stdout=lambda ctx: E.VERSION[ctx.side])
simple("cli-last-timeout-wins", [b"--timeout=-1", b"--timeout=0", b"bravo"], store=True, children=["pbcopy"],
       clipboard=lambda ctx: ctx.value(b"bravo"))

# --- positionals: the first positional ends the flags; words join with one space
simple("cli-flags-after-name", [b"bravo", b"--timeout=0"], store=True, status=1,
       stderr=S(b'secret "bravo --timeout=0" was not found'))
simple("cli-terminator", [b"--timeout=0", b"--", b"-s"], store=True, status=1, stderr=S(b'secret "-s" was not found'))
simple("cli-terminator-then-terminator", [b"--timeout=0", b"--", b"--"], store=True, status=1, stderr=S(b'secret "--" was not found'))
simple("cli-dash-is-name", [b"--timeout=0", b"-"], store=True, status=1, stderr=S(b'secret "-" was not found'))
simple("cli-dash-then-flag", [b"--timeout=0", b"-", b"-s"], store=True, status=1, stderr=S(b'secret "- -s" was not found'))
simple("cli-words-joined", [b"--timeout=0", b"al", b"pha"], store=True, status=1, stderr=S(b'secret "al pha" was not found'))
simple("cli-empty-words-joined", [b"--timeout=0", b"", b"bravo", b""], store=True, status=1, stderr=S(b'secret " bravo " was not found'))
simple("cli-rts-words-are-names", [b"--timeout=0", b"+RTS", b"-N2", b"-RTS", b"bravo", b"--RTS"], store=True, status=1,
       stderr=S(b'secret "+RTS -N2 -RTS bravo --RTS" was not found'))
simple("cli-rts-first", [b"+RTS", b"-V", b"-RTS"], store=True, status=1, stderr=S(b'secret "+RTS -V -RTS" was not found'))
simple("cli-rts-only", [b"--RTS"], status=1, stderr=ferr(b"flag provided but not defined: -RTS"))
simple("cli-ghcrts-ignored", [b"--timeout=0", b"bravo"], store=True, env={"GHCRTS": "-N2 -V -?"}, children=["pbcopy"],
       clipboard=lambda ctx: ctx.value(b"bravo"))
simple("cli-ghcrts-version", [b"--version"], env={"GHCRTS": "--info"}, stdout=lambda ctx: E.VERSION[ctx.side])

# --- names given as arguments: store checks come before name validation
simple("cli-empty-name-no-store", [b""], status=1, stderr=S(b"no secrets saved yet"))
simple("cli-empty-name-with-store", [b""], store=True, status=1, stderr=S(b"secret name must not be empty"))
simple("cli-tab-name", [b"a\tb"], store=True, status=1, stderr=S(b"secret name must not contain tabs or newlines"))
simple("cli-newline-name", [b"a\nb"], store=True, status=1, stderr=S(b"secret name must not contain tabs or newlines"))
simple("cli-cr-name", [b"ab\r"], store=True, status=1, stderr=S(b"secret name must not contain tabs or newlines"))
simple("cli-joined-tab", [b"a", b"\tb"], store=True, status=1, stderr=S(b"secret name must not contain tabs or newlines"))
