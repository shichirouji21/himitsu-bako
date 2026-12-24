"""Negative controls of the release scripts that need no build: each plants one fault and requires the
check to name it, beside the faultless case that must pass.

  python3 -I -B selftest.py
"""

import contextlib
import hashlib
import io
import os
import re
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import components as C  # noqa: E402
import documented as D  # noqa: E402
import e2e as E  # noqa: E402
import record as K  # noqa: E402
import release as R  # noqa: E402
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


# ---------------------------------------------------------------- notices and sources

EXES = ("himitsu-bako", "xclip")
OBSERVED = [("himitsu-bako", "himitsu-bako", "1"), ("himitsu-bako", "gmp", "6"), ("himitsu-bako", "musl", "2"),
            ("xclip", "xclip", "3"), ("xclip", "libx11", "4"), ("xclip", "musl", "2"), ("xclip", "libgcc", "5")]
NOTICES = [(c, v, "licence", "origin", c) for c, v in sorted({row[1:] for row in OBSERVED})]
TEXTS = {n[4] for n in NOTICES}
SOURCES = {"gmp", "xclip", "libx11", "musl"}


def found(executables=EXES, observed=OBSERVED, notices=NOTICES, texts=TEXTS, sources=SOURCES, extracts=SOURCES):
    return C.problems(executables, observed, notices, texts, sources, extracts)


def notices_control(name, words, **change):
    got = found(**change)
    control(name, len(got) == 1 and words in got[0], "; ".join(got) or "nothing found")


control("a complete archive has no problem", not found(), "; ".join(found()))
notices_control("a linked library without a notice", "libx11 4 is inside xclip and has no notice",
                notices=[n for n in NOTICES if n[0] != "libx11"])
notices_control("a notice for something that is not inside", "a notice for zlib 9, which is in no executable",
                notices=NOTICES + [("zlib", "9", "licence", "origin", "xclip")])
notices_control("a notice without its text", "no licence text for musl 2", texts=TEXTS - {"musl"})
notices_control("a library in a GPL executable without its source", "libx11 needs its source", sources=SOURCES - {"libx11"})
notices_control("GMP without its source", "gmp needs its source", sources=SOURCES - {"gmp"})
notices_control("a source without the extract of its notices", "the source of musl is there, and no notice of it in licenses/musl/NOTICES-IN-SOURCE.txt",
                extracts=SOURCES - {"musl"})
control("a source that is known to have no notice", not found(sources=SOURCES | {"gtk-shell"}))
notices_control("an executable with nothing observed inside", "nothing was observed inside fzf", executables=EXES + ("fzf",))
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
control("GNU ld's map: members and objects, not an archive nothing was taken from",
        C.linked_files(GNU, "xclip", "/b") == ["/b/xclip.o", "/usr/lib/crt1.o", "/usr/lib/libX11.a", "/usr/lib/libc.a"],
        repr(C.linked_files(GNU, "xclip", "/b")))
refuses("a relative path in a map, and nobody said of which directory", lambda: C.linked_files(GNU, "xclip"),
        "names xclip.o, relative to a directory that was not given")
control("Apple's map: archives and objects, not the system's shared libraries",
        C.linked_files(APPLE, "himitsu-bako") == ["/b/Main.o", "/ghc/libHSbase-4.20.2.0-a.a"])
refuses("an Apple map of something else", lambda: C.linked_files(APPLE, "xclip"), "not the linker map of xclip")
refuses("an empty map", lambda: C.linked_files("", "xclip"), "not a linker map")
refuses("a map that names no file", lambda: C.linked_files("Linker script and memory map\n", "xclip"), "names no file")
OWNERS = [("/usr/lib/", "all", "1"), ("/usr/lib/libX11.a", "libx11", "4"), ("/b/", "-", "-")]
control("the most specific owner counts", C.owner_of("/usr/lib/libX11.a", OWNERS) == ("libx11", "4"))
refuses("a linked file that nothing owns", lambda: C.owner_of("/opt/libz.a", OWNERS), "nothing owns the linked file /opt/libz.a")
refuses("a file whose name only begins like an owned one", lambda: C.owner_of("/opt/liba.abc/x.o", [("/opt/liba.a", "a", "1")]),
        "nothing owns the linked file /opt/liba.abc/x.o")


def with_member(entry):
    """The owners of everything in the GNU map when the tool's build also linked this member."""
    text = GNU.replace("\n\nDiscarded", "\n%s\n                              xclip.o (foo)\n\nDiscarded" % entry)
    owners = [("/usr/lib/", "all", "1"), ("/b/xclip.o", "-", "-"), ("/b/src/libown.a", "-", "-")]
    return sorted({C.owner_of(f, owners)[0] for f in C.linked_files(text, "xclip", "/b")})


control("a library of the tool's own, by a relative path", with_member("src/libown.a(a.o)") == ["-", "all"])
control("the same as a thin archive, whose members are named as files", with_member("src/libown.a.p/a.c.o") == ["-", "all"])
refuses("a relative archive that nothing owns", lambda: with_member("subprojects/foo/libfoo.a(foo.c.o)"),
        "nothing owns the linked file /b/subprojects/foo/libfoo.a")
refuses("a member of a relative thin archive that nothing owns", lambda: with_member("subprojects/foo/libfoo.a.p/foo.c.o"),
        "nothing owns the linked file /b/subprojects/foo/libfoo.a.p/foo.c.o")

# ---------------------------------------------------------------- generated code, and works inside a library

LOG = """[1/9] /usr/bin/wayland-scanner client-header ../src/protocol/own.xml src/protocol/own.h
[2/9] /usr/bin/wayland-scanner private-code ../src/protocol/own.xml src/protocol/own.c
[3/9] /usr/bin/wayland-scanner private-code //usr/share/wayland-protocols/shell.xml src/protocol/shell.c
"""
PACKAGES = [("/usr/share/wayland-protocols/shell.xml", "wayland-protocols", "1")]


def descriptions(log=LOG, packages=PACKAGES, reviewed=("own.xml",)):
    return C.description_owners(log, "/b", packages, {name: "own-protocol" for name in reviewed}, "w-2")


control("generated code: the system's description and a reviewed one",
        descriptions() == [("/b/src/protocol/libown.a", "own-protocol", "w-2"), ("/b/src/protocol/libshell.a", "wayland-protocols", "1")],
        repr(descriptions()))
refuses("a description without a reviewed entry", lambda: descriptions(reviewed=()),
        "nothing owns the description ../src/protocol/own.xml, and it has no reviewed entry")
refuses("a description of the system that no package owns", lambda: descriptions(packages=[]), "nothing owns the description //usr/share")
refuses("a log without generated code", lambda: descriptions(log=""), "names no generated code")

MEMBERS = {("/ghc/libHSrts-1.0.2_thr.a", "Hash.thr_o"), ("/ghc/libHSunix-2.8.7.0-a.a", "execvpe.o")}


def inner(objects, platforms, others="", library="libHSunix", platform="linux_x64", symbols="(unixzm2_SystemziPosixziFiles_x_info)"):
    return C.inner_works(MEMBERS, symbols, [(library, objects, platforms, others, "work", "0")], platform)


control("a work inside a library that is linked", inner("Hash", "all", library="libHSrts") == [("work", "0")])
control("the same on a platform that its entry names", inner("execvpe", "macos_arm64 linux_x64") == [("work", "0")])
control("a work that is not linked here, and its entry says so", inner("Gone", "macos_arm64") == [])
control("a work that counts where it is linked", inner("execvpe", "any") == [("work", "0")] and inner("Gone", "any") == [])
refuses("an entry whose object is not linked", lambda: inner("Gone Lost", "all"),
        "work was reviewed as part of libHSunix on linux_x64, and no such object is linked")
refuses("an object that is linked on a platform its entry does not name", lambda: inner("execvpe", "macos_arm64"),
        "execvpe of libHSunix is linked on linux_x64, and the entry of work does not name that platform")
control("the same when the entry says that the object is there without the work", inner("execvpe", "macos_arm64", "linux_x64") == [])
control("a work that no platform links, known by its symbols", inner("symbol:SystemziPosixziDynamicLinkerziModule", "none") == [])
refuses("the same on the day it is linked", lambda: inner("symbol:SystemziPosixziFiles", "none"),
        "symbol:SystemziPosixziFiles of libHSunix is linked on linux_x64, and the entry of work does not name that platform")
control("the symbols of what is linked, in GNU ld's map and in Apple's",
        "(XSync)" in C.linked_symbols(GNU) and "_main" in C.linked_symbols(APPLE) and "_unused" not in C.linked_symbols(APPLE))
control("an object that Apple's linker removed again is not linked",
        C.linked_members(APPLE, "himitsu-bako", removed=False) == {("/b/Main.o", "")}, repr(C.linked_members(APPLE, "himitsu-bako", removed=False)))

# ---------------------------------------------------------------- objects made elsewhere, and notices in a source

TREE = {"one.c": ["int one;"], "two.c": ['#include "three.c"\n  #  include <X11/other/transport.c>\n'], "three.c": [""], "four.S": [""]}


def elsewhere(*members, reviewed=(), trees=(("q", TREE),)):
    owners = [("/usr/lib/libq.a", "q", "1"), ("/usr/lib/libgcc.a", "libgcc", "1"), ("/b/libown.a", "-", "-")]
    others = {("/usr/lib/libgcc.a", "x.o"), ("/b/libown.a", "y.o")}
    return C.made_elsewhere({("/usr/lib/libq.a", m) for m in members} | others, owners, dict(trees), set(reviewed))


control("objects whose source is there, beside the runtime library and the tool's own code", elsewhere("one.o", "libq_la-four.o", "") == [])
control("a library whose source is not at hand", elsewhere("one.o", "gen.lo", reviewed=[("libq", "gen")], trees=())
        == ["the source of q is not at hand, so nobody looked at what libq was made from"], repr(elsewhere("one.o", trees=())))
control("an object without a source file", elsewhere("gen.lo") == ["gen.lo of libq has no source file in the source of q"])
control("an object that includes a code file of another project",
        elsewhere("two.c.o") == ["two.c.o of libq includes X11/other/transport.c, which the source of q does not have"], repr(elsewhere("two.c.o")))
control("both, with their entries", elsewhere("gen.lo", "two.c.o", reviewed=[("libq", "gen"), ("libq", "two")]) == [])

GRANT = "\n *\n * Do as you like.\n"
FILES = [("a.c", "/*\n * Copyright (c) 1988 by Planted Holder" + GRANT + " */\nint a;"),
         ("b.c", "/* Copyright 1990, 1991,\n * 1992 Second Holder" + GRANT + " * Copyright 1993 Third Holder\n *\n * Ask first. */"),
         ("c.S", "# (C) Copyright 1994 Fourth Holder\n# Ask first.\nnop\n"), ("d.h", "/* nothing */ char *s = \"Copyright 1999 In A String\";"),
         ("e.xml", "<copyright>\n  Copyright \u00a9 2015 Fifth Holder\n\n  Ask first.\n</copyright>")]
control("the notices in a source: each holder with its own text",
        C.notices_in(FILES) == [(["Copyright (c) 1988 by Planted Holder", "Copyright 1990, 1991, 1992 Second Holder"], "Do as you like.", ["a.c", "b.c"]),
                                (["Copyright 1993 Third Holder", "(C) Copyright 1994 Fourth Holder", "Copyright \u00a9 2015 Fifth Holder"], "Ask first.", ["b.c", "c.S", "e.xml"])],
        repr(C.notices_in(FILES)))
control("the extract says what it is, and names the authority",
        all(w in C.extract("q", "in licenses/sources/q", FILES) for w in ("extract by search", "does not claim to be complete", "in licenses/sources/q", "Planted Holder")))
with tempfile.TemporaryDirectory() as tmp:
    os.makedirs(os.path.join(tmp, "q"))
    for name, text, holds in (("NOTICES-IN-SOURCE.txt", "== notices", False), ("LICENSE", "", False), ("COPYING", "text", True)):
        with open(os.path.join(tmp, "q", name), "w") as f:
            f.write(text)
        control("a licence text %s" % ("is there" if holds else "is missing, whatever else lies beside it: " + name), C.holds_text(os.path.join(tmp, "q")) == holds)
control("a source without a notice says so", "No such comment was found." in C.extract("q", "there", [("d.h", "int d;")]))
control("what a file says of itself, up to the first empty line",
        C.statement("/* first */\n/*\n  A thing by Somebody.\n  Free.\n\n  More. */", "x.c", ["Somebody"]) == "A thing by Somebody.\nFree.\n")
control("the same with a second comment, whole",
        C.statement("/* By Somebody.\n\n More. */ int x; /* Terms.\n\n All of them. */", "x.c", ["Somebody", "Terms"]) == "By Somebody.\n\nTerms.\n\nAll of them.\n")
refuses("a file that does not say it", lambda: C.statement("/* first */", "x.c", ["Somebody"]), "no comment in x.c has 'Somebody' in it")


def shell(script, *args):
    """A snippet with the pins and the helpers of the build: its exit status and what it says."""
    here = os.path.dirname(os.path.abspath(__file__))
    p = subprocess.run(["bash", "-c", '. "$0/pins.sh"; . "$0/lib.sh"; ' + script, here, *args], capture_output=True, text=True)
    return p.returncode, p.stderr.strip()


pins = ("GHC_SOURCE_SHA256", "XCLIP_COMMIT", "WL_CLIPBOARD_COMMIT", "LIBXAU_SHA256", "LIBXT_SHA256")
control("the sources that are pinned are those that were read", shell("; ".join("reviewed " + p for p in pins)) == (0, ""))
for name in pins:
    got = shell("%s=another; reviewed %s" % (name, name))
    control("another source without a new review: " + name, got[0] == 1 and "is not the source that was read" in got[1], got[1][:110])
with tempfile.TemporaryDirectory() as tmp:
    # A compiler's documentation with the licences of two of its libraries, and a program that has one of them inside.
    for library in ("base-1", "stm-2"):
        os.makedirs(os.path.join(tmp, "share/doc/x-ghc-9.10.3", library))
        with open(os.path.join(tmp, "share/doc/x-ghc-9.10.3", library, "LICENSE"), "w") as f:
            f.write("text")
    for library, version, wanted in (("base", "1", (0, "")), ("stm", "2", (1, "GHC's library stm was not read for the works of others"))):
        with open(os.path.join(tmp, "OBSERVED.tsv"), "w") as f:
            f.write("himitsu-bako\t%s\t%s\n" % (library, version))
        got = shell('GHC_VERSION=9.10.3 LICENCE_DIR=$1; haskell_notices "$1"', tmp)
        control("a library of GHC that %s" % ("was read" if wanted[0] == 0 else "was not read comes into the program"),
                got[0] == wanted[0] and wanted[1] in got[1], got[1][:110])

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
        C.embedded_modules(upstream()) == [("hpke", "v0.2.0"), ("x/sys", "v0.1.0"), ("runtime", "1.2.3")])
refuses("an executable without the record", lambda: C.embedded_modules(b"\x7fELF" + b"\0" * 64), "no embedded build information")
refuses("a record without modules", lambda: C.embedded_modules(upstream(deps=())), "unreadable build information")
refuses("two modules with the same name on different hosts", lambda: C.embedded_modules(upstream(
    deps=("example.org/x/sys\tv0.1.0\th1:a", "elsewhere.org/x/sys\tv0.3.0\th1:b"))), "not distinct without their hosts")
refuses("a module that is named like the runtime", lambda: C.embedded_modules(upstream(
    deps=("example.org/runtime\tv0.1.0\th1:a",))), "not distinct without their hosts")
observed = [("fzf", c, v) for c, v in C.embedded_modules(upstream())]
listed = [(c, v, "licence", "origin", "t") for _, c, v in observed if c != "hpke"]
control("a module list that lacks one embedded module",
        C.problems(("fzf",), observed, listed, {"t"}, set(), set()) == ["hpke v0.2.0 is inside fzf and has no notice"])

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
for path in sorted({d[0] for d in N.DECLARED[1:]}):
    got = N.faults(dict(TREE_NOW, **{path: TREE_NOW[path].replace(VERSION, "9.9.9", 1)}))
    control("another version declared in " + path, any(g.startswith(path) for g in got), "; ".join(got)[:140])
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

print("selftest: %d failed" % len(failed))
sys.exit(1 if failed else 0)
