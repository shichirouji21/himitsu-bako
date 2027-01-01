"""Expectation helpers. Expected values come from the contract
(docs/contract.md) and the baseline's source text, written here by hand."""

from __future__ import annotations

import os
import re
import sys
import unicodedata

from .core import Ctx, sha

IS_DARWIN = sys.platform == "darwin"

# ------------------------------------------------------------------ texts

USAGE_BODY = (
    b"\n"
    b"With no argument, reveal a saved secret with fzf.\n"
    b"  name           Reveal the exact secret name without fzf.\n"
    b"  -s, --save     Save the current clipboard as an encrypted secret.\n"
    b"  -d, --delete   Delete a secret with fzf.\n"
    b"  -r, --rename   Rename a secret with fzf.\n"
    b"  --timeout=N    Clear the clipboard N seconds after reveal (default 30, 0 disables).\n"
    b"%s"
    b"  -v, --version  Print version and exit.\n"
    b"  -h, --help     Show this help.\n"
    b"\n"
    b"Environment variables:\n"
    b"  SECRET_STORE_DIR  Override the encrypted secret store directory.\n"
)


# The commands on the identity, which only macOS has.
USAGE_IDENTITY = (
    b"  --migrate      Protect the store's identity with this Mac's Secure Enclave.\n"
    b"  --backup FILE  Write a backup of the identity, encrypted with a passphrase.\n"
    b"  --restore FILE Restore the identity from such a backup.\n"
)


def usage(side: str, prog: bytes = b"himitsu-bako") -> bytes:
    if side in ("port", "protected"):
        return (b"Usage: " + os.path.basename(prog) + b" [--timeout=N] [-s|-d|-r|name]\n"
                + USAGE_BODY % (USAGE_IDENTITY if side == "protected" or IS_DARWIN else b""))
    return b"Usage: " + prog + b" [-s|-d|-r|name] [--timeout=N]\n" + USAGE_BODY % b""


NEEDS_TERMINAL = (b"this needs a terminal: the program asks whether to make a backup of the identity first. "
                  b"No identity was created or changed")


def protects(ctx) -> bool:
    """Whether this binary makes protected identities: the product on macOS. Its first save asks on a terminal, and
    nobody can answer macOS's own question in a test. So a scenario with a first save shows there that it is refused
    (first_save_refused); what it shows on Linux is shown for protected stores by catalogue/protected.py."""
    return IS_DARWIN and ctx.side == "port"


def first_save_refused(ctx: Ctx, o: dict, store: str = "store", call=0):
    """The store's directories are where they belong, and nothing else was made, asked or started."""
    exit_fail(ctx, o, call)
    stdout(ctx, o, b"", call)
    stderr(ctx, o, err(NEEDS_TERMINAL), call)
    s = os.fsencode(store)
    for d in (s, s + b"/secrets"):
        mode(ctx, o, d, "0700", call)
    parents = {os.path.dirname(s)}
    while b"/" in max(parents, key=len) and os.path.dirname(min(parents, key=len)) not in parents | {b""}:
        parents.add(os.path.dirname(min(parents, key=len)))
    more = [p for p in o["diff"]["added"] if p not in {s, s + b"/secrets"} | parents]
    if more or o["diff"]["removed"]:
        ctx.fail("call %d: a refused first save made %r, removed %r" % (call, more, o["diff"]["removed"]))
    children(ctx, o, [], call, ignore=())


def no_identity(store: bytes) -> bytes:
    """macOS: one text for every command in a store that has records and no identity."""
    return err(b"the store " + goq(store) + b" contains secrets and no identity; put its identity file back, or restore a backup of it "
               b"with himitsu-bako --restore FILE")


def flag_error(side: str, line: bytes) -> bytes:
    """Go flag: the library line, the usage, then the Error: line."""
    return line + b"\n" + usage(side) + b"Error: " + line + b"\n"


VERSION = {"baseline": b"himitsu-bako 1.1.0\n", "port": b"himitsu-bako 2.0.3\n"}

FZF_MISSING = b"Error: fzf is not installed. Install fzf, for example: brew install fzf, apt install fzf, or dnf install fzf\n"
NO_READER = {
    "baseline": b"Error: no clipboard reader found. Install pbpaste, wl-paste, xclip, xsel, or run from Windows with powershell.exe available\n",
    "port": b"Error: no clipboard reader found. Install pbpaste, wl-paste, xclip, or xsel\n",
}
NO_WRITER = {
    "baseline": b"Error: no clipboard writer found. Install pbcopy, wl-copy, xclip, xsel, or run from Windows with powershell.exe/clip.exe available\n",
    "port": b"Error: no clipboard writer found. Install pbcopy, wl-copy, xclip, or xsel\n",
}


# The C library of the port under test (main.py --libc) and its words for ELOOP: the port prints the
# system's own description of an error (D8). "system" is glibc's and macOS's, and that of 1.1.0; a
# program linked statically against musl has musl's.
PORT_LIBC = "system"
ELOOP = {"system": b"too many levels of symbolic links", "musl": b"symbolic link loop"}


def eloop(side: str) -> bytes:
    return ELOOP[PORT_LIBC if side == "port" else "system"]


def goq(s: bytes) -> bytes:
    """Go's %q (strconv.Quote) of a byte string."""
    out = [b'"']
    i = 0
    while i < len(s):
        c = s[i]
        if c < 0x80:
            ch = chr(c)
            if ch == '"' or ch == "\\":
                out.append(b"\\" + bytes([c]))
            elif 0x20 <= c < 0x7F:
                out.append(bytes([c]))
            else:
                esc = {7: b"\\a", 8: b"\\b", 12: b"\\f", 10: b"\\n", 13: b"\\r", 9: b"\\t", 11: b"\\v"}.get(c)
                out.append(esc or b"\\x%02x" % c)
            i += 1
            continue
        # decode one UTF-8 rune
        n = 2 if c >> 5 == 0b110 else 3 if c >> 4 == 0b1110 else 4 if c >> 3 == 0b11110 else 0
        chunk = s[i:i + n] if n else b""
        try:
            ch = chunk.decode("utf-8") if n else None
        except UnicodeDecodeError:
            ch = None
        if ch is None or len(ch) != 1:
            out.append(b"\\x%02x" % c)
            i += 1
            continue
        cat = unicodedata.category(ch)
        if cat[0] in "LMNPS":
            out.append(chunk)
        elif ord(ch) < 0x10000:
            out.append(b"\\u%04x" % ord(ch))
        else:
            out.append(b"\\U%08x" % ord(ch))
        i += n
    out.append(b'"')
    return b"".join(out)


def err(text: bytes) -> bytes:
    return b"Error: " + text + b"\n"


# ------------------------------------------------------------------ checks


def status(ctx: Ctx, o: dict, kind: str, n: int | None = None, call=0):
    if o["status"] != [kind, n]:
        ctx.fail("call %d: status %r, expected %r" % (call, o["status"], [kind, n]))


def exit_ok(ctx, o, call=0):
    status(ctx, o, "exit", 0, call)


def exit_fail(ctx, o, call=0):
    status(ctx, o, "exit", 1, call)


def stdout(ctx: Ctx, o: dict, expected: bytes, call=0):
    if o["stdout"] != expected:
        ctx.fail("call %d: stdout %r, expected %r" % (call, o["stdout"], expected))


def stderr(ctx: Ctx, o: dict, expected: bytes, call=0):
    if o["stderr"] != expected:
        ctx.fail("call %d: stderr %r, expected %r" % (call, o["stderr"], expected))


def stderr_re(ctx: Ctx, o: dict, pattern: bytes, call=0):
    if not re.fullmatch(pattern, o["stderr"], re.S):
        ctx.fail("call %d: stderr %r does not match %r" % (call, o["stderr"], pattern))


def clipboard(ctx: Ctx, o: dict, expected: bytes | None, call=0):
    got = o["clipboard"]
    want = None if expected is None else {"sha256": sha(expected), "len": len(expected)}
    if got != want:
        ctx.fail("call %d: clipboard %r, expected %s" % (call, got, "absent" if expected is None else "len %d" % len(expected)))


def clipboard_writes(ctx: Ctx, o: dict, expected: list[bytes], call=0):
    got = [(w["len"], w["sha256"]) for w in o["clipboard_writes"]]
    want = [(len(e), sha(e)) for e in expected]
    if got != want:
        ctx.fail("call %d: clipboard writes %r, expected %r" % (call, got, want))


def unchanged(ctx: Ctx, o: dict, call=0):
    d = o["diff"]
    if d["added"] or d["removed"] or d["changed"]:
        ctx.fail("call %d: tree changed: %r" % (call, _short(d)))


def _short(d):
    return {k: [p.decode("utf-8", "backslashreplace") for p in v] for k, v in d.items() if v}


def tree_changes(ctx: Ctx, o: dict, added=(), removed=(), changed=(), call=0):
    """Exact sets; entries are regexes over relative paths (bytes)."""
    d = o["diff"]
    for key, pats in (("added", added), ("removed", removed), ("changed", changed)):
        got = list(d[key])
        pats = list(pats)
        if len(got) != len(pats) or not all(any(re.fullmatch(p, g) for g in got) for p in pats) \
                or not all(any(re.fullmatch(p, g) for p in pats) for g in got):
            ctx.fail("call %d: %s %r, expected %r" % (call, key, [g.decode("utf-8", "backslashreplace") for g in got],
                                                      [p.decode("utf-8", "backslashreplace") for p in pats]))


def records(ctx: Ctx, o: dict, expected: dict[bytes, bytes], call=0, unreadable: int = 0):
    """The independent reader recovered exactly these names and values."""
    got = {}
    bad = 0
    for path, r in o["recovered"].items():
        if "unreadable" in r:
            bad += 1
            continue
        name = bytes.fromhex(r["name_hex"])
        got.setdefault(name, []).append((r["value_len"], r["value_sha256"]))
    want = {n: [(len(v), sha(v))] for n, v in expected.items()}
    if got != want:
        ctx.fail("call %d: recovered %r, expected %r" % (call, {k: len(v) for k, v in got.items()},
                                                         {k: 1 for k in want}))
    if bad != unreadable:
        ctx.fail("call %d: %d unreadable records, expected %d" % (call, bad, unreadable))


def record_at(ctx: Ctx, o: dict, relpath: str, name: bytes, value: bytes, call=0):
    r = o["recovered"].get(relpath)
    if not r or r.get("name_hex") != name.hex() or r.get("value_sha256") != sha(value):
        ctx.fail("call %d: record %s is %r, expected %r" % (call, relpath, r, name))


def mode(ctx: Ctx, o: dict, relpath: bytes, expected: str, call=0):
    f = o["tree"].get(relpath)
    if not f or f.get("mode") != expected:
        ctx.fail("call %d: mode of %r is %r, expected %s" % (call, relpath, f and f.get("mode"), expected))


def children(ctx: Ctx, o: dict, tools: list[str], call=0, ignore=("age", "age-keygen")):
    got = [c["tool"] for c in o["children"] if c["tool"] not in ignore]
    if got != tools:
        ctx.fail("call %d: children %r, expected %r" % (call, got, tools))


def no_children(ctx, o, call=0):
    children(ctx, o, [], call)


def no_pending(ctx: Ctx, o: dict, call=0):
    if o["pending"]:
        ctx.fail("call %d: processes alive after exit: %r" % (call, [p["argv"] for p in o["pending"]]))


def new_identity_files(ctx, call=0, store_rel="store"):
    """C7: a new identity.txt holds exactly the key line and LF; the
    recipient.txt beside it holds that key's recipient (by the pinned
    age-keygen) and LF. Read at expectation time (single-call scenarios)."""
    from . import fixtures
    ip, rp = ctx.path(store_rel, "identity.txt"), ctx.path(store_rel, "recipient.txt")
    try:
        ident = open(ip, "rb").read()
        recip = open(rp, "rb").read()
    except OSError as e:
        ctx.fail("call %d: cannot read the new identity files: %s" % (call, e))
        return
    if not re.fullmatch(rb"AGE-SECRET-KEY-1[0-9A-Z]{58}\n", ident):
        ctx.fail("call %d: identity.txt is not exactly one key line and LF (%d bytes)" % (call, len(ident)))
        return
    r = fixtures._age(ctx.tools, "age-keygen", [b"-y"], ident)
    if r.returncode != 0 or recip != r.stdout.strip() + b"\n":
        ctx.fail("call %d: recipient.txt %r is not the identity's recipient and LF" % (call, recip[:80]))
