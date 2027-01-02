"""Negative controls of the release scripts that need no build: each plants one fault and requires the
check to name it, beside the faultless case that must pass.

  python3 -I -B selftest.py
"""

import base64
import contextlib
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
import types
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import checks as H  # noqa: E402
import components as C  # noqa: E402
import documented as D  # noqa: E402
import e2e as E  # noqa: E402
import marks as M  # noqa: E402
import notices as W  # noqa: E402
import provenance as P  # noqa: E402
import readers as X  # noqa: E402
import record as K  # noqa: E402
import release as R  # noqa: E402
import sources as S  # noqa: E402
import version as N  # noqa: E402

failed = []


def control(name, holds, detail=""):
    print("%-4s %s%s" % ("ok" if holds else "FAIL", name, (": " + detail) if detail else ""))
    if not holds:
        failed.append(name)


def refuses(name, call, words):
    try:
        got = call()
    except (ValueError, R.Refused) as e:
        control(name, words in str(e), str(e).replace("\n", " ")[:140])
    else:
        control(name, False, "accepted: %r" % (got,))


# ---------------------------------------------------------------- the structure of the notices


def an_entry(name, inside=("himitsu-bako",), asks="notice", **more):
    return dict({"name": name, "inside": list(inside), "asks": asks, "source": "s"}, **more)


ENTRIES = [an_entry("himitsu-bako"), an_entry("gmp", asks="source relink", extract=True), an_entry("musl", ("himitsu-bako", "xclip"), "notice source"),
           an_entry("xclip", ("xclip",), "source"), an_entry("libx11", ("xclip",), "notice source")]
INSIDE = [(e, c["name"], "1") for c in ENTRIES for e in c["inside"]]
NOTICES = [(c["name"], "1", "licence", "origin", c["name"]) for c in ENTRIES]
TEXTS = {n[4] for n in NOTICES}
SOURCES = {"gmp", "xclip", "libx11", "musl"}


def found(entries=ENTRIES, inside=INSIDE, notices=NOTICES, texts=TEXTS, sources=SOURCES, extracts=("gmp",)):
    return C.problems(entries, inside, notices, texts, sources, extracts)


def notices_control(name, words, **change):
    got = found(**change)
    control(name, bool(got) and all(any(w in g for w in words) for g in got), "; ".join(got) or "nothing found")


control("a complete archive has no problem", not found(), "; ".join(found()))
notices_control("a component without a notice", ["libx11 1 is inside xclip and has no notice", "4 lines of notices for 5 entries"], notices=[n for n in NOTICES if n[0] != "libx11"])
notices_control("a notice for something that is not inside", ["a notice for zlib 9, which is in no executable", "6 lines"], notices=NOTICES + [("zlib", "9", "licence", "origin", "xclip")])
notices_control("something inside that the record does not have", ["zlib is inside xclip by the archive's table and not by the record", "zlib 9 is inside xclip and has no notice"], inside=INSIDE + [("xclip", "zlib", "9")])
notices_control("something in the record that the archive does not name", ["musl is inside xclip by the record and not"], inside=[i for i in INSIDE if i[:2] != ("xclip", "musl")])
notices_control("a notice without its text", ["no licence text for musl 1"], texts=TEXTS - {"musl"})
notices_control("a source that is owed and missing", ["libx11 needs its source"], sources=SOURCES - {"libx11"})
notices_control("an extract that is missing", ["no NOTICES-IN-SOURCE.txt for gmp 1"], extracts=())
control("a notice of another version", len(found(notices=[(c, "7" if c == "musl" else v, a, b, d) for c, v, a, b, d in NOTICES])) == 2)

# ---------------------------------------------------------------- the record of whose code is inside

ENTRY = {"name": "q", "version": "1", "inside": ["himitsu-bako"], "platforms": "all", "shown_by": ["library:libHS{name}"], "source": "s",
         "text": ["LICENSE"], "licence": "MIT", "place": "{name}-{version}", "asks": "notice"}
SOURCE = {"what": "q's release", "url": "https://example.org/q", "sha256": "0" * 64}


def record_faults(change=None, source=None, data=None):
    return K.faults(data or {"source": {"s": source or SOURCE}, "component": [dict(ENTRY, **(change or {}))]})


control("the record has the right form", K.faults(K.tomllib.load(open(os.path.join(os.path.dirname(K.__file__), "components.toml"), "rb"))) == [])
control("an entry in the right form, its names filled in", record_faults() == [] and [(c["shown_by"], c["place"]) for c in K.expand({"component": [ENTRY]})]
        == [(["library:libHSq"], "q-1")], "; ".join(record_faults()))
control("a version that the archive says stays open", K.expand({"component": [dict(ENTRY, version="recorded")]})[0]["place"] == "q-{version}")
control("what a family gives, and what a member says instead", [(c["licence"], c["asks"]) for c in K.expand(
    {"family": {"f": dict(ENTRY)}, "component": [{"family": "f", "name": "a", "licence": "BSD-2-Clause"}]})] == [("BSD-2-Clause", "notice")])
for name, words, change in (
        ("an entry without a licence", "licence is missing", {"licence": ""}),
        ("a field that does not exist", "licnce is not a field", {"licnce": "MIT"}),
        ("a family that does not exist", "family is not a field", {"family": "g"}),
        ("a platform that does not exist", "a platform that is none", {"platforms": ["macos_x64"]}),
        ("an executable that does not exist", "an executable that is none", {"inside": ["gpg"]}),
        ("a Linux tool on macOS", "are not on macOS", {"inside": ["xclip"]}),
        ("evidence of an unknown kind", "'word:q' is no evidence", {"shown_by": ["word:q"]}),
        ("evidence with a part missing", "'object:libq' is no evidence", {"shown_by": ["object:libq"]}),
        ("nothing that shows it", "nothing shows it", {"shown_by": []}),
        ("a work that is inside and has no text", "it is inside and has no text", {"text": []}),
        ("a source that is not in the record", "the source t is not in the record", {"source": "t"}),
        ("an obligation of an unknown kind", "is not something a licence asks for", {"asks": "thanks"}),
        ("a work that is nowhere, without a reason", "no reason is given", {"platforms": [], "text": []})):
    got = record_faults(change)
    control("the record: " + name, any(words in g for g in got), "; ".join(got) or "accepted")
for name, words, source in (
        ("a source that nothing authenticates", "exactly one of", {"what": "x", "url": "https://example.org"}),
        ("a source with two ways", "exactly one of", dict(SOURCE, pin="Q_COMMIT")),
        ("a checksum that is cut short", "a checksum of 64 digits", dict(SOURCE, sha256="0" * 12))):
    got = record_faults(source=source)
    control("the record: " + name, any(words in g for g in got), "; ".join(got) or "accepted")
got = record_faults(data={"source": {"s": SOURCE, "t": SOURCE}, "component": [ENTRY, ENTRY]})
control("the record: an entry twice, and a source that nothing uses", any("a second entry" in g for g in got) and any("source t: nothing uses it" in g for g in got))
control("the record: no entry at all", record_faults(data={"source": {}}) == ["the record has no entry"])

# ---------------------------------------------------------------- linker maps

GNU = """Archive member included to satisfy reference by file (symbol)

/usr/lib/libX11.a(Sync.o)     xclip.o (XSync)
/usr/lib/libc.a(printf.lo)
                              xclip.o (printf)

Discarded input sections

Memory Configuration
Linker script and memory map

LOAD /usr/lib/crt1.o
LOAD xclip.o
LOAD /usr/lib/libunused.a
"""
APPLE = """# Path: /b/himitsu-bako
# Arch: arm64
# Object files:
[  0] linker synthesized
[  1] /ghc/libHSbase-4.20.2.0-a.a[3](Base.o)
[  2] /b/Main.o
[  3] /SDK/usr/lib/libSystem.tbd
# Sections:
[ 9] /not/an/object.o
# Symbols:
0x100000000	0x00000010	[  2] _main
# Dead Stripped Symbols:
<<dead>> 	0x00000010	[  1] _unused
"""
FILES = {("/usr/lib/libX11.a", "Sync.o"), ("/usr/lib/libc.a", "printf.lo"), ("/usr/lib/crt1.o", ""), ("xclip.o", "")}
control("GNU ld's map: members and objects, not an archive nothing was taken from", X.linked_members(GNU, "xclip") == FILES, repr(sorted(X.linked_members(GNU, "xclip"))))
control("Apple's map: archives and objects, not the system's shared libraries",
        X.linked_members(APPLE, "himitsu-bako") == {("/ghc/libHSbase-4.20.2.0-a.a", "Base.o"), ("/b/Main.o", "")})
control("an object that Apple's linker removed again is not linked", X.linked_members(APPLE, "himitsu-bako", removed=False) == {("/b/Main.o", "")})
refuses("an Apple map of something else", lambda: X.linked_members(APPLE, "xclip"), "not the linker map of xclip")
refuses("an empty map", lambda: X.linked_members("", "xclip"), "not a linker map")
refuses("a map that names no file", lambda: X.linked_members("Linker script and memory map\n", "xclip"), "names no file")
control("the symbols of what is linked, in GNU ld's map and in Apple's",
        "(XSync)" in X.linked_symbols(GNU) and "_main" in X.linked_symbols(APPLE) and "_unused" not in X.linked_symbols(APPLE))
CODE = GNU + """
 .text          0x0000000000401000        0x5 /g/libHSunix-2.8-a.a(execvpe.o)
 .text.startup  0x0000000000401010       0x20 /g/libHSunix-2.8-a.a(execvpe.o)
 .data          0x0000000000402000       0x99 /g/libHSunix-2.8-a.a(execvpe.o)
"""
control("how much code of an object is linked", X.code_size(CODE, "libHSunix", "execvpe") == 0x25 and X.code_size(CODE, "libHSunix", "other") is None and X.code_size(CODE, "libHSbase", "execvpe") is None)
APK = {"/usr/lib/libX11.a": "libx11", "/usr/lib/crt1.o": "musl"}
for path, wanted in (("/usr/lib/gcc/x86_64-alpine-linux-musl/15.2.0/../../../../lib/crt1.o", ("apk", "musl")), ("/usr/lib/../lib/libX11.a", ("apk", "libx11")),
                     ("/w/haskell/ghc/lib/ghc-9.10.3/lib/x/base-4.20.2.0-754f/libHSbase-4.20.2.0-754f.a", ("ghc", "libHSbase")), ("/w/haskell/ghc/lib/ghc-9.10.3/lib/x/rts-1.0.2/libHSrts-1.0.2_thr.a", ("ghc", "libHSrts")),
                     ("/w/haskell/ghc/lib/ghc-9.10.3/lib/x/rts-1.0.2/libCffi.a", ("ghc", "libCffi")), ("/hb/work/xprefix/lib/libXt.a", ("built", "libXt")), ("xcprint.o", ("own", "")),
                     ("src/protocol/libgtk-shell.a.p/meson-generated_.._gtk-shell.c.o", ("generated", "gtk-shell")), ("src/libwl-clipboard.a.p/util_misc.c.o", ("own", "")),
                     ("/usr/lib/libz.a", None), ("/opt/libHSbase-4.a", None), ("subprojects/foo/libfoo.a", None), ("subprojects/foo/libfoo.a.p/foo.c.o", None), ("planted.o", None),
                     ("src/protocol/libgtk-shell.a.p/other.c.o", None), ("/hb/work/xprefix/lib/sub/libXt.a", None)):
    got = P.owner(path, "", APK)
    control("who owns the linked file %s: %s" % (path[-44:], " ".join(wanted) if wanted else "nothing"), got == wanted, repr(got))

# ---------------------------------------------------------------- objects made elsewhere, and notices in a source

TREE = {"one.c": ["int one;"], "two.c": ['#include "three.c"\n  #  include <X11/other/transport.c>\n'], "three.c": [""], "four.S": [""]}


def elsewhere(*members, reviewed=(), trees=(("q", TREE),)):
    owners = [("/usr/lib/libq.a", "q"), ("/usr/lib/libgcc.a", "libgcc"), ("/b/", "-")]
    others = {("/usr/lib/libgcc.a", "x.o"), ("/b/libown.a", "y.o")}
    return C.made_elsewhere({("/usr/lib/libq.a", m) for m in members} | others, owners, dict(trees), set(reviewed))


control("objects whose source is there, beside the runtime library and the tool's own code", elsewhere("one.o", "libq_la-four.o", "") == [])
control("a library whose source is not at hand", elsewhere("one.o", "gen.lo", reviewed=[("libq", "gen")], trees=())
        == ["the source of q is not at hand, so nobody looked at what libq was made from"], repr(elsewhere("one.o", trees=())))
control("an object without a source file", elsewhere("gen.lo") == ["gen.lo of libq has no source file in the source of q"])
control("an object that includes a code file of another project",
        elsewhere("two.c.o") == ["two.c.o of libq includes X11/other/transport.c, which the source of q does not have"], repr(elsewhere("two.c.o")))
control("both, with their entries", elsewhere("gen.lo", "two.c.o", reviewed=[("libq", "gen"), ("libq", "two")]) == [])

refuses("a library that nothing owns", lambda: C.made_elsewhere({("/opt/libz.a", "z.o")}, [("/usr/lib/libq.a", "q")], {}, set()), "nothing owns the linked file /opt/libz.a")

GRANT = "\n *\n * Permission to do as you like.\n"
FILES = {"a.c": "/*\n * Copyright (c) 1988 by Planted Holder" + GRANT + " */\nint a;",
         "b.c": "/* Copyright 1990, 1991,\n * 1992 Second Holder" + GRANT + " * Copyright 1993 Third Holder\n *\n * No warranty. */",
         "c.S": "# (C) Copyright 1994 Fourth Holder\n# No warranty.\nnop\n", "d.h": "/* nothing */ char *s = \"Copyright 1999 In A String\";",
         "e.xml": "<copyright>\n  Copyright \u00a9 2015 Fifth Holder\n\n  No warranty.\n</copyright>",
         "F.hs": "-- |\n-- Module      : F\n-- Copyright   : (c) Sixth Holder 2001,\n--               (c) Seventh Holder 2002\n-- License     : MIT\n-- Maintainer  : x\n--\n-- A long text.\nf = 1\n",
         "g.go": "// Copyright 2009 Eighth Holder.\n// Use is governed by a license.\n\npackage g\n"}
got = W.notices_in(FILES)
control("the notices in a source: each holder with the terms beside it, and with its file",
        [(t.strip(), [h for h, _ in hs]) for t, hs in got] == [("License : MIT", ["Copyright : (c) Sixth Holder 2001,", "(c) Seventh Holder 2002"]),
         ("Permission to do as you like.", ["Copyright (c) 1988 by Planted Holder", "Copyright 1990, 1991, 1992 Second Holder"]),
         ("No warranty.", ["Copyright 1993 Third Holder", "(C) Copyright 1994 Fourth Holder", "Copyright \u00a9 2015 Fifth Holder"]),
         ("Use is governed by a license.", ["Copyright 2009 Eighth Holder."])], repr(got))
text = W.extract("q 1", "in licenses/sources/q", FILES)
control("the extract says what it is, and names the authority", all(w in text for w in ("extract by search", "does not claim to be complete", "in licenses/sources/q", "Second Holder  [b.c]")))
control("a source without a notice says so", "No such line was found." in W.extract("q", "there", {"d.h": "int d;"}))


class Texts:
    """A stand-in for what check_extract asks of the sources."""
    def __init__(self):
        self.memo = {}

    def once(self, what, data, work):
        return work(data)


def extracted(text, files=FILES):
    got, archive = [], type("A", (), {"files": {"q/N": text.encode()}, "text": lambda self, n: self.files[n].decode()})()
    P.check_extract("q", "q/N", archive, Texts(), {n: t.encode() for n, t in files.items()}, K.EXTRACT % {"name": "q 1", "authority": "in licenses/sources/q"}, lambda *f: got.append(f))
    return got


control("the check of the notices finds the packaging's extract right, by rules of its own", extracted(text) == [], repr(extracted(text)[:2]))
for holder in ("Planted Holder", "Fourth Holder", "Fifth Holder", "Seventh Holder", "Eighth Holder"):
    got = extracted("\n".join(x for x in text.split("\n") if holder not in x))
    # A notice of which the only holder is gone has no form that a notice can have, besides.
    control("an extract that lacks " + holder, got[0][0] == "holder" and holder in got[0][2] and {g[0] for g in got[1:]} <= {"extract"}, repr(got)[:160])
HEAD = "=" * 20 + " a.c"
assert HEAD + "\n" in text
for name, changed, wanted in (("words behind the file of a notice", text.replace(HEAD, HEAD + " IN THE PUBLIC DOMAIN"), ["extract"]), ("a holder in capitals", text.replace("Copyright (c) 1988 by Planted Holder", "COPYRIGHT (C) 1988 BY PLANTED HOLDER"), ["quote"]),
                              ("a stop that became a comma", text.replace("Permission to do as you like.", "Permission to do as you like,"), ["quote"]), ("a line that names no file", text.replace(HEAD + "\n\n", HEAD + "\n\nCopyright 2020 Somebody\n"), ["extract"]),
                              ("another first file", text.replace(HEAD, "=" * 20 + " b.c"), ["extract"]), ("nothing behind its head", text[:text.index("=" * 20)], ["extract", "holder"]), ("no head", text[text.index("=" * 20):], ["extract"])):
    got = extracted(changed)
    control("an extract with " + name, changed != text and sorted({g[0] for g in got}) == wanted, repr(got)[:200])
got = extracted(text.replace("Planted Holder", "Another Holder"))
control("an extract that quotes what its file does not say", sorted({g[0] for g in got}) == ["holder", "quote"], repr(got)[:160])
with tempfile.TemporaryDirectory() as tmp:
    os.makedirs(os.path.join(tmp, "q"))
    for name, body, holds in (("NOTICES-IN-SOURCE.txt", "== notices", False), ("LICENSE", "", False), ("COPYING", "text", True)):
        with open(os.path.join(tmp, "q", name), "w") as f:
            f.write(body)
        control("a licence text %s" % ("is there" if holds else "is missing, whatever else lies beside it: " + name), C.holds_text(os.path.join(tmp, "q")) == holds)

SAYS = b"/* first */\n/*\n  A thing by Somebody.\n  Free.\n\n  More. */ int x; /* Terms.\n\n All of them. */"
got = W.piece({"src/x.c": SAYS}, "x.c~Somebody~Terms")[0][1]
control("what a file says of itself: the first paragraph, and another comment whole", got == b"A thing by Somebody.\nFree.\n\nTerms.\n\nAll of them.\n", repr(got))
control("the check of the notices cuts the same, by rules of its own", P.statement(SAYS, ["Somebody", "Terms"]) == got, repr(P.statement(SAYS, ["Somebody", "Terms"])))
refuses("a statement whose words no comment has", lambda: P.statement(SAYS, ["Nobody"]), "no comment has")
LIBRARY = {"VERSION": b"9.10.3\n", "l/q.cabal": b"name: q\nversion: @ProjectVersionForLib@.0\nlicense: BSD2\nlicense-file: COPYING\n"}
control("a library's own Cabal file", P.cabal_file(LIBRARY, "l") == {"name": "q", "version": "9.1003.0", "license": "BSD2", "license-file": "COPYING"}, repr(P.cabal_file(LIBRARY, "l")))
refuses("a Cabal file whose licence file stands on the next line", lambda: P.cabal_file(dict(LIBRARY, **{"l/q.cabal": b"name: q\nversion: 1\nlicense: BSD2\nlicense-file:\n  COPYING\n"}), "l"), "stands on another line")
refuses("a library with two Cabal files", lambda: P.cabal_file(dict(LIBRARY, **{"l/r.cabal": b""}), "l"), "2 Cabal files")
TWO = {"one": {"LICENSE": b"Terms.\n", "PATENTS": b"A grant.\n"}, "two": {"LICENSE": b"Terms.\n", "PATENTS": b"Another grant.\n"}}
BOTH = types.SimpleNamespace(record={}, told={}, files=TWO.__getitem__)
control("a text that two sources have alike", P.text_of(BOTH, {"name": "q", "source": ["one", "two"]}, "LICENSE", "x")[0][:2] == ("LICENSE", b"Terms.\n"))
refuses("a text that differs between two sources", lambda: P.text_of(BOTH, {"name": "q", "source": ["one", "two"]}, "PATENTS", "x"), "is not the same in one and two")



def repo_archive(*members):
    """A tar archive of (name, bytes, or the place that a link leads to)."""
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz") as t:
        for name, data in members:
            m = tarfile.TarInfo(name)
            if isinstance(data, str):
                m.type, m.linkname = tarfile.SYMTYPE, data
            else:
                m.size = len(data)
            t.addfile(m, io.BytesIO(data) if isinstance(data, bytes) else None)
    return {"q-1.tar.gz": out.getvalue()}


COMMIT = {"a": b"1", "d/b": b"2", "d/c": b"2"}
WHOLE = [("q-1/a", b"1"), ("q-1/d/b", b"2"), ("q-1/d/c", "b")]
for name, files, words in (("as it must be", repo_archive(*WHOLE), None), ("a file with other bytes", repo_archive(("q-1/a", b"x"), *WHOLE[1:]), "q-1.tar.gz: a is not that of the commit"),
                           ("a file that is missing", repo_archive(*WHOLE[1:]), "a is not"), ("a file more", repo_archive(*WHOLE, ("q-1/z", b"")), "z is not"), ("a file twice, the right one last", repo_archive(("q-1/a", b"x"), *WHOLE), "twice"),
                           ("a link that leads nowhere", repo_archive(*WHOLE, ("q-1/z", "none")), "z is not"), ("a file beside its directory", repo_archive(*WHOLE, ("z", b"")), "beside its directory"), ("a directory beside its own", repo_archive(*WHOLE, ("q-10/z", b"")), "beside its directory"),
                           ("no archive", {"q-1.tar.gz": b"nothing"}, "cannot be read"), ("another name", {"q.tar.gz": b""}, "alone"), ("a second file", dict(repo_archive(*WHOLE), z=b""), "alone"), ("nothing", {}, "has nothing")):
    got = P.repository(files, "sources/q/", "q-1", COMMIT)
    control("a carried repository: " + name, got == [] if words is None else len(got) == 1 and words in got[0], repr(got)[:200])

ROW, ROW2 = ("q", "1", "MIT", "there", "q"), ("q", "2", "MIT", "there", "r")


def compared(rows, wanted=(ROW, ROW2), unsure=()):
    got = []
    P.compare_rows(list(rows), list(wanted), dict.fromkeys(unsure, ""), lambda *f: got.append(f[:2]))
    return sorted(got)


for name, rows, wanted in (("the lines that must be there", [ROW, ROW2], []), ("another order", [ROW2, ROW], []), ("a line that is missing", [ROW], [("entry", "q")]), ("a line twice", [ROW, ROW, ROW2], [("entry", "q")]),
                           ("a line of something else", [ROW, ROW2, ("z", "1", "MIT", "there", "z")], [("entry", "z")]), ("a line with four fields", [ROW, ROW2, ("z", "1", "MIT", "there")], [("entry", "z")]), ("an empty line", [ROW, ROW2, ("",)], [("entry", "")]),
                           *(("another " + kind, [ROW[:n] + ("x",) + ROW[n + 1:], ROW2], [(kind, "q")]) for n, kind in enumerate(("version", "licence", "origin", "place"), 1))):
    control("the table of components: " + name, compared(rows) == wanted, repr(compared(rows)))
NEXT = [("q", "1", "MIT", "here", "q-1"), ("q", "2", "MIT", "there", "q-2")]
control("the table of components: of two lines of one name the missing one is named, not its neighbour", compared([("q", "2", "MIT", "over there", "q-2")], NEXT) == [("entry", "q"), ("origin", "q")], repr(compared([("q", "2", "MIT", "over there", "q-2")], NEXT)))
control("the table of components: a line whose own source cannot tell is not a second fault", compared([ROW], [], ["q"]) == [])

with tempfile.TemporaryDirectory() as tmp:
    top = os.path.join(tmp, "t")
    os.makedirs(os.path.join(top, "a/empty")), os.makedirs(os.path.join(top, "closed"))
    for n in ("f", "a/g", "closed/h"):
        with open(os.path.join(top, n), "w") as f:
            f.write(n)
    os.symlink("f", os.path.join(top, "link")), os.symlink("a", os.path.join(top, "linked"))
    with tarfile.open(os.path.join(tmp, "t.tar.gz"), "w:gz") as t:
        t.add(top, ".")
    whole = {"f": b"f", "a/g": b"a/g", "a/empty": None, "closed/h": b"closed/h", "link": None, "linked": None}
    control("what is in a tree: files, and what is none", P.tree(top) == whole, repr(P.tree(top)))
    control("the same of the packed archive", P.packed(os.path.join(tmp, "t.tar.gz")) == whole, repr(P.packed(os.path.join(tmp, "t.tar.gz"))))
    control("a tree against its own archive", P.against(whole, whole, "x") == [])
    with tarfile.open(os.path.join(tmp, "twice.tar.gz"), "w:gz") as t:
        for data in (b"planted", b"f"):
            m = tarfile.TarInfo("./f")
            m.size = len(data)
            t.addfile(m, io.BytesIO(data))
    got = P.against({"f": b"f"}, P.packed(os.path.join(tmp, "twice.tar.gz")), "x")
    control("a packed archive that has a file twice, the right one last", [g[:2] for g in got] == [("archive", "f")] and "twice" in got[0][2], repr(got))
    os.chmod(os.path.join(top, "closed"), 0)
    control("a directory that cannot be listed", os.geteuid() == 0 or P.tree(top) == {**{n: b for n, b in whole.items() if n != "closed/h"}, "closed": None}, repr(P.tree(top)))
    os.chmod(os.path.join(top, "closed"), 0o700)
OWN = "sources/build-scripts/release/components.toml"
for name, files, wanted in (("is the one", {OWN: b"r"}, "the one that the archive carries"), ("is not the one", {OWN: b"s"}, "not the one that the archive carries"), ("is in no place of the archive", {}, "the archive carries none")):
    got = P.judged_by(files, b"r")
    control("a receipt says whether the record that judged %s" % name, got == {"sha256": hashlib.sha256(b"r").hexdigest(), "compared": wanted}, repr(got))

# ---------------------------------------------------------------- marks of another origin

for name, file, body, wanted in (
        ("a phrase that runs over two lines", "a.go", "// This is adapted from the one\n// in curve25519-dalek and more.\n", ["phrase"]),
        ("an address", "a.c", "/* Taken from https://example.org/x.c */", ["phrase"]),
        ("a code that is stolen", "A.hs", "-- HBC version (stolen)\n", ["phrase"]),
        ("the public domain", "a.c", "/* written by X, in the public domain */", ["phrase"]),
        ("terms", "a.c", "/* Permission is hereby granted, free */", ["terms"]),
        ("another project's data", "A.hs", "-- made by a tool,\n-- with data from: https://example.org/D.txt\n", ["data"]),
        ("a licence file of its own", "sub/COPYING.LIB", "", ["files"]), ("a directory of vendored code", "vendored-x/A.hs", "", ["files"]),
        ("the project's own licence file", "LICENSE", "Permission is hereby granted", []), ("words in a string, not in a comment", "a.c", 'char *s = "taken from OpenBSD";', []),
        ("ordinary words", "A.hs", "-- | The derived instances are taken from the list.\n-- It is based on 'MVar'.\n", [])):
    got = [h[0] for h in M.hits({file: body.encode()})]
    control("the search for marks: " + name, got == wanted, repr(M.hits({file: body.encode()}))[:160])
# One sentence for each alternative of the patterns, found by that one alone (and one by two): a phrase that is lost is noticed also when
# no source of today has it.
SENTENCES = [("terms", x) for x in ("Permission is hereby granted, free", "Redistribution and use in source and binary", "Permission to use, copy and sell", "Licensed under Q", "SPDX-License-Identifier: Q", "License: Q")]
SENTENCES += [("data", x) for x in ("made with data from q", "see unicode.org/Public", "edition from which the tables", "autogenerated by fiat")] + [("data phrase", "tables were taken from https://q")]
SENTENCES += [("phrase", x) for x in ("in the public domain", "disclaim the copyright", "(stolen)", "Portions obtained from q", "a port of Quux", "modified version of Quux", "reimplementation of Quux", "closely follows Quux", "originally by Quux",
                                      "original author is Quux", "same algorithm as Quux", "contributed to Quux", "code based on Quux")]
SENTENCES += [("phrase", x + " from Quux") for x in ("translated", "ported", "adapted", "stolen", "borrowed", "vendored", "lifted", "ripped", "copy-paste", "copied", "taken", "derived", "extracted")]
for kind, sentence in SENTENCES:
    got = [h[0] for h in M.hits({"a.c": ("/* x %s */" % sentence).encode()})]
    control("the search for marks finds: " + sentence, got == kind.split(), repr(got))
control("terms are no mark where every file has them", M.hits({"a.c": b"/* Permission is hereby granted, free */"}, terms=False) == [])

# ---------------------------------------------------------------- what is let through as a source

with tempfile.TemporaryDirectory() as tmp:
    body, cache = b"the text\n", os.path.join(tmp, "cache")
    right, wrong = hashlib.sha256(body).hexdigest(), "0" * 64
    for name, data in (("good", body), ("bad", body + b"x")):
        with open(os.path.join(tmp, name), "wb") as f:
            f.write(data)
    good, bad = "file://" + os.path.join(tmp, "good"), "file://" + os.path.join(tmp, "bad")
    control("a file with its checksum, from the second address", S.fetch(cache, "t", bad + " " + good, right) == body)
    refuses("a file with another checksum", lambda: S.fetch(cache, "u", bad, right), "is not authentic")
    refuses("a checksum that is wrong", lambda: S.fetch(cache, "t", good, wrong), "is not authentic")
    with open(os.path.join(cache, "t"), "wb") as f:
        f.write(b"changed after it was fetched")
    refuses("a fetched file that was changed, and no address has the right one", lambda: S.fetch(cache, "t", bad, right), "is not authentic")
    control("and the right one is fetched again", S.fetch(cache, "t", good, right) == body)
    repo = os.path.join(tmp, "repo")
    os.makedirs(os.path.join(repo, "main/q"))
    with open(os.path.join(repo, "main/q/APKBUILD"), "wb") as f:
        f.write(body)
    git = lambda *a: subprocess.run(["git", "-C", repo, "-c", "user.name=x", "-c", "user.email=x@example.org", "-c", "commit.gpgsign=false", *a], capture_output=True, text=True, check=True).stdout.strip()  # noqa: E731
    git("init", "-q"), git("add", "."), git("commit", "-q", "-m", "x")
    commit = git("rev-parse", "HEAD")
    control("a tree at a commit, and a directory in it", S.git(cache, repo, commit) == {"main/q/APKBUILD": body} and S.git(cache, repo, commit, "main/q") == {"APKBUILD": body})
    # Several checks may use one directory at a time: none may take what another one is still writing for damaged.
    code = "import sys; sys.path.insert(0, sys.argv[1]); import sources; assert sources.git(sys.argv[2], sys.argv[3], sys.argv[4]) == {'main/q/APKBUILD': b'the text\\n'}"
    broken = 0
    for n in range(6):
        some = [subprocess.Popen([sys.executable, "-B", "-c", code, os.path.dirname(os.path.abspath(__file__)), os.path.join(tmp, "shared%d" % n), repo, commit], stderr=subprocess.PIPE) for _ in range(8)]
        broken += sum(1 for x in some if (x.communicate(), x.returncode)[1])
    control("a repository that several checks fetch at the same time", broken == 0, "%d of 48 failed" % broken)
    # Git can put another object in the place of one, and its own check does not look at that.
    kept = next(os.path.join(cache, "git", n) for n in os.listdir(os.path.join(cache, "git")) if not n.endswith(".lock") and not n.startswith("."))
    other = subprocess.run(["git", "-C", kept, "hash-object", "-w", "--stdin"], input=b"planted\n", capture_output=True, check=True).stdout.decode().strip()
    subprocess.run(["git", "-C", kept, "replace", subprocess.run(["git", "-C", kept, "rev-parse", commit + ":main/q/APKBUILD"], capture_output=True, text=True, check=True).stdout.strip(), other], check=True, capture_output=True)
    control("a kept repository in which an object was replaced gives the real one", S.git(cache, repo, commit) == {"main/q/APKBUILD": body})
    names = []
    for address in ("https://example.org/a-b.git", "https://example.org/a.b.git"):
        refuses("an address that does not answer: " + address, lambda: S._git(S.kept_as(cache, address), address, True, commit, ""), "has no")
        names.append(S.kept_as(cache, address))
    control("two addresses that differ in a sign are kept apart", len(set(names)) == 2, repr(names))
    refuses("a commit that the repository does not have", lambda: S.git(cache, repo, "1" * 40), "has no " + "1" * 40)
    refuses("a directory that the commit does not have", lambda: S.git(cache, repo, commit, "main/z"), "has no main/z")
    refuses("a name of a branch instead of a commit", lambda: S.git(cache, repo, "master"), "not a commit")
    module = io.BytesIO()
    with zipfile.ZipFile(module, "w") as z:
        z.writestr("example.org/q@v1/LICENSE", body)
    os.makedirs(os.path.join(cache, "modules"))
    with open(os.path.join(cache, "modules/example.org_q@v1.zip"), "wb") as f:
        f.write(module.getvalue())
    listing = "%s  example.org/q@v1/LICENSE\n" % right
    h1 = "h1:" + base64.b64encode(hashlib.sha256(listing.encode()).digest()).decode()
    control("a module's archive by the hash that an executable records", S.module(cache, "example.org/q", "v1", h1) == {"LICENSE": body})
    real, S.download = S.download, lambda url, tries=1: module.getvalue()
    with zipfile.ZipFile(io.BytesIO(module.getvalue())) as z, zipfile.ZipFile(os.path.join(cache, "modules/example.org_r@v1.zip"), "w") as other:
        other.writestr("example.org/q@v1/LICENSE", z.read("example.org/q@v1/LICENSE"))
    refuses("a module's archive with the files of another module, whatever its hash", lambda: S.module(cache, "example.org/r", "v1", h1), "is not the one that the executable records")
    refuses("a module's archive with another hash", lambda: S.module(cache, "example.org/q", "v1", "h1:AAAA"), "is not the one that the executable records")
    S.download = real

# ---------------------------------------------------------------- the scripts that an archive carries

LISTED = K.read()["build_scripts"]["files"]
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../..")


def used_by(path):
    """The files of the packaging that a script names in a line of code."""
    with open(os.path.join(ROOT, path), encoding="utf-8") as f:
        code = "\n".join(line.partition(" #")[0] if path.endswith(".sh") else line for line in f if not line.lstrip().startswith("#"))
    if path.endswith(".sh"):
        names = set(re.findall(r'"\$(?:rel|here|\(dirname "\$\{BASH_SOURCE\[0\]\}"\))/([\w.-]+)"', code)) | set(re.findall(r"/hb/tooling/release/([\w.-]+)", code))
    else:
        names = {n + ".py" for n in re.findall(r"^import (\w+)", code, re.M)} | set(re.findall(r'"([\w-]+\.(?:toml|sh))"', code))
    return {".github/scripts/release/" + n for n in names if os.path.isfile(os.path.join(ROOT, ".github/scripts/release", n))}


missing = {(p, u) for p in LISTED for u in used_by(p) if u not in LISTED}
control("every file that a listed script uses is listed", not missing and len(set().union(*map(used_by, LISTED))) >= 10, repr(sorted(missing)))
control("every listed script exists", all(os.path.isfile(os.path.join(ROOT, p)) for p in LISTED))
kept, LISTED = LISTED, [p for p in LISTED if not p.endswith("/readers.py")]
control("a script that was left out of the list", any(u.endswith("/readers.py") for p in LISTED for u in used_by(p) if u not in LISTED))
LISTED = kept
control("what was read is what is pinned", all(S.pins().get(k) == v for k, v in K.read()["reviewed"].items()) and len(K.read()["reviewed"]) == 7)

# ---------------------------------------------------------------- upstream executables


def upstream(toolchain="go1.2.3", deps=("example.org/x/sys\tv0.1.0\th1:a", "example.org/hpke\tv0.2.0\th1:b")):
    """An executable's record, as its format lays it down (versions stored inline)."""
    def field(text):
        size, out = len(text), bytearray()
        while size >= 0x80:
            out.append(size & 0x7F | 0x80)
            size >>= 7
        return bytes(out + bytes([size])) + text
    record = "path\texample.org/cmd\nmod\texample.org\tv1\t\n" + "".join("dep\t%s\n" % d for d in deps)
    magic = bytes.fromhex("ff20476f206275696c64696e663a")
    return b"\0" * 32 + magic + bytes([8, 2]) + b"\0" * 16 + field(toolchain.encode()) + field(b"s" * 16 + record.encode() + b"e" * 16)


control("an upstream executable's modules and runtime",
        X.embedded_modules(upstream()) == [("hpke", "v0.2.0"), ("x/sys", "v0.1.0"), ("runtime", "1.2.3")])
refuses("an executable without the record", lambda: X.embedded_modules(b"\x7fELF" + b"\0" * 64), "no embedded build information")
refuses("a record without modules", lambda: X.embedded_modules(upstream(deps=())), "unreadable build information")
refuses("two modules with the same name on different hosts", lambda: X.embedded_modules(upstream(
    deps=("example.org/x/sys\tv0.1.0\th1:a", "elsewhere.org/x/sys\tv0.3.0\th1:b"))), "not distinct without their hosts")
refuses("a module that is named like the runtime", lambda: X.embedded_modules(upstream(
    deps=("example.org/runtime\tv0.1.0\th1:a",))), "not distinct without their hosts")
refuses("an executable without a table of functions", lambda: X.function_table(b"\x7fELF" + b"\0" * 64), "no function table")
control("names without their hosts", [X.bare(n) for n in ("example.org/x/sys@v1/unix/a.go", "crypto/md5/md5.go", "example.org/q")] == ["x/sys/unix/a.go", "crypto/md5/md5.go", "q"])

# ---------------------------------------------------------------- the release that is filled

TAG = "v1.2.3"
NAMES = R.expected_names(TAG)


def asset(name, state="uploaded", digest="sha256:aa"):
    return {"name": name, "size": 1, "state": state, "digest": digest}


def release(draft=True, immutable=False, assets=(), tag=TAG):
    return {"id": 7, "tag_name": tag, "draft": draft, "immutable": immutable, "assets": list(assets)}


control("the four names of a release", NAMES == ["himitsu-bako-v1.2.3-%s.tar.gz" % p for p in
        ("linux-arm64", "linux-x64", "macos-arm64")] + ["SHA256SUMS"])
control("an empty draft may be filled", R.require_fillable(release(), TAG)["id"] == 7)
refuses("a draft with an unrelated file", lambda: R.require_fillable(release(assets=[asset("notes.txt")]), TAG), "is not empty")
refuses("a published release", lambda: R.require_fillable(release(draft=False), TAG), "is published")
refuses("an immutable release", lambda: R.require_fillable(release(immutable=True), TAG), "is immutable")
refuses("a draft that has one of the files", lambda: R.require_fillable(release(assets=[asset(NAMES[0])]), TAG), NAMES[0] + ", 1 bytes, uploaded")
refuses("a draft with a half uploaded file", lambda: R.require_fillable(release(assets=[asset("SHA256SUMS", "starter")]), TAG), "starter")
refuses("a release of another tag", lambda: R.require_fillable(release(tag="v1.2.4"), TAG), "is for v1.2.4")
refuses("no release for the tag", lambda: R.only_release([release(tag="v1.2.4")], TAG), "0 releases for v1.2.3")
refuses("two releases for the tag", lambda: R.only_release([release(), release()], TAG), "2 releases for v1.2.3")
refuses("something that is not a release tag", lambda: R.expected_names("v1.2"), "not a release tag")
whole = release(assets=[asset(n) for n in NAMES])
control("a filled draft equals its bundle", R.differences(whole, TAG, dict.fromkeys(NAMES, "aa")) == [])
control("a missing, a foreign and a differing file are each named", len(R.differences(
    release(assets=[asset(n) for n in NAMES[1:]] + [asset("x")]), TAG, dict(dict.fromkeys(NAMES, "aa"), SHA256SUMS="bb"))) == 3)

# The whole of attach, against a stand-in for GitHub: an upload that breaks off, and a file that changes on the way.


class GitHub:
    def __init__(self, breaks_at=None, damages=None, assets=()):
        self.breaks_at, self.damages, self.assets, self.writes = breaks_at, damages, list(assets), 0

    def __call__(self, *args, raw=False):
        path = args[-1]
        if "POST" in args:
            self.writes += 1
            name = path.partition("?name=")[2]
            with open(args[args.index("--input") + 1], "rb") as f:
                data = f.read() + (b"damaged" if name == self.damages else b"")
            broken = self.writes == self.breaks_at
            digest = None if broken else "sha256:" + hashlib.sha256(data).hexdigest()
            self.assets.append({"id": self.writes, "name": name, "size": len(data), "state": "starter" if broken else "uploaded",
                                "digest": digest, "data": data})
            if broken:
                raise R.Refused("GitHub: HTTP 502")
            return {}
        if "/git/ref/" in path:
            return {"object": {"type": "commit", "sha": "c" * 40}}
        if "/assets/" in path:
            return next(a["data"] for a in self.assets if str(a["id"]) == path.rpartition("/")[2])
        return release(assets=self.assets)


def attach(github, commit="c" * 40):
    real, R.gh = R.gh, github
    try:
        with tempfile.TemporaryDirectory() as bundle:
            for n in NAMES:
                with open(os.path.join(bundle, n), "w") as f:
                    f.write(n)
            with contextlib.redirect_stdout(io.StringIO()):
                R.attach("o/r", TAG, 7, commit, bundle)
    finally:
        R.gh = real


github = GitHub()
attach(github)
control("an empty draft is filled with the four files", [a["name"] for a in github.assets] == NAMES)
github = GitHub(breaks_at=3)
refuses("an upload that breaks off says what the draft holds", lambda: attach(github), "HTTP 502\nThe draft of v1.2.3 was being filled; "
        "it holds:\n  %s, %d bytes, uploaded" % (NAMES[0], len(NAMES[0])))
refuses("the half uploaded file is in that list", lambda: attach(GitHub(breaks_at=3)), "%s, %d bytes, starter" % (NAMES[2], len(NAMES[2])))
refuses("a file that is not what was sent", lambda: attach(GitHub(damages=NAMES[1])), NAMES[1] + " is uploaded with")
github = GitHub(assets=[asset("notes.txt")])
refuses("a draft that is not empty", lambda: attach(github), "is not empty")
control("nothing was written to it", github.writes == 0)
github = GitHub()
refuses("a tag that points elsewhere", lambda: attach(github, commit="d" * 40), "the archives were built from ddd")
control("nothing was written then either", github.writes == 0)

# ---------------------------------------------------------------- the platforms of a release

# release.py has the list. These are its copies: the record's, the matrices and loops of the workflow, and the table
# of README.md beside this file.
HERE = os.path.dirname(os.path.abspath(__file__))


def platform_copies(workflow, notes):
    """{where: the platforms named there} for every copy of the list, None where there is none."""
    parts = re.split(r"^  (?=\w[\w-]*:$)", workflow, flags=re.M)
    found = {}
    for job in ("build", "verify"):
        text = next((p for p in parts if p.startswith(job + ":")), "")
        found["the matrix of " + job] = sorted("-".join(r) for r in re.findall(r"\{ runner: \S+, target_os: (\w+), target_arch: (\w+) \}", text)) or None
    for n, loop in enumerate(re.findall(r"for platform in ([^;]*);", workflow), 1):
        found["loop %d of the workflow" % n] = sorted(loop.split())
    found["the table of the packaging notes"] = sorted(re.findall(r"^\| `himitsu-bako-vX\.Y\.Z-(\S+)\.tar\.gz` \|", notes, re.M)) or None
    return found


def differing(copies):
    return ["%s: %s" % (where, " ".join(names or ["none"])) for where, names in copies.items() if names != sorted(R.PLATFORMS)]


with open(os.path.join(HERE, "../../workflows/release-binaries.yml"), encoding="utf-8") as f:
    WORKFLOW = f.read()
with open(os.path.join(HERE, "README.md"), encoding="utf-8") as f:
    NOTES = f.read()
copies = dict(platform_copies(WORKFLOW, NOTES), **{"the record": sorted(p.replace("_", "-") for p in K.PLATFORMS)})
control("the platforms are the same three everywhere", len(R.PLATFORMS) == 3 and len(copies) == 6 and not differing(copies), "; ".join(differing(copies)))
control("no runner for macOS on Intel", "intel" not in WORKFLOW)
for where, change in (("the matrix of verify", lambda w: w[:w.rindex("          - { runner")] + w[w.rindex("          - { runner"):].partition("\n")[2]),
                      ("loop 2 of the workflow", lambda w: "linux-arm64 linux-x64;".join(w.rsplit(w.rsplit("for platform in ", 1)[1].partition(";")[0] + ";", 1)))):
    got = differing(platform_copies(change(WORKFLOW), NOTES))
    control("a platform missing in " + where, len(got) == 1 + len(differing(platform_copies(WORKFLOW, NOTES))) and any(g.startswith(where) for g in got), "; ".join(got))
RETIRED = "2.0.2 is the last release with an archive for it"
for script, args in (("package-release-asset.sh", ("source", "stage", "macos", "x64", "v1.2.3", "himitsu-bako")),
                     ("verify-release-asset.sh", ("source", "unpacked", "macos", "x64", "v1.2.3", "himitsu-bako")),
                     ("verify-mise-install.sh", ("installed", "macos", "x64", "v1.2.3", "himitsu-bako")),
                     ("release/verify-installed.sh", ("root", "macos", "x64", "1.2.3", "work"))):
    with tempfile.TemporaryDirectory() as tmp:
        for name in ("source", "unpacked", "installed", "root"):
            os.mkdir(os.path.join(tmp, name))
        p = subprocess.run(["bash", os.path.join(HERE, "..", script), *args], cwd=tmp, capture_output=True, text=True)
        control("macOS on Intel is refused by " + script, p.returncode == 1 and RETIRED in p.stderr and sorted(os.listdir(tmp)) == ["installed", "root", "source", "unpacked"],
                p.stderr.strip()[:160])

# ---------------------------------------------------------------- what is compared before a release is public


def an_archive(directory, platform, program=b"p", alpine=(("musl", "1.2.5-r24"), ("gmp", "6.3.0-r4")), tag=TAG):
    """A bundle's archive with the little that these comparisons read."""
    rows = "".join("%s\t%s\tMIT\tAlpine %s %s (aports %s)\t%s\n" % (n, v, n, v, "a" * 40, n) for n, v in alpine) if platform.startswith("linux") else ""
    path = os.path.join(directory, "himitsu-bako-%s-%s.tar.gz" % (tag, platform))
    with tarfile.open(path, "w:gz") as t:
        for name, data in (("libexec/himitsu-bako/himitsu-bako", program), ("licenses/COMPONENTS.tsv", rows.encode() + b"libgcc\t15.2.0-r2\tGPL\tAlpine gcc 15.2.0-r2; x\tlibgcc\n" * bool(rows))):
            m = tarfile.TarInfo("./" + name)
            m.size = len(data)
            t.addfile(m, io.BytesIO(data))
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


with tempfile.TemporaryDirectory() as tmp:
    sums = {p: an_archive(tmp, p) for p in R.PLATFORMS}
    lines = R.identities(tmp, TAG)
    digest = hashlib.sha256(b"p").hexdigest()
    control("the identities of a bundle: each program, and Alpine's packages", lines == sorted(
        [(p, "program", digest) for p in R.PLATFORMS] + [(p, "alpine " + n, v) for p in ("linux-arm64", "linux-x64") for n, v in (("gmp", "6.3.0-r4"), ("libgcc", "15.2.0-r2"), ("musl", "1.2.5-r24"))]), repr(lines)[:200])
    control("a bundle whose identities were tested", R.untested(lines, lines) == [])
    other = [("linux-x64", "program", "f" * 64)]
    control("a second tested form of a program", R.untested([x for x in lines if x[:2] != ("linux-x64", "program")] + other, lines + other) == [])
    got = R.untested([x for x in lines if x[:2] != ("linux-x64", "program")] + other, lines)
    control("a program that was not tested", len(got) == 1 and "linux-x64: program " + "f" * 64 in got[0], "; ".join(got))
    got = R.untested([(p, w, "1.2.6-r0" if w == "alpine musl" else v) for p, w, v in lines], lines)
    control("another version of an Alpine package", len(got) == 2 and all("alpine musl 1.2.6-r0" in g and "tested: 1.2.5-r24" in g for g in got), "; ".join(got))
    control("a new Alpine package", len(R.untested(lines + [("linux-x64", "alpine zlib", "1")], lines)) == 1)
    control("an Alpine package that is gone", len(R.untested([x for x in lines if x[:2] != ("linux-x64", "alpine gmp")], lines)) == 1)
    refuses("a list of tested identities with nothing for a platform", lambda: R.untested(lines, [x for x in lines if x[0] != "macos-arm64"]), "says nothing about macos-arm64")
    receipts = os.path.join(tmp, "receipts")

    def write_receipts(**change):
        for p in R.PLATFORMS:
            d = os.path.join(receipts, "notice-receipts-" + p)
            os.makedirs(d, exist_ok=True)
            of = {"archive": "himitsu-bako-%s-%s.tar.gz" % (TAG, p), "sha256": sums[p], "record": {"compared": "the one that the archive carries"}, "program read from": "https://github.com/OWNER/NAME.git"}
            for name, body in (("archive-only", dict(of, level="archive only", faults=[], components=[1])), ("with-build-evidence", dict(of, level="with build evidence", faults=[], components=[1])),
                               ("controls", dict(of, controls=[{"control": "c", "holds": True}] * R.FEWEST_CONTROLS))):
                if p == "linux-x64":
                    body.update(change.get(name.replace("-", "_"), {}))
                with open(os.path.join(d, name + ".json"), "w") as f:
                    json.dump(dict(body, platform=p.replace("-", "_")), f)

    write_receipts()
    control("receipts without a fault, for the archives of the bundle", R.receipt_faults(receipts, tmp, TAG) == [], "; ".join(R.receipt_faults(receipts, tmp, TAG)))
    for name, words, change in (("a receipt with a fault", "1 faults", {"archive_only": {"faults": [{"kind": "text"}]}}), *(("a receipt of another archive: " + k, "is of another archive", {k: {"sha256": "0" * 64}}) for k in ("archive_only", "with_build_evidence", "controls")),
                                *(("a receipt by another record: " + k, "went by another record", {k: {"record": {"compared": "not the one that the archive carries"}}}) for k in ("archive_only", "with_build_evidence", "controls")),
                                *(("a receipt that took the program from a checkout: " + k, "took the program's source from", {k: {"program read from": "/a/checkout"}}) for k in ("archive_only", "with_build_evidence", "controls")),
                                *(("a receipt that names no archive: " + k, "does not say of which archive", {k: {"archive": None, "sha256": None}}) for k in ("archive_only", "with_build_evidence", "controls")),
                                ("a receipt of the wrong level", "is not of the level", {"with_build_evidence": {"level": "archive only"}}), ("a receipt that names no component", "names no component", {"archive_only": {"components": []}}),
                                ("a control that does not hold", "does not hold: c", {"controls": {"controls": [{"control": "c", "holds": False}] * R.FEWEST_CONTROLS}}), ("too few controls", "3 controls", {"controls": {"controls": [{"control": "c", "holds": True}] * 3}})):
        write_receipts(**change)
        got = R.receipt_faults(receipts, tmp, TAG)
        control(name, bool(got) and all(words in g and "linux-x64" in g for g in got), "; ".join(got)[:160])
    os.remove(os.path.join(receipts, "notice-receipts-macos-arm64", "controls.json"))
    write = R.receipt_faults(receipts, tmp, TAG)
    control("a receipt that is missing", any("macos-arm64" in g and "controls.json" in g for g in write), "; ".join(write)[:160])

# ---------------------------------------------------------------- the documented commands

DOC = "# T\n## A\n```bash\none\n```\ntext\n### Sub\n```bash\n# two\n## three\n```\n```nix\nno\n```\n## B\n```bash\nfour\n```\n## C\n"
control("a section's bash blocks, sub-sections included", D.commands(DOC, "## A") == ["one\n", "# two\n## three\n"], repr(D.commands(DOC, "## A")))
refuses("a heading that is not there", lambda: D.commands(DOC, "## D"), "0 headings")
refuses("a section without commands", lambda: D.commands(DOC, "## C"), "no commands")

# ---------------------------------------------------------------- one version everywhere

TREE_NOW = N.read(os.path.join(HERE, "../../.."))
VERSION, BEFORE = N.headings(TREE_NOW["CHANGELOG.md"])[:2]
control("this tree declares one version everywhere", N.faults(TREE_NOW) == [], "; ".join(N.faults(TREE_NOW))[:300])


def with_line(path, line):
    return dict(TREE_NOW, **{path: TREE_NOW.get(path, "") + line + "\n"})


for path in ("docs/usage.md", "src/HimitsuBako/Core/Args.hs", "a/new/file.txt", "docs/installation.md"):
    got = N.faults(with_line(path, "himitsu-bako %s" % BEFORE))
    control("the version before in a place that nobody listed: " + path, len(got) == 1 and got[0].startswith(path + ":") and "still says" in got[0], "; ".join(got)[:160])
control("a longer number that only contains it", N.faults(with_line("docs/usage.md", "1%s and %s1" % (BEFORE, BEFORE))) == [])
# The declaration itself is changed: the same number can stand in the text before it.
for path, around, _ in N.DECLARED[1:]:
    text = TREE_NOW[path]
    declared = re.search(around % N.V, text, re.M)
    got = N.faults(dict(TREE_NOW, **{path: text[:declared.start(1)] + "9.9.9" + text[declared.end(1):]}))
    control("another version declared in %s (%s)" % (path, around % "VERSION"), any(g.startswith(path + " declares 9.9.9") for g in got), "; ".join(got)[:140])
for path in sorted({d[0] for d in N.DECLARED[1:]}):
    got = N.faults({p: t for p, t in TREE_NOW.items() if p != path})
    control("a declaration that is not found: " + path, any(g.startswith(path + ": 0 of ") for g in got), "; ".join(got)[:140])
got = N.faults(dict(TREE_NOW, **{"README.md": TREE_NOW["README.md"].replace("```bash\nmise use", "```bash\necho planted\nmise use", 1)}))
control("a documented command that the verification of a release does not expect", len(got) == 1 and "the commands are" in got[0], "; ".join(got)[:160])
got = N.faults(dict(TREE_NOW, **{"CHANGELOG.md": TREE_NOW["CHANGELOG.md"].replace("## Unreleased\n\n", "", 1)}))
control("a changelog without its Unreleased part", got == ["CHANGELOG.md does not begin with an Unreleased part"], "; ".join(got))

# The commands for installing by hand, on every kind of machine: which file they ask for. uname, sysctl and curl are
# stand-ins; the first curl fails, so nothing goes on.
BY_HAND = "".join(D.commands(TREE_NOW["docs/installation.md"], D.SECTIONS["guide-by-hand"][1])[:1])
for machine, silicon, wanted in (("Darwin arm64", "1", "macos-arm64"), ("Darwin x86_64", "1", "macos-arm64"), ("Darwin x86_64", "", None), ("Darwin x86_64", "0", None),
                                 ("Linux aarch64", "", "linux-arm64"), ("Linux x86_64", "", "linux-x64"), ("Linux riscv64", "", None)):
    with tempfile.TemporaryDirectory() as tmp:
        for tool, body in (("uname", "echo '%s'" % machine), ("sysctl", "[ -z '%s' ] && exit 1; echo '%s'" % (silicon, silicon)), ("curl", 'echo "$@" >> "%s/asked"; exit 22' % tmp)):
            with open(os.path.join(tmp, tool), "w") as f:
                f.write("#!/bin/sh\n%s\n" % body)
            os.chmod(os.path.join(tmp, tool), 0o755)
        p = subprocess.run(["bash", "-eo", "pipefail", "-c", BY_HAND.replace("/usr/sbin/sysctl", os.path.join(tmp, "sysctl"))], cwd=tmp, capture_output=True, text=True,
                           env={"PATH": tmp + ":/usr/bin:/bin", "HOME": tmp})
        asked = open(os.path.join(tmp, "asked")).read().split() if os.path.exists(os.path.join(tmp, "asked")) else []
        says = "himitsu-bako %s has no archive for this machine: %s" % (VERSION, machine)
        if wanted:
            holds = asked == ["-fLO", "https://github.com/%s/releases/download/v%s/himitsu-bako-v%s-%s.tar.gz" % (D.REAL, VERSION, VERSION, wanted)] and says not in p.stdout
        else:
            holds = not asked and says in p.stdout and p.returncode != 0
        control("installing by hand on %s%s" % (machine, ", Apple silicon" if silicon == "1" else ""), holds, " ".join(asked)[-60:] or p.stdout.strip())

# ---------------------------------------------------------------- the real clipboard

HOSTED = {"GITHUB_ACTIONS": "true", "RUNNER_ENVIRONMENT": "github-hosted"}
for backend in ("macos", "x11", "wayland"):
    control("the %s clipboard is refused on a machine that is kept" % backend,
            all(E.refusal(backend, env) for env in ({}, {"CI": "true"}, {"GITHUB_ACTIONS": "true"},
                                                    {"RUNNER_ENVIRONMENT": "github-hosted"},
                                                    dict(HOSTED, RUNNER_ENVIRONMENT="self-hosted"))), str(E.refusal(backend, {})))
    control("and used on a hosted runner", E.refusal(backend, HOSTED) is None)
control("the stand-in is accepted anywhere", E.refusal("substitute", {}) is None and E.refusal("substitute", HOSTED) is None)

# ---------------------------------------------------------------- the native part of the program

NATIVE, LINKED = ["hb-1/cbits/enclave.m", "hb-1/app/Main.hs"], b"\0/System/Library/Frameworks/LocalAuthentication.framework/Versions/A/LocalAuthentication\0"
for name, platform, program, source, fault in (
        ("linked on macOS", "macos", LINKED, NATIVE, None),
        ("a version without one", "macos", b"", ["hb-1/app/Main.hs"], None),
        ("no trace on Linux", "linux", b"", NATIVE, None),
        ("left out on macOS", "macos", b"", NATIVE, "is not linked"),
        ("linked, and not in the source", "macos", LINKED, [], "LocalAuthentication is linked"),
        ("its function on Linux", "linux", b"hb_enclave_unwrap", NATIVE, "a function of the native part"),
        ("the stand-in on macOS", "macos", LINKED + H.STAND_IN, NATIVE, "the stand-in of a test build"),
        ("the stand-in on Linux", "linux", H.STAND_IN, NATIVE, "the stand-in of a test build")):
    found = H.native_part(platform, program, source)
    control("native part: " + name, found == [] if fault is None else len(found) == 1 and fault in found[0], "; ".join(found))

print("selftest: %d failed" % len(failed))
sys.exit(1 if failed else 0)
