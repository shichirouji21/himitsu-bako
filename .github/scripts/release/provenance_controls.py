"""Shows on a platform's real archive that provenance.py rejects each kind of fault, for the property that is broken.

  python3 provenance_controls.py --root UNPACKED_ARCHIVE --platform PLATFORM --work DIR --evidence DIR --archive FILE
                                 [--program REPOSITORY] [--receipt FILE]

First the archive as it is must pass, with the build's evidence and without. Then each control plants one fault in a copy that
is held in memory, in the record, in the evidence or in what is fetched. It holds when the check reports exactly the kinds of
fault that the plant is, and only about what was planted: red for another reason is not enough. --work is the directory of the check itself, whose sources are used again."""

import argparse
import copy
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import notices as W  # noqa: E402
import provenance as P  # noqa: E402
import readers  # noqa: E402
import record  # noqa: E402
import sources  # noqa: E402


class Bench:
    def __init__(self, a):
        self.a, self.results, self.patched = a, [], []
        self.planted = tempfile.mkdtemp(prefix="planted-", dir=a.work)
        self.archive = P.load(a.root, a.platform)
        self.evidence = P.read_evidence(a.evidence, a.archive)
        self.ref = P.Reference(os.path.abspath(a.work), self.archive, a.program)
        self.linux = a.platform.startswith("linux")

    def case(self, name, plant, wanted, about, evidence=True, searching=False, level="with build evidence"):
        """plant(archive, ref, evidence) changes copies. wanted: the kinds of fault that must be reported, all of them and no other;
        about: whom every fault must be about, by the whole name, or by the beginning of a path when that ends in "/"."""
        archive = copy.copy(self.archive)
        archive.files, archive.executables = dict(self.archive.files), dict(self.archive.executables)
        archive._upstream = {}
        archive.record = copy.deepcopy(self.archive.record)
        archive.dismissed, archive.reviewed = copy.deepcopy(self.archive.dismissed), dict(self.archive.reviewed)
        archive.build_scripts, archive.rests_on_reading = list(self.archive.build_scripts), list(self.archive.rests_on_reading)
        ref = P.Reference(self.ref.work, archive, self.ref.program)
        ref.got, ref.told, ref.pins = dict(self.ref.got), dict(self.ref.told), dict(self.ref.pins)
        ref.shelf.got, ref.shelf.identity, ref.shelf.pins = dict(self.ref.shelf.got), dict(self.ref.shelf.identity), ref.pins
        ref.memo = self.ref.memo
        built = dict(self.evidence)
        plant(archive, ref, built)
        archive.read_tables()
        try:
            found, _, _ = P.check(archive, ref, built if evidence else None, searching=searching)
        except Exception as e:  # a check that comes to an end reports nothing, whatever the reason
            return self.note(name, False, "the check stopped: %s: %s" % (type(e).__name__, e), evidence and level or "archive only")
        finally:
            for module, what, kept in self.patched:
                setattr(module, what, kept)
            self.patched = []
        self.judge(name, found, wanted, about, evidence and level or "archive only")

    def patch(self, module, name, value):
        """Puts something else in the place of a function or a constant, for the case that is being planted."""
        self.patched.append((module, name, getattr(module, name)))
        setattr(module, name, value)

    def judge(self, name, found, wanted, about, level):
        stray = [f for f in found if not any(f.who == w or w.endswith("/") and f.who.startswith(w) for w in about)]
        kinds = {f.kind for f in found}
        shown = ["%s: %s: %s" % next(f for f in found if f.kind == k) for k in wanted if k in kinds]
        wrong = ["not reported: " + k for k in wanted if k not in kinds] + ["also reported: %s: %s: %s" % f for f in found if f.kind not in wanted or f in stray][:3]
        self.note(name, not wrong, "; ".join(wrong) or " || ".join(x[:200] for x in shown), level)

    def note(self, name, holds, detail, level):
        assert name not in [r["control"] for r in self.results if r["level"] == level], name
        self.results.append({"control": name, "holds": holds, "level": level, "reported": detail})
        print("%-4s %s\n     %s" % ("ok" if holds else "FAIL", name, detail[:300]), flush=True)


# ---------------------------------------------------------------- what is planted

def entry(ref, name):
    return next(c for c in ref.entries if c["name"] == name)


def replace(archive, old, new, names=("COMPONENTS.tsv", "OBSERVED.tsv", "NOTICE.md")):
    for n in names:
        archive.files[n] = archive.files[n].replace(old.encode(), new.encode())


def without(archive, name, place, exact=True):
    """Takes a component out of the archive with every trace."""
    for n, mark in (("COMPONENTS.tsv", name + "\t"), ("NOTICE.md", "| %s | " % name)):
        archive.files[n] = b"".join(x for x in archive.files[n].splitlines(True) if not x.startswith(mark.encode()))
    archive.files["OBSERVED.tsv"] = b"".join(x for x in archive.files["OBSERVED.tsv"].splitlines(True) if x.split(b"\t")[1:2] != [name.encode()])
    for n in [n for n in archive.files if n.startswith((place + "/", "sources/%s/" % name))]:
        del archive.files[n]


def drop(ref, name):
    ref.entries[:] = [c for c in ref.entries if c["name"] != name]


def rename(archive, old, new):
    for n in [n for n in archive.files if n.startswith(old + "/")]:
        archive.files[new + n[len(old):]] = archive.files.pop(n)


def swapped(info, archive):
    """BUILD-INFO.txt of the other kind: a candidate for a tag, or the other way round."""
    tag = "v" + row_of(archive, record.PROGRAM)[1]
    one, other = ("(tag %s)" % tag).encode(), ("(candidate for %s, not a tag)" % tag).encode()
    return info.replace(one, other) if one in info else info.replace(other, one)


def flip(data):
    return data[:len(data) // 2] + bytes([data[len(data) // 2] ^ 1]) + data[len(data) // 2 + 1:]


def line(archive, table, begins, change):
    """Changes the one line of a table that begins so; change gives the new line, or None to take it out."""
    lines = archive.files[table].decode().splitlines(True)
    at = [n for n, x in enumerate(lines) if x.startswith(begins)]
    assert len(at) == 1, (table, begins, at)
    lines[at[0]] = change(lines[at[0]]) or ""
    archive.files[table] = "".join(lines).encode()


def both(archive, row, change):
    """Changes a component's fields in COMPONENTS.tsv and in NOTICE.md alike."""
    new = change(list(row))
    line(archive, "COMPONENTS.tsv", "\t".join(row[:3]) + "\t", lambda x: "\t".join(new) + "\n")
    line(archive, "NOTICE.md", "| %s | %s | %s |" % row[:3], lambda x: "| %s | %s | %s | %s | `licenses/%s` |\n" % tuple(new))


def row_of(archive, name, version=None):
    return next(x for x in archive.rows if x[0] == name and version in (None, x[1]))


def agree(archive, ref, name, **change):
    """The record says something else of a component, and the archive has what the packaging makes of that: its texts, its extract and
    its lines in the tables. The check has to see it by what the component or its source says itself."""
    c, old = next(c for c in ref.entries if c["name"] == name and archive.platform in record.platforms(c)), row_of(archive, name)
    exe, version, place = c["inside"][0], old[1], old[4]
    for n in [n for n in archive.files if n == place or n.startswith(place + "/")]:
        del archive.files[n]
    c.update(change)
    for item in c["text"]:
        for filename, data, _ in P.text_of(ref, c, item, exe):
            archive.files[place if place.endswith(".LICENSE") else "%s/%s" % (place, filename or "LICENSE")] = data
    origin = P.origin_of(c, ref, version)
    if c.get("extract"):
        tables = {e: ref.once("table", archive.executables[e], readers.function_table) for e in record.UPSTREAM}
        files = {n: b.decode("utf-8", "replace") for n, b in P.covered(ref, c, tables, archive).items()}
        authority = "in licenses/sources/" + c.get("in", name) if "source" in c["asks"].split() else origin
        archive.files["%s/%s" % (place, P.EXTRACT)] = W.extract("%s %s" % (name, version), authority, files).encode()
    both(archive, old, lambda f: [f[0], f[1], c["licence"], origin + (". " + c["why"] if c.get("why") else ""), f[4]])


def only_in(archive, ref, name, *executables):
    """The record names other executables for a component, and the archive's table follows it."""
    c = next(c for c in ref.entries if c["name"] == name and archive.platform in record.platforms(c))
    lines = archive.files["OBSERVED.tsv"].decode().splitlines(True)
    mine = [x for x in lines if x.split("\t")[1] == name and x.split("\t")[0] in c["inside"]]
    assert len(mine) == len(c["inside"]) and set(executables) != set(c["inside"]), (name, mine)
    c["inside"] = list(executables)
    archive.files["OBSERVED.tsv"] = "".join(sorted([x for x in lines if x not in mine] + ["\t".join([e, *mine[0].split("\t")[1:]]) for e in executables])).encode()


def repacked(data, change, *more):
    """A tar archive again, readable as before, with what change(name, content) makes of its files, and with more members first."""
    out = io.BytesIO()
    with tarfile.open(fileobj=io.BytesIO(data)) as old, tarfile.open(fileobj=out, mode="w:gz", compresslevel=1) as new:
        for name in more:
            new.addfile(tarfile.TarInfo(name))
        for m in old:
            content = change(m.name, old.extractfile(m).read()) if m.isreg() else None
            m.size = len(content or b"")
            new.addfile(m, io.BytesIO(content) if content is not None else None)
    return out.getvalue()


def controls(b):
    ghc = b.ref.files("ghc")
    byte = "haskell/bytestring-0.12.2.0"

    # ---------------------------------------------------------------- texts
    b.case("the compiler's licence in the place of a library's own", lambda a, r, e: a.files.update({byte + "/LICENSE": ghc["LICENSE"]}), ["text"], ["bytestring"])

    def other_file(a, r, e):
        entry(r, "process")["text"] = ["test/LICENSE"]
        a.files["haskell/process-1.6.26.1/LICENSE"] = ghc["libraries/process/test/LICENSE"]
    b.case("record and archive agree on another licence file in the library's source", other_file, ["record", "text"], ["process"])
    b.case("a shipped notice with one bit changed", lambda a, r, e: a.files.update({"wuffs/LICENSE": flip(a.files["wuffs/LICENSE"])}), ["text"], ["wuffs"])
    b.case("a notice that is missing", lambda a, r, e: a.files.pop("haskell/deepseq-1.5.0.0/LICENSE"), ["missing"], ["deepseq"])

    def shorter(place, keep):
        return lambda a, r, e: a.files.update({place + "/LICENSE": b"".join(x for n, x in enumerate(a.files[place + "/LICENSE"].splitlines(True)) if keep(n))})
    b.case("a statement cut from a file with one line left out", shorter("xxHash", lambda n: n != 9), ["statement"], ["xxHash"])
    b.case("a statement cut from a file with one bit changed", lambda a, r, e: a.files.update({"xxHash/LICENSE": flip(a.files["xxHash/LICENSE"])}), ["statement"], ["xxHash"])
    b.case("a file that nothing accounts for", lambda a, r, e: a.files.update({"zlib/LICENSE": b"planted"}), ["unknown"], ["zlib/LICENSE"])
    b.case("an empty directory, or a link", lambda a, r, e: a.files.update({"zlib-1.3.1": None}), ["unknown"], ["zlib-1.3.1"])

    # ---------------------------------------------------------------- what the tables say
    def other_name(a, r, e):
        entry(r, "time")["licence"] = "BSD-3-Clause"
        both(a, row_of(a, "time"), lambda f: f[:2] + ["BSD-3-Clause"] + f[3:])
    b.case("record and archive agree on another licence name than the library's Cabal file", other_name, ["licence", "notice"], ["time"])

    def other_version(a, r, e):
        replace(a, "bytestring\t0.12.2.0", "bytestring\t0.12.1.0")
        replace(a, "| bytestring | 0.12.2.0", "| bytestring | 0.12.1.0")
        replace(a, byte, "haskell/bytestring-0.12.1.0")
        rename(a, byte, "haskell/bytestring-0.12.1.0")
    b.case("another version of a library in every place of the archive", other_version, ["version", "place", "notice", "inside", "missing", "extract", "unknown"], ["bytestring", "haskell/bytestring-0.12.1.0/"])

    def other_module(a, r, e):
        for sep in ("\t", " | "):
            replace(a, "hpke%sv0.4.0" % sep, "hpke%sv0.3.0" % sep)
        replace(a, "age/hpke-v0.4.0", "age/hpke-v0.3.0")
        rename(a, "age/hpke-v0.4.0", "age/hpke-v0.3.0")
    b.case("another version of a module in every place of the archive", other_module, ["version", "place", "notice", "inside", "missing", "extract", "unknown"], ["hpke", "age/hpke-v0.3.0/"], evidence=False)

    def agreed(name, old, new):
        def plant(a, r, e):
            entry(r, name)["version"] = new
            both(a, row_of(a, name), lambda f: [f[0], new] + f[2:])
            replace(a, "\t%s\t%s\n" % (name, old), "\t%s\t%s\n" % (name, new), ("OBSERVED.tsv",))
        return plant
    b.case("record and archive agree on another version of age than its executable records", agreed("age", "1.3.1", "1.3.9"), ["version", "notice", "inside"], ["age"], evidence=False)
    b.case("record and archive agree on another version of the module that a work is in", agreed("blowfish", "x/crypto-v0.45.0", "x/crypto-v0.44.0"), ["version", "notice", "inside"], ["blowfish"], evidence=False)

    b.case("a record that names another version than the executable records", lambda a, r, e: entry(r, "age").update(version="1.3.9"), ["version"], ["age"], evidence=False)
    b.case("a record that names another licence than the library's Cabal file", lambda a, r, e: entry(r, "time").update(licence="BSD-3-Clause"), ["licence"], ["time"], evidence=False)
    cabal = "libraries/time/time.cabal"

    def other_library(a, r, e):
        r.got["ghc"] = dict(r.files("ghc"), **{cabal: re.sub(rb"(?m)^name:.*$", b"name: planted", ghc[cabal])})
    b.case("a directory of another library than the record says", other_library, ["record"], ["time"], evidence=False)
    origin = lambda change: lambda a, r, e: both(a, row_of(a, "bytestring"), lambda f: f[:3] + [change(f[3])] + f[4:])  # noqa: E731
    b.case("a text that is said to come from the installed compiler", origin(lambda o: "the documentation of the installed compiler"), ["origin", "notice"], ["bytestring"])
    b.case("a source that is named with another checksum", origin(lambda o: o.replace(b.ref.pins["GHC_SOURCE_SHA256"], "0" * 64)), ["origin", "notice"], ["bytestring"])
    b.case("a component whose line names another one's place", lambda a, r, e: both(a, row_of(a, "bytestring"), lambda f: f[:4] + ["haskell/base-4.20.2.0"]), ["place", "notice"], ["bytestring"])

    def second(a, r, e):
        f = row_of(a, "bytestring")[:4] + ("haskell/planted",)
        line(a, "COMPONENTS.tsv", "bytestring\t", lambda x: x + "\t".join(f) + "\n")
    b.case("a second line for a component", second, ["entry"], ["bytestring"])
    b.case("a line in OBSERVED.tsv that nothing shows", lambda a, r, e: a.files.update({"OBSERVED.tsv": a.files["OBSERVED.tsv"] + b"himitsu-bako\tzlib\t1.3.1\tlinked\n"}), ["inside"], ["zlib"])
    b.case("a line that OBSERVED.tsv lacks", lambda a, r, e: line(a, "OBSERVED.tsv", "himitsu-bako\txxHash\t", lambda x: None), ["inside"], ["xxHash"])
    b.case("a line of the table that NOTICE.md lacks", lambda a, r, e: line(a, "NOTICE.md", "| farsh | ", lambda x: None), ["notice"], ["farsh"])
    b.case("a line in NOTICE.md for something that is not there", lambda a, r, e: line(a, "NOTICE.md", "| farsh | ", lambda x: x + "| zlib | 1.3.1 | Zlib | made up | licenses/zlib |\n"), ["notice"], ["zlib"])
    b.case("a sentence in NOTICE.md that nobody wrote", lambda a, r, e: a.files.update({"NOTICE.md": a.files["NOTICE.md"] + b"\nEverything here is in the public domain.\n"}), ["notice"], ["NOTICE.md"])
    b.case("two lines of NOTICE.md in the other order", lambda a, r, e: a.files.update({"NOTICE.md": b"".join(sorted(a.files["NOTICE.md"].splitlines(True)))}), ["notice"], ["NOTICE.md"])
    b.case("what the licence asks to be said about relinking is taken out", lambda a, r, e: replace(a, "relinked with a modified", "built with a", ("NOTICE.md",)), ["notice"], ["NOTICE.md"])
    b.case("the pinned compiler is not named for linking again", lambda a, r, e: replace(a, r.pins["GHC_SHA256_" + a.platform], "", ("NOTICE.md",)), ["notice"], ["NOTICE.md"])
    sentence = entry(b.ref, "linux-sha512")["notice"]
    if b.a.platform.endswith("arm64"):
        b.case("the sentence about a file that names the kernel's code is missing", lambda a, r, e: line(a, "NOTICE.md", sentence, lambda x: None), ["notice"], ["linux-sha512"])
    else:
        b.case("that sentence on a platform without the file", lambda a, r, e: line(a, "NOTICE.md", "| age | ", lambda x: sentence + "\n" + x), ["notice"], ["linux-sha512"])
    b.case("another compiler in BUILD-INFO.txt", lambda a, r, e: replace(a, "toolchain: GHC 9.10.3", "toolchain: GHC 9.12.1", ("BUILD-INFO.txt",)), ["build info"], ["BUILD-INFO.txt"])
    b.case("another platform in BUILD-INFO.txt", lambda a, r, e: replace(a, "for " + a.platform.replace("_", "-"), "for macos-x64", ("BUILD-INFO.txt",)), ["build info"], ["BUILD-INFO.txt"])

    # ---------------------------------------------------------------- the record's choices: record and archive agree on a wrong one
    def agreed_on(name, **change):
        return lambda a, r, e: agree(a, r, name, **change)
    b.case("record and archive agree on another project's text for a module", agreed_on("hpke", source="curve25519-dalek"), ["record"], ["hpke"], evidence=False)
    b.case("record and archive agree on another module's text for a module", agreed_on("hpke", **{"in": "x/crypto", "text": ["LICENSE", "PATENTS"]}), ["record"], ["hpke"], evidence=False)

    def other_release(a, r, e):
        c = next(c for c in r.entries if c["name"] == "runtime" and "fzf" in c["inside"])
        r.entries.remove(c), r.entries.insert(0, c)
        a.rows.sort(key=lambda x: x[1] != "1.23.12")
        agree(a, r, "runtime", source="toolchain-1_25_5")
    b.case("record and archive agree on another release's text for a toolchain", other_release, ["record"], ["runtime"], evidence=False)
    b.case("record and archive agree on another project's repository for fzf", agreed_on("fzf", source="xclip", text=["COPYING"]), ["record"], ["fzf"], evidence=False)
    b.case("record and archive agree on another file of the program as its licence", agreed_on(record.PROGRAM, text=["himitsu-bako.cabal"]), ["record", "text"], [record.PROGRAM], evidence=False)
    b.case("record and archive agree on a module's text without one of its licence files", agreed_on("x/crypto", text=["LICENSE"]), ["record"], ["x/crypto"], evidence=False)
    b.case("record and archive agree on a file that is no licence file", agreed_on("nistec", text=["LICENSE", "README.md"]), ["record"], ["nistec"], evidence=False)
    b.case("record and archive agree that a module has no extract", agreed_on("nistec", extract=False), ["record"], ["nistec"], evidence=False)
    b.case("record and archive agree on another toolchain for a work in one", agreed_on("msun", source="toolchain-1_23_12"), ["record"], ["msun"], evidence=False)

    b.case("record and archive agree on no more than a notice for GMP", agreed_on("gmp", asks="source"), ["record"], ["gmp"], evidence=False)
    b.case("record and archive agree on a file of another module for a work in one", agreed_on("blowfish", **{"in": "x/sys", "text": ["LICENSE"]}), ["record"], ["blowfish"], evidence=False)

    b.case("record and archive agree that age-keygen lacks a work that it has", lambda a, r, e: only_in(a, r, "fiat-crypto", "age"), ["work"], ["fiat-crypto"], evidence=False)
    b.case("record and archive agree that age-keygen has a work that it lacks", lambda a, r, e: only_in(a, r, "ecgfp5", "age", "age-keygen"), ["work"], ["ecgfp5"], evidence=False)
    b.case("record and archive agree that a module of fzf is in age", lambda a, r, e: only_in(a, r, "rivo/uniseg", "age"), ["module", "source"], ["rivo/uniseg"], evidence=False)
    b.case("record and archive agree that age-keygen is not built from age", lambda a, r, e: only_in(a, r, "age", "age"), ["module"], ["age"], evidence=False)
    b.case("record and archive agree that age has a library that is linked into the program", lambda a, r, e: only_in(a, r, "bytestring", record.PROGRAM, "age"), ["record"], ["bytestring"], evidence=False)
    if b.linux:
        b.case("record and archive agree that wl-paste is not built from wl-clipboard", lambda a, r, e: only_in(a, r, "wl-clipboard", "wl-copy"), ["record"], ["wl-clipboard"], evidence=False)
    if b.a.platform == "linux_arm64":
        b.case("record and archive agree that wl-paste lacks a work that is linked into it", lambda a, r, e: only_in(a, r, "dlmalloc", "wl-copy"), ["linked"], ["dlmalloc"])

    def called(name, old, new):
        def plant(a, r, e):
            r.record[name]["what"] = r.record[name]["what"].replace(old, new)
            for n in [n for n in a.files if n in ("COMPONENTS.tsv", "NOTICE.md") or n.endswith("/" + P.EXTRACT)]:
                a.files[n] = a.files[n].replace(b.ref.record[name]["what"].encode(), r.record[name]["what"].encode())
        return plant
    of_ghc = {c["name"] for c in b.ref.entries if "ghc" in (c["source"], *(x.partition(":")[0] for x in c["text"]))}
    b.case("record and archive agree on another release in the name of GHC's source", called("ghc", "9.10.3", "9.8.4"), ["record"], list(of_ghc), evidence=False)
    b.case("record and archive agree on another executable in the name of a toolchain's source", called("toolchain-1_23_12", "of fzf", "of age"), ["record"],
           [c["name"] for c in b.ref.entries if "toolchain-1_23_12" in c["source"]], evidence=False)

    def not_alike(name, change):
        def plant(a, r, e):
            real = readers.record_of
            b.patch(readers, "record_of", lambda x: change(real(x)) if x == a.executables["age-keygen"] else real(x))
        return plant
    b.case("two executables that record another hash for one module", not_alike("x/crypto", lambda x: dict(x, modules=[(m[0], m[1], "h1:planted") if m[0].endswith("/crypto") else m for m in x["modules"]])), ["module"], ["x/crypto"], evidence=False)
    b.case("two executables that record another version for one module", not_alike("x/sys", lambda x: dict(x, modules=[(m[0], "v0.0.1", m[2]) if m[0].endswith("x/sys") else m for m in x["modules"]])), ["module"], ["x/sys"], evidence=False)
    b.case("two executables that were built from two commits", not_alike("age", lambda x: dict(x, settings=dict(x["settings"], **{"vcs.revision": "1" * 40}))), ["module"], ["age"], evidence=False)
    b.case("two executables that were made with two toolchains", not_alike("runtime", lambda x: dict(x, toolchain="1.25.4")), ["module", "record", "version", "source", "inside", "notice"], ["runtime", "unicode-character-database", *{c["name"] for c in b.ref.entries if "age-keygen" in c["inside"] or "toolchain-1_25_5" in c["source"]}], evidence=False)

    # ---------------------------------------------------------------- what is there without an entry, and entries without a trace
    def no_library(a, r, e):
        without(a, "deepseq", "haskell/deepseq-1.5.0.0")
        drop(r, "deepseq")
    b.case("a linked library that neither archive nor record names", no_library, ["linked", "plan"], ["deepseq", "libHSdeepseq"])

    def no_module(a, r, e):
        without(a, "hpke", "age/hpke-v0.4.0")
        drop(r, "hpke")
    b.case("a module that neither archive nor record names", no_module, ["module"], ["hpke"], evidence=False)

    def not_recorded(a, r, e):
        entry(r, "hpke")["inside"] = entry(r, "hpke")["inside"] + ["fzf"]
        a.files["OBSERVED.tsv"] += b"fzf\thpke\tv0.4.0\n"
    b.case("record and archive agree on a module that an executable does not record", not_recorded, ["module"], ["hpke"], evidence=False)
    for name, place in (("xxHash", "xxHash"), ("bech32", "bech32")):
        b.case("a work that a component took over is left out of the archive: " + name, lambda a, r, e: without(a, name, place), ["entry", "missing", "notice", "inside"], [name])

    def no_tables(a, r, e):
        for n, begins in (("COMPONENTS.tsv", "unicode-character-database\t15.1.0"), ("NOTICE.md", "| unicode-character-database | 15.1.0"), ("OBSERVED.tsv", "himitsu-bako\tunicode-character-database")):
            line(a, n, begins, lambda x: None)
        a.files.pop("unicode-character-database/LICENSE")
    b.case("a table made from another project's data is left out of the archive", no_tables, ["entry", "missing", "notice", "inside"], ["unicode-character-database"])

    def elsewhere(name, wrong):
        def plant(a, r, e):
            c = entry(r, name)
            c["shown_by"] = [wrong if x.startswith(("file:", "package:")) else x for x in c["shown_by"]]
        return plant
    b.case("a file that no upstream executable names", elsewhere("wuffs", "file:planted/none.go"), ["work"], ["wuffs"], evidence=False)

    def other_platforms(a, r, e):
        c = entry(r, "wuffs")
        c["platforms"] = [p for p in record.PLATFORMS if p != a.platform]
        without(a, "wuffs", "wuffs")
    b.case("a work that is inside on a platform that its entry does not name", other_platforms, ["work"], ["wuffs"], evidence=False)
    b.case("words that a source does not say", lambda a, r, e: entry(r, "wuffs")["said_by"].append(entry(r, "wuffs")["said_by"][0].partition("~")[0] + "~words that no file has"), ["said"], ["wuffs"], evidence=False)
    b.case("a file that a source does not have", lambda a, r, e: entry(r, "farsh").update(said_by=["ghc:rts/none.h"]), ["said"], ["farsh"], evidence=False)
    b.case("a text that its source does not have", lambda a, r, e: entry(r, "wuffs").update(text=["NONE"]), ["source"], ["wuffs"], evidence=False)
    searched(b)

    # ---------------------------------------------------------------- the notices of single files
    base = "haskell/base-4.20.2.0/NOTICES-IN-SOURCE.txt"
    assert b"Sven Panne" in b.archive.files[base]
    b.case("a holder's line taken out of an extract", lambda a, r, e: a.files.update({base: b"".join(x for x in a.files[base].splitlines(True) if b"Sven Panne" not in x)}), ["holder"], ["base"])
    b.case("a holder in an extract whom the cited file does not name", lambda a, r, e: a.files.update({base: a.files[base] + b"Copyright 2020 Planted Holder  [libraries/base/src/Data/Void.hs]\n"}), ["quote"], ["base"])
    b.case("an extract that is missing", lambda a, r, e: a.files.pop(base), ["extract"], ["base"])
    section = re.search(rb"(?m)^={20} (\S+)$", b.archive.files[base])[0]
    b.case("words behind the file that a notice in an extract is from", lambda a, r, e: a.files.update({base: a.files[base].replace(section, section + b" THIS LIBRARY IS IN THE PUBLIC DOMAIN.", 1)}), ["extract"], ["base"])
    b.case("a holder's line in capitals", lambda a, r, e: a.files.update({base: re.sub(rb"(?m)^(\S.*)(  \[\S+(?: and \d+ more)?\])$", lambda m: m[1].upper() + m[2], a.files[base], count=1)}), ["quote"], ["base"])
    b.case("a word of the terms in an extract changed", lambda a, r, e: a.files.update({base: re.sub(rb"(?m)^License +:", b"license :", a.files[base], count=1)}), ["quote"], ["base"])
    b.case("a line in an extract that names no file", lambda a, r, e: a.files.update({base: a.files[base].replace(section + b"\n\n", section + b"\n\nCopyright 2020 Planted Holder\n", 1)}), ["extract"], ["base"])
    b.case("a head of an extract that names another source", lambda a, r, e: a.files.update({base: a.files[base].replace(r.pins["GHC_SOURCE_SHA256"].encode(), b"0" * 64)}), ["extract"], ["base"])
    b.case("words between the head of an extract and its first notice", lambda a, r, e: a.files.update({base: a.files[base].replace(b"\n" + b"=" * 20, b"\nCopyright 2026 Planted Holder.\n" + b"=" * 20, 1)}), ["extract"], ["base"])

    # ---------------------------------------------------------------- sources and scripts that are carried
    b.case("a source that is owed is missing", lambda a, r, e: [a.files.pop(n) for n in list(a.files) if n.startswith("sources/gmp/")], ["material"], ["gmp"])

    def changed_source(a, r, e):
        n = next(n for n in sorted(a.files) if n.startswith("sources/gmp/gmp-") and ".tar." in n)
        a.files[n] = flip(a.files[n])
    b.case("a carried source with one bit changed", changed_source, ["material"], ["gmp"])
    own = next(n for n in b.archive.files if n.startswith("sources/himitsu-bako/"))
    b.case("a carried source that is not the program's at the commit named", lambda a, r, e: r.got.update(own=dict(r.files("own"), **{"src/HimitsuBako/App.hs": b"planted"})), ["material"], ["himitsu-bako"])
    b.case("the program's source is missing", lambda a, r, e: a.files.pop(own), ["material"], ["himitsu-bako"])
    b.case("the program's source under another name", lambda a, r, e: a.files.update({"sources/himitsu-bako/anything.bin": a.files.pop(own)}), ["material", "unknown"], ["himitsu-bako", "sources/himitsu-bako/anything.bin"])

    b.case("a carried source of the program with one file changed", lambda a, r, e: a.files.update({own: repacked(a.files[own], lambda n, x: x + b"planted" if n.endswith("/LICENSE") else x)}), ["material"], ["himitsu-bako"])
    b.case("a file beside the directory in a carried source", lambda a, r, e: a.files.update({own: repacked(a.files[own], lambda n, x: x, "PLANTED")}), ["material"], ["himitsu-bako"])
    b.case("the program's source is no archive", lambda a, r, e: a.files.update({own: b"nothing"}), ["material"], ["himitsu-bako"])
    b.case("a commit of the scripts that the repository does not have", lambda a, r, e: (r.got.pop("scripts", None), replace(a, "scripts: commit " + a.commits["packaging scripts"], "scripts: commit " + "2" * 40, ("BUILD-INFO.txt",))),
           ["unauthentic"], ["himitsu-bako"], evidence=False)
    b.case("a build script that is missing", lambda a, r, e: a.files.pop("sources/build-scripts/release/lib.sh"), ["script"], ["lib.sh"])
    b.case("a build script that was changed", lambda a, r, e: a.files.update({"sources/build-scripts/release/lib.sh": a.files["sources/build-scripts/release/lib.sh"] + b"#\n"}), ["script"], ["lib.sh"])

    # ---------------------------------------------------------------- whether a source is authentic: each way in which one is
    planted = b.planted

    def served(path, data):
        """The address of planted bytes, the last part of which is that of the real one."""
        full = os.path.join(planted, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "wb") as f:
            f.write(data)
        return "file://" + full

    def afresh(r, *names):
        r.shelf.cache = os.path.join(planted, "cache")
        for n in names:
            r.got.pop(n, None), r.shelf.got.pop(n, None)
    text = b.ref.files("wuffs")["LICENSE"]

    def other_pin(a, r, e):
        afresh(r, "wuffs")
        r.record["wuffs"].update(sha256="0" * 64, url=served("pin/LICENSE", text))
    b.case("a pin that is not the source's checksum", other_pin, ["unauthentic"], ["wuffs"], evidence=False)

    def tampered(a, r, e):
        afresh(r, "wuffs")
        r.record["wuffs"].update(url=served("file/LICENSE", flip(text)))
    b.case("a source file that was changed", tampered, ["unauthentic"], ["wuffs"], evidence=False)

    def tampered_after(a, r, e):
        afresh(r, "wuffs")
        served("cache/wuffs-LICENSE", flip(text))
        r.record["wuffs"].update(url=served("gone/LICENSE", flip(text)))
    b.case("a source file that was changed after it was fetched", tampered_after, ["unauthentic"], ["wuffs"], evidence=False)

    def tampered_module(a, r, e):
        afresh(r, "module:age:hpke")
        for k in [k for k in r.shelf.got if "hpke" in k]:
            del r.shelf.got[k]
        path, version, _ = next(m for m in a.upstream("age")["modules"] if readers.bare(m[0]) == "hpke")
        out = io.BytesIO()
        with zipfile.ZipFile(os.path.join(r.work, "modules/%s@%s.zip" % (path.replace("/", "_"), version))) as old, zipfile.ZipFile(out, "w") as new:
            for n in old.namelist():
                new.writestr(n, old.read(n) + (b"planted" if n.endswith("/LICENSE") else b""))
        served("%s/@v/%s.zip" % (path, version), out.getvalue())
        b.patch(sources, "MODULE_PROXY", "file://" + planted)
    b.case("a module's archive that is not the one that the executable records", tampered_module, ["unauthentic"], ["hpke"], evidence=False)

    def tampered_repository(a, r, e):
        afresh(r, "age")
        kept = "git/" + next(n for n in os.listdir(os.path.join(r.work, "git")) if n.startswith("https-github-com-FiloSottile-age-git-") and not n.endswith(".lock"))
        shutil.copytree(os.path.join(r.work, kept), os.path.join(planted, "cache", kept))
        repo = ["git", "-C", os.path.join(planted, "cache", kept)]
        run = lambda *x, **k: subprocess.run([*repo, *x], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True, **k).stdout  # noqa: E731
        # The object of the licence, by its own name and with another content, in the place where Git looks first.
        name = run("rev-parse", a.upstream("age")["settings"]["vcs.revision"] + ":LICENSE").decode().strip()
        data = flip(run("cat-file", "blob", name))
        for pack in [n for n in os.listdir(os.path.join(repo[2], "objects/pack")) if n.endswith(".pack")]:
            os.rename(os.path.join(repo[2], "objects/pack", pack), os.path.join(planted, pack))
            with open(os.path.join(planted, pack), "rb") as f:
                run("unpack-objects", "-q", stdin=f)
        for d, _, names in os.walk(os.path.join(repo[2], "objects/pack")):
            for n in names:
                os.chmod(os.path.join(d, n), 0o600), os.remove(os.path.join(d, n))
        loose = os.path.join(repo[2], "objects", name[:2], name[2:])
        os.makedirs(os.path.dirname(loose), exist_ok=True)
        os.path.exists(loose) and os.chmod(loose, 0o600)
        with open(loose, "wb") as f:
            f.write(zlib.compress(b"blob %d\0" % len(data) + data))
    b.case("a kept repository in which an object was changed", tampered_repository, ["unauthentic"], ["age", "age-bech32", "bech32"], evidence=False)
    b.case("a commit that the archive names and the repository does not have", lambda a, r, e: (r.got.pop("own"), replace(a, "source: commit " + a.commits["source"], "source: commit " + "1" * 40, ("BUILD-INFO.txt",))),
           ["unauthentic"], ["himitsu-bako", "age-bech32", "strconv-and-os"], evidence=False)

    def no_upstream(a, r, e):
        asset = "AGE_ASSET_" + a.platform
        with open(os.path.join(r.work, r.pins[asset]), "rb") as f:
            served("up/" + r.pins[asset], flip(f.read()))
        r.pins["AGE_SHA256_" + a.platform], r.pins["AGE_URL_BASE"] = "0" * 64, "file://" + os.path.join(planted, "up")
    b.case("an archive of upstream's executables that has another checksum", no_upstream, ["unauthentic"], ["age", "age-keygen"], evidence=False)

    def no_table(a, r, e):
        real = readers.record_of
        b.patch(readers, "record_of", lambda x: real(x) if x != a.executables["age-keygen"] else (_ for _ in ()).throw(ValueError("no record in it")))
    b.case("an upstream executable without a record of its modules", no_table, ["source"], ["age-keygen", *{c["name"] for c in b.ref.entries if "age-keygen" in c["inside"]}], evidence=False)

    def no_functions(a, r, e):
        real = readers.function_table
        r.memo = {k: v for k, v in r.memo.items() if k[0] != "table"}
        b.patch(readers, "function_table", lambda x: real(x) if x != a.executables["age-keygen"] else (_ for _ in ()).throw(ValueError("no table in it")))
    b.case("an upstream executable without a table of its functions", no_functions, ["source", "work"], ["age-keygen", *{c["name"] for c in b.ref.entries if "age-keygen" in c["inside"]}], evidence=False)

    def no_uniseg(a, r, e):
        real = readers.record_of
        b.patch(readers, "record_of", lambda x: dict(real(x), modules=[m for m in real(x)["modules"] if not m[0].endswith("/uniseg")]))
    b.case("a reader that misses a module of fzf", no_uniseg, ["reader", "module", "source"], ["the record of fzf", "rivo/uniseg", "unicode-character-database"], evidence=False)
    other = next(x for x in record.PLATFORMS if x != b.a.platform)
    served("up/" + b.ref.pins["FZF_ASSET_" + other], b"planted")
    b.case("a source of the search that has another checksum", lambda a, r, e: r.pins.update({"FZF_SHA256_" + other: "0" * 64, "FZF_URL_BASE": "file://" + os.path.join(planted, "up")}),
           ["unauthentic"], ["the search"], evidence=False, searching=True)
    b.case("a work that the search does not find, and the record does not say so", lambda a, r, e: a.rests_on_reading.remove("ryu"), ["search"], ["ryu"], evidence=False, searching=True)
    b.case("a work that the search finds, and the record says that it does not", lambda a, r, e: a.rests_on_reading.append("wuffs"), ["search"], ["wuffs"], evidence=False, searching=True)
    b.case("another source than the one that was read", lambda a, r, e: a.reviewed.update(XCLIP_COMMIT="0" * 40), ["reviewed"], ["XCLIP_COMMIT"])
    b.case("an executable that is not upstream's", lambda a, r, e: a.executables.update(fzf=a.executables["fzf"] + b"\0"), ["executable"], ["fzf"])

    def less(name, change):
        real = getattr(readers, name)
        return lambda a, r, e: (r.__setattr__("memo", {}), b.patch(readers, name, lambda *x, **k: change(real(*x, **k))))
    b.case("a reader that sees no file of the table of functions", less("function_table", lambda t: (t[0], set())), ["reader", "work"], ["the table of functions of age", *{c["name"] for c in b.ref.entries}], evidence=False)

    # ---------------------------------------------------------------- the evidence of the build
    away = "bsd-execvp" if b.linux else "llvm-elf-relocations"

    def everywhere(a, r, e):
        entry(r, away).pop("elsewhere", None)
        entry(r, away)["shown_by"] = ["object:libHSunix:execvpe"]
    b.case("an object that is linked on a platform that its entry does not name", everywhere, ["linked"], [away])

    def too_wide(a, r, e):
        entry(r, "fiat-crypto")["shown_by"].append("file:crypto/internal/fips140/nistec/fiat/p256_fiat64.go")
    b.case("evidence in the record that holds in no upstream executable", too_wide, ["dead"], ["fiat-crypto"], evidence=False, searching=True)
    b.case("evidence in the record that the linker's map does not have", lambda a, r, e: entry(r, "xxHash")["shown_by"].append("object:libHSrts:none"), ["dead"], ["xxHash"])
    b.case("an entry that no linker's map shows", lambda a, r, e: entry(r, "xxHash").update(shown_by=["object:libHSrts:none"]), ["dead", "linked"], ["xxHash"])
    b.case("the evidence of another archive", lambda a, r, e: e.update({"archive.sha256": b"%s  other.tar.gz\n" % (b"0" * 64)}), ["evidence"], ["the build"])
    b.case("the evidence of another program", lambda a, r, e: e.update({"program.sha256": b"0" * 64}), ["evidence"], ["the build"])
    b.case("another commit of the scripts than the job was given", lambda a, r, e: e.update({"given.txt": re.sub(rb"(?m)^scripts .*", b"scripts " + b"1" * 40, e["given.txt"])}), ["given"], ["the build"])
    b.case("another commit of the program than the job was given", lambda a, r, e: e.update({"given.txt": re.sub(rb"(?m)^source .*", b"source " + b"1" * 40, e["given.txt"])}), ["given"], ["the build"])
    b.case("a candidate that is called a tag, or a tag that is called a candidate", lambda a, r, e: a.files.update({"BUILD-INFO.txt": swapped(a.files["BUILD-INFO.txt"], a)}), ["given"], ["the build"])
    b.case("a library of another version in the build plan", lambda a, r, e: e.update({"plan.json": re.sub(rb'("pkg-name":"deepseq","pkg-version":")[^"]*', rb"\g<1>1.4.0.0", e["plan.json"])}), ["plan"], ["deepseq"])
    b.case("evidence that is not there", lambda a, r, e: e.pop("himitsu-bako.map"), ["evidence"], ["the build"])
    b.case("a map that no linker wrote", lambda a, r, e: e.update({"himitsu-bako.map": b"nothing\n"}), ["evidence", "reader", "dead"], ["himitsu-bako", "the linker's map of the program", *{c["name"] for c in b.ref.entries}])

    def no_hash(a, r, e):
        real = readers.linked_members
        b.patch(readers, "linked_members", lambda *x, **k: {m for m in real(*x, **k) if "Hash" not in m[1]})
    b.case("a reader that misses an object of the linker's map", no_hash, ["reader", "linked", "dead"], ["the linker's map of the program", *{c["name"] for c in b.ref.entries if any(x.endswith(":Hash") for x in c["shown_by"])}])
    b.case("a compiler that was built from another source", lambda a, r, e: e.update({"ghc-info.txt": e["ghc-info.txt"].replace(b'commit id","3', b'commit id","4')}), ["compiler"], ["GHC"])
    b.case("a linked file that nothing owns", lambda a, r, e: e.update({"himitsu-bako.map": e["himitsu-bako.map"].replace(b"/libHSdeepseq-1.5.0.0", b"/libplanted-1.0")}), ["unowned", "linked", "dead"], ["himitsu-bako", "deepseq"])
    b.case("a library in the build plan that nothing names", lambda a, r, e: e.update({"plan.json": e["plan.json"].replace(b'"pkg-name":"deepseq"', b'"pkg-name":"planted"')}), ["plan"], ["deepseq", "planted"])

    # ---------------------------------------------------------------- the tree and the archive that a receipt names
    held = P.packed(b.a.archive)
    b.judge("a tree of which one file is not the archive's", P.against(dict(b.archive.whole, **{"licenses/NOTICE.md": b"planted"}), held, "it"), ["archive"], ["licenses/NOTICE.md"], "archive only")
    b.judge("a tree with a file that the archive does not have", P.against(dict(b.archive.whole, planted=b""), held, "it"), ["archive"], ["planted"], "archive only")
    b.judge("a tree that lacks a file of the archive", P.against({n: x for n, x in b.archive.whole.items() if n != "bin/himitsu-bako"}, held, "it"), ["archive"], ["bin/himitsu-bako"], "archive only")
    twice = os.path.join(planted, "twice.tar.gz")
    with open(b.a.archive, "rb") as f, open(twice, "wb") as g:
        g.write(repacked(f.read(), lambda n, x: x, "./licenses/NOTICE.md"))
    b.judge("a packed archive that has a file twice", P.against(b.archive.whole, P.packed(twice), "it"), ["archive"], ["licenses/NOTICE.md"], "archive only")
    commands(b)
    if not b.linux:
        b.case("a list of a container's packages in an archive that no container built", lambda a, r, e: a.files.update({P.PACKAGES: b"zlib-1.3.1-r2\n"}), ["unknown"], [P.PACKAGES])
        return

    # ---------------------------------------------------------------- Alpine
    def alpine_licence(a, r, e):
        entry(r, "libx11")["licence"] = "MIT"
        both(a, row_of(a, "libx11"), lambda f: f[:2] + ["MIT"] + f[3:])
    b.case("record and archive agree on another licence name than Alpine's recipe", alpine_licence, ["licence", "notice"], ["libx11"])
    musl = b.ref.package("musl")[0]
    b.case("another version of an Alpine package in every place of the archive", lambda a, r, e: replace(a, musl, "1.2.4-r9"), ["version", "origin", "notice", "inside"], ["musl"], evidence=False)
    b.case("an origin that names another version of an Alpine package", lambda a, r, e: replace(a, "Alpine musl " + musl, "Alpine musl 1.2.4-r9"), ["origin", "notice"], ["musl"], evidence=False)
    gcc = row_of(b.archive, "libgcc")[1]
    b.case("another version of gcc than the pinned texts are of, in every place", lambda a, r, e: replace(a, gcc, "14.2.0-r6"), ["version", "origin", "notice", "inside"], ["libgcc"], evidence=False)
    for name, keep in (("dlmalloc", lambda n: n == 1), ("des-eay", lambda n: n != 12)):
        if entry(b.ref, name) in [c for c in b.ref.entries if b.a.platform in record.platforms(c)]:
            b.case("a statement cut out of a comment with lines left out: " + name, shorter(name, keep), ["statement"], [name], evidence=False)

    vdso = "src/runtime/vdso_linux.go"

    def other_words(a, r, e):
        files = r.files("toolchain-1_23_12")
        r.got["toolchain-1_23_12"] = dict(files, **{vdso: b"\n".join(x + b" planted" if n in (12, 13) else x for n, x in enumerate(files[vdso].split(b"\n")))})
    b.case("a work in two releases of a toolchain that says something else in one of them", other_words, ["source"], ["linux-vdso-parser"], evidence=False)

    def tampered_carried(a, r, e):
        r.got.pop("alpine:libsm", None), r.got.pop("recipe:libsm", None)
        for n in [n for n in a.files if n.startswith("sources/libsm/") and ".tar." in n]:
            a.files[n] = repacked(a.files[n], lambda name, x: x + b"planted" if name.endswith("/COPYING") else x)
    b.case("a carried source that Alpine's recipe does not authenticate", tampered_carried, ["unauthentic"], ["libsm"], evidence=False)
    b.case("a patch of Alpine's that is missing", lambda a, r, e: a.files.pop(next(n for n in sorted(a.files) if n.startswith("sources/musl/aports/") and n.endswith(".patch"))), ["material"], ["musl"], evidence=False)
    commit = b.ref.package("musl")[1].encode()
    b.case("another commit of a package in Alpine's database", lambda a, r, e: e.update({"apk-installed.txt": e["apk-installed.txt"].replace(b"c:" + commit, b"c:" + b"0" * 40)}), ["installed"], ["musl"])
    b.case("another version of gcc in Alpine's database", lambda a, r, e: e.update({"apk-installed.txt": re.sub(rb"(?m)^(P:(?:libgcc|gcc|libstdc\+\+[\w-]*|libgomp|libatomic|libquadmath|g\+\+)\nV:)[^\n]*", rb"\g<1>1-r0", e["apk-installed.txt"])}), ["installed", "container"], ["libgcc", P.PACKAGES])
    b.case("a list of the container's packages that is missing", lambda a, r, e: a.files.pop(P.PACKAGES), ["container"], [P.PACKAGES], evidence=False)
    b.case("record and archive agree on a tool's library without its source", lambda a, r, e: (agree(a, r, "libsm", asks="notice"), [a.files.pop(n) for n in list(a.files) if n.startswith("sources/libsm/")]), ["record"], ["libsm"], evidence=False)
    b.case("record and archive agree on another package's text for one of Alpine's", agreed_on("libsm", source="libXt"), ["record", "unauthentic"], ["libsm"], evidence=False)
    b.case("record and archive agree on one half of the terms of gcc's library", agreed_on("libgcc", text=["COPYING.RUNTIME"]), ["record"], ["libgcc"], evidence=False)
    b.case("record and archive agree on another project's repository for xclip", agreed_on("xclip", source="wl-clipboard"), ["record", "material"], ["xclip"], evidence=False)
    b.case("another list of the container's packages", lambda a, r, e: a.files.update({P.PACKAGES: a.files[P.PACKAGES] + b"zlib-planted-1\n"}), ["container"], [P.PACKAGES])

    def no_library_of_a_tool(a, r, e):
        without(a, "libsm", "libsm")
        drop(r, "libsm")
    b.case("a library inside a tool that neither archive nor record names", no_library_of_a_tool, ["linked"], ["libsm"])

    xclip = "sources/xclip/xclip-%s.tar.gz" % row_of(b.archive, "xclip")[1]
    b.case("another repository in the place of a carried source", lambda a, r, e: a.files.update({xclip: a.files["sources/wl-clipboard/wl-clipboard-%s.tar.gz" % row_of(a, "wl-clipboard")[1]]}), ["material"], ["xclip"], evidence=False)
    b.case("a work whose source lies in that of another one, which is not asked for", lambda a, r, e: entry(r, "wl-clipboard").update(asks="notice"), ["record", "material", "unknown", "origin", "notice", "extract"],
           ["wl-clipboard", "gtk-shell", "gtk-primary-selection", "wlr-data-control", "sources/wl-clipboard/"], evidence=False)

    def no_description(a, r, e):
        without(a, "gtk-shell", "gtk-shell")
        drop(r, "gtk-shell")
    b.case("a description that code was generated from, and neither archive nor record names it", no_description, ["linked"], ["gtk-shell.xml"])
    b.case("a generator's log that does not say what code was made from", lambda a, r, e: e.update({"wl-clipboard-compile.log": b"nothing\n"}), ["generated", "linked", "dead"], ["wl-copy", "wl-paste", *{c["name"] for c in b.ref.entries}])


def commands(b):
    """The command itself, with its exit status and its receipt, on the archive as it is and on faulty ones: at the same time, each on a
    tree of its own."""
    top, real = os.path.join(b.planted, "command"), b.a.archive
    names = {"": None, "notice": "licenses/haskell/bytestring-0.12.2.0/LICENSE", "launcher": "bin/himitsu-bako"}
    for name, changed in names.items():
        if changed:
            shutil.copytree(b.a.root, os.path.join(top, name), symlinks=True)
            with open(os.path.join(top, name, changed), "ab") as f:
                f.write(b"planted\n")
    shutil.copytree(b.a.evidence, os.path.join(top, "evidence"))
    with open(os.path.join(top, "evidence", "program.sha256"), "w") as f:
        f.write("0" * 64)
    given, other = ["--archive", real, "--evidence", b.a.evidence], ["--archive", real, "--evidence", os.path.join(top, "evidence")]
    cases = (("the command on the archive as it is, with the evidence", b.a.root, given, 0, "with build evidence", []),
             ("the command on the archive as it is, without the evidence", b.a.root, given[:2], 0, "archive only", []),
             ("the command on a tree with a changed notice", os.path.join(top, "notice"), [], 1, "archive only", ["text"]),
             ("the command on a tree that is not the archive's", os.path.join(top, "launcher"), given[:2], 1, "archive only", ["archive"]),
             ("the command with the evidence of another program", b.a.root, other, 1, "with build evidence", ["evidence"]),
             ("the command on a tree that is not there", os.path.join(top, "none"), given[:2], 1, None, None))
    started = []
    for n, (name, root, more, *_) in enumerate(cases):
        receipt = os.path.join(top, "receipt-%d" % n)
        with open(receipt + ".json", "w") as f:
            f.write('{"level": "an older one", "faults": []}')
        started.append((receipt, subprocess.Popen([sys.executable, "-B", os.path.join(os.path.dirname(os.path.abspath(P.__file__)), "provenance.py"), "--root", root, "--platform", b.a.platform, "--work", b.a.work,
                                                   "--program", b.a.program, "--receipt", receipt, *more], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)))
    with open(real, "rb") as f:
        digest = sources.digest(f.read())
    for (name, _, more, status, level, kinds), (receipt, process) in zip(cases, started):
        said = process.communicate()[0].strip().splitlines()
        got = None
        if os.path.exists(receipt + ".json"):
            with open(receipt + ".json", encoding="utf-8") as f:
                got = json.load(f)
        wanted = None if level is None else (level, os.path.basename(real) if more else None, digest if more else None, kinds)
        have = None if got is None else (got["level"], got.get("archive"), got.get("sha256"), sorted({x["kind"] for x in got["faults"]}))
        b.note(name, process.returncode == status and have == wanted, "exit status %d, receipt %s; %s" % (process.returncode, "none" if have is None else "%s, %s" % (have[0], ", ".join(have[3]) or "no fault"), said[-1][:150] if said else "nothing said"),
               level or "archive only")


def searched(b):
    """The search for marks: every work's entry taken out in turn, and a made-up library."""
    def run(change):
        ref = P.Reference(b.ref.work, copy.copy(b.archive), b.ref.program)
        ref.got, ref.shelf.got, ref.shelf.identity = dict(b.ref.got), dict(b.ref.shelf.got), dict(b.ref.shelf.identity)
        ref.entries, ref.memo = copy.deepcopy(b.archive.record[1]), b.ref.memo
        change(ref)
        found = []
        P.check_marks(ref, lambda *f: found.append(P.Finding(*f)))
        return [f for f in found if f.kind != "dead"]
    works = sorted({(c["name"], c["version"]) for c in b.archive.record[1] if c.get("said_by")})
    files = {(c["name"], c["version"]): {tuple(s.partition("~")[0].partition(":")[::2]) for s in c["said_by"]} for c in b.archive.record[1] if c.get("said_by")}
    again, silent, wrong = [], [], []
    for work in works:
        found = run(lambda ref: ref.entries.__setitem__(slice(None), [c for c in ref.entries if (c["name"], c["version"]) != work]))
        marks = [f for f in found if f.kind == "mark"]
        if any(not any(k == f.who.partition(":")[0] and (p == f.who.partition(":")[2] or p.endswith("/") and f.who.partition(":")[2].startswith(p)) for k, p in files[work]) for f in marks) or len(marks) != len(found):
            wrong.append(work[0])
        (again if marks else silent).append(work[0])
    b.note("each work inside a component, its entry taken out of the record: the search finds it again", not wrong and sorted(set(silent)) == sorted(b.archive.rests_on_reading) == b.search["resting on reading"],
           "found again %d of %d: %s. Not found, resting on reading and the pins alone: %s" % (len(again), len(works), ", ".join(again), ", ".join(silent) or "none"), "archive only")
    made_up = {"name": "synthetic", "version": "1", "inside": ["himitsu-bako"], "platforms": "all", "shown_by": ["library:libHSsynthetic"], "source": "ghc", "in": "libraries/synthetic",
               "text": ["cabal"], "licence": "BSD-3-Clause", "place": "haskell/synthetic-1", "asks": "notice"}
    base = {"libraries/synthetic/synthetic.cabal": b"name: synthetic\n", "libraries/synthetic/LICENSE": b"text", "libraries/synthetic/Synthetic.hs": b"-- | A list.\nx = 1\n"}
    for name, extra, words in (
            ("a made-up library with nothing of others in it", {}, None),
            ("a made-up library with a vendored work that has a licence file of its own", {"libraries/synthetic/cbits/thing/LICENSE": b"Do as you like."}, ", files: "),
            ("a made-up library with code made from another project's data", {"libraries/synthetic/Table.hs": b"-- This file is generated by a tool,\n-- with data from: https://example.org/Data.txt\nt = 1\n"}, ", data: ")):
        def plant(ref):
            ref.entries.append(made_up)
            ref.shelf.got["ghc"] = dict(ref.files("ghc"), **base, **extra)
            ref.got["ghc"] = ref.shelf.got["ghc"]
        found = run(plant)
        holds = not found if words is None else len(found) == 1 and found[0].kind == "mark" and words in found[0].what and "synthetic" in found[0].who
        b.note(name, holds, "; ".join("%s: %s: %s" % f for f in found) or "nothing was reported", "archive only")
    dead = dict(b.archive.dismissed[0], words="words that no comment has")
    kept, b.archive.dismissed = b.archive.dismissed, b.archive.dismissed + [dead]
    found = run(lambda ref: None)
    b.archive.dismissed = kept
    b.note("a dismissal that fits nothing", [f.kind for f in found] == ["dismissal"], "; ".join("%s: %s: %s" % f for f in found), "archive only")


def main():
    ap = argparse.ArgumentParser()
    for name in ("--root", "--work", "--evidence", "--archive"):
        ap.add_argument(name, required=True)
    ap.add_argument("--platform", required=True, choices=record.PLATFORMS)
    ap.add_argument("--program", default=P.REPOSITORY)
    ap.add_argument("--receipt", help="writes RECEIPT.json and RECEIPT.txt")
    a = ap.parse_args()
    for kept in [a.receipt + x for x in (".json", ".txt") if a.receipt]:
        if os.path.exists(kept):
            os.remove(kept)  # an older receipt says nothing about this run
    b = Bench(a)
    differs = P.against(b.archive.whole, P.packed(a.archive), os.path.basename(a.archive))
    b.note("the tree is what the archive holds", not differs, "; ".join("%s: %s: %s" % f for f in differs[:5]) or "%d files" % len(b.archive.whole), "archive only")
    if differs:
        print("the controls need the tree of the archive that they name", file=sys.stderr)
        return 1
    for evidence, level in ((None, "archive only"), (b.evidence, "with build evidence")):
        found, receipt, b.search = P.check(b.archive, b.ref, evidence)
        b.note("the archive as it is, " + level, not found, "; ".join("%s: %s: %s" % f for f in found[:5]) or "%d components, 0 faults" % len(receipt), level)
        if found:
            print("the controls need an archive that passes", file=sys.stderr)
            return 1
    controls(b)
    shutil.rmtree(b.planted, ignore_errors=True)
    bad = [r for r in b.results if not r["holds"]]
    print("provenance controls: %s: %d controls, %d do not hold" % (a.platform, len(b.results), len(bad)))
    if a.receipt:
        with open(a.receipt + ".json", "w", encoding="utf-8") as f:
            with open(os.path.join(os.path.dirname(os.path.abspath(P.__file__)), "components.toml"), "rb") as g:
                by = P.judged_by(b.archive.files, g.read())
            json.dump({"platform": a.platform, "archive": b.evidence["archive"][0], "sha256": b.evidence["archive"][1], "program read from": a.program, "record": by, "controls": b.results}, f, indent=1, ensure_ascii=False)
        with open(a.receipt + ".txt", "w", encoding="utf-8") as f:
            f.write("Controls of the check of the notices, on %s, sha256 %s\n\n" % b.evidence["archive"] + "".join("%-5s%s  [%s]\n       %s\n" % ("ok" if r["holds"] else "FAIL", r["control"], r["level"], r["reported"]) for r in b.results))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
