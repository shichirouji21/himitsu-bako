"""Shows on a platform's real archive that provenance.py rejects each kind of fault, for the property that is broken.

  python3 provenance_controls.py --root UNPACKED_ARCHIVE --platform PLATFORM --work DIR --evidence DIR --archive FILE
                                 [--program REPOSITORY] [--receipt FILE]

First the archive as it is must pass, with the build's evidence and without. Then each control plants one fault in a copy that
is held in memory, or in the record, and holds when the check reports the wanted property and nothing about anything
else than what was planted. --work is the directory of the check itself, whose sources are used again."""

import argparse
import copy
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import provenance as P  # noqa: E402
import record  # noqa: E402


class Bench:
    def __init__(self, a):
        self.a, self.results = a, []
        self.archive = P.load(a.root, a.platform)
        self.evidence = P.read_evidence(a.evidence, a.archive)
        self.ref = P.Reference(os.path.abspath(a.work), self.archive, a.program)
        self.linux = a.platform.startswith("linux")

    def case(self, name, plant, wanted, about, evidence=True, searching=False, level="with build evidence"):
        """plant(archive, ref, evidence) changes copies. wanted: the kinds of fault that must be reported; about: words, one of which
        every reported fault must have."""
        archive = copy.copy(self.archive)
        archive.files, archive.executables = dict(self.archive.files), dict(self.archive.executables)
        archive._upstream = {}
        archive.record = copy.deepcopy(self.archive.record)
        archive.dismissed, archive.reviewed = copy.deepcopy(self.archive.dismissed), dict(self.archive.reviewed)
        ref = P.Reference(self.ref.work, archive, self.ref.program)
        ref.got, ref.told, ref.pins = dict(self.ref.got), dict(self.ref.told), dict(self.ref.pins)
        ref.shelf.got, ref.shelf.identity, ref.shelf.pins = dict(self.ref.shelf.got), dict(self.ref.shelf.identity), ref.pins
        ref.memo = self.ref.memo
        built = dict(self.evidence)
        plant(archive, ref, built)
        archive.read_tables()
        found, _, _ = P.check(archive, ref, built if evidence else None, searching=searching)
        kinds = {f.kind for f in found}
        stray = [f for f in found if not any(w in f.who or w in f.what for w in about)]
        holds = set(wanted) <= kinds and not stray
        shown = next((f for f in found if f.kind == wanted[0]), None)
        self.note(name, holds, "%s: %s: %s" % shown if shown else "; ".join("%s: %s: %s" % f for f in (stray or found)[:3]) or "nothing was reported", evidence and level or "archive only")

    def note(self, name, holds, detail, level):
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


def flip(data):
    return data[:len(data) // 2] + bytes([data[len(data) // 2] ^ 1]) + data[len(data) // 2 + 1:]


def controls(b):
    ghc = b.ref.files("ghc")
    byte = "haskell/bytestring-0.12.2.0"

    def compiler_licence(a, r, e):
        a.files[byte + "/LICENSE"] = ghc["LICENSE"]
    b.case("the compiler's licence in the place of a library's own", compiler_licence, ["text"], ["bytestring"])

    def other_file(a, r, e):
        entry(r, "process")["text"] = ["test/LICENSE"]
        a.files["haskell/process-1.6.26.1/LICENSE"] = ghc["libraries/process/test/LICENSE"]
    b.case("record and archive agree on another licence file in the library's source", other_file, ["record", "text"], ["process"])

    def other_name(a, r, e):
        entry(r, "time")["licence"] = "BSD-3-Clause"
        replace(a, "time\t1.12.2\tBSD-2-Clause", "time\t1.12.2\tBSD-3-Clause")
        replace(a, "| time | 1.12.2 | BSD-2-Clause", "| time | 1.12.2 | BSD-3-Clause")
    b.case("record and archive agree on another licence name than the library's Cabal file", other_name, ["licence"], ["time"])

    def other_version(a, r, e):
        replace(a, "bytestring\t0.12.2.0", "bytestring\t0.12.1.0")
        replace(a, "| bytestring | 0.12.2.0", "| bytestring | 0.12.1.0")
        replace(a, byte, "haskell/bytestring-0.12.1.0")
        rename(a, byte, "haskell/bytestring-0.12.1.0")
    b.case("another version of a library in every place of the archive", other_version, ["version"], ["bytestring"])

    def other_origin(change):
        def plant(a, r, e):
            row = next(x for x in a.rows if x[0] == "bytestring")
            for n in ("COMPONENTS.tsv", "NOTICE.md"):
                a.files[n] = b"\n".join(line.replace(row[3].encode(), change(row[3]).encode()) if line.startswith((b"bytestring\t", b"| bytestring |")) else line for line in a.files[n].split(b"\n"))
        return plant
    b.case("a text that is said to come from the installed compiler", other_origin(lambda o: "the documentation of the installed compiler"), ["origin"], ["bytestring"])
    b.case("a source that is named with another checksum", other_origin(lambda o: o.replace(b.ref.pins["GHC_SOURCE_SHA256"], "0" * 64)), ["origin"], ["bytestring"])

    def other_module(a, r, e):
        for sep in ("\t", " | "):
            replace(a, "hpke%sv0.4.0" % sep, "hpke%sv0.3.0" % sep)
        replace(a, "age/hpke-v0.4.0", "age/hpke-v0.3.0")
        rename(a, "age/hpke-v0.4.0", "age/hpke-v0.3.0")
    b.case("another version of a module in every place of the archive", other_module, ["module"], ["hpke"], evidence=False)
    b.case("a notice that is missing", lambda a, r, e: a.files.pop("haskell/deepseq-1.5.0.0/LICENSE"), ["missing"], ["deepseq"])

    def no_library(a, r, e):
        without(a, "deepseq", "haskell/deepseq-1.5.0.0")
        drop(r, "deepseq")
    b.case("a linked library that neither archive nor record names", no_library, ["linked", "plan"], ["deepseq"])

    def no_module(a, r, e):
        without(a, "hpke", "age/hpke-v0.4.0")
        drop(r, "hpke")
    b.case("a module that neither archive nor record names", no_module, ["module"], ["hpke"], evidence=False)

    for name, place in (("xxHash", "xxHash"), ("bech32", "bech32")):
        b.case("a work that a component took over is left out of the archive: " + name, lambda a, r, e: without(a, name, place), ["entry", "missing"], [name])

    def no_tables(a, r, e):
        for n, mark in (("COMPONENTS.tsv", b"unicode-character-database\t15.1.0"), ("NOTICE.md", b"| unicode-character-database | 15.1.0"), ("OBSERVED.tsv", b"himitsu-bako\tunicode-character-database")):
            a.files[n] = b"".join(x for x in a.files[n].splitlines(True) if not x.startswith(mark))
        a.files.pop("unicode-character-database/LICENSE")
    b.case("a table made from another project's data is left out of the archive", no_tables, ["entry", "missing"], ["unicode-character-database"])
    searched(b)

    b.case("a source that is owed is missing", lambda a, r, e: [a.files.pop(n) for n in list(a.files) if n.startswith("sources/gmp/")], ["material"], ["gmp"])

    def changed_source(a, r, e):
        n = next(n for n in sorted(a.files) if n.startswith("sources/gmp/gmp-"))
        a.files[n] = flip(a.files[n])
    b.case("a carried source with one bit changed", changed_source, ["material"], ["gmp"])

    def no_holder(a, r, e):
        n = "haskell/base-4.20.2.0/NOTICES-IN-SOURCE.txt"
        lines = a.files[n].splitlines(True)
        a.files[n] = b"".join(x for x in lines if b"Sven Panne" not in x)
        assert len(a.files[n]) < sum(map(len, lines))
    b.case("a holder's line taken out of an extract", no_holder, ["holder"], ["base"])

    def invented(a, r, e):
        n = "haskell/base-4.20.2.0/NOTICES-IN-SOURCE.txt"
        a.files[n] = a.files[n].replace(b"Sven Panne", b"Planted Holder")
    b.case("a holder in an extract whom the cited file does not name", invented, ["quote", "holder"], ["base"])
    b.case("what the licence asks to be said about relinking is taken out", lambda a, r, e: replace(a, "relinked with a modified", "built with a", ("NOTICE.md",)), ["relink"], ["gmp"])
    b.case("a shipped notice with one bit changed", lambda a, r, e: a.files.update({"wuffs/LICENSE": flip(a.files["wuffs/LICENSE"])}), ["text"], ["wuffs"])
    b.case("a statement cut from a file with one bit changed", lambda a, r, e: a.files.update({"xxHash/LICENSE": flip(a.files["xxHash/LICENSE"])}), ["statement"], ["xxHash"])

    def other_pin(a, r, e):
        r.record["wuffs"]["sha256"] = "0" * 64
        r.got.pop("wuffs", None), r.shelf.got.pop("wuffs", None)
        r.record["wuffs"]["url"] = "file://" + os.path.join(r.work, "wuffs-LICENSE")
    b.case("a pin that is not the source's checksum", other_pin, ["source"], ["wuffs"])

    def tampered(a, r, e):
        path = os.path.join(r.work, "planted-wuffs")
        with open(path, "wb") as f:
            f.write(flip(r.files("wuffs")["LICENSE"]))
        r.record["wuffs"]["url"] = "file://" + path
        r.shelf.cache = os.path.join(r.work, "planted")
        r.got.pop("wuffs", None), r.shelf.got.pop("wuffs", None)
    b.case("a source file that was changed", tampered, ["source"], ["wuffs"])
    b.case("another source than the one that was read", lambda a, r, e: a.reviewed.update(XCLIP_COMMIT="0" * 40), ["reviewed"], ["XCLIP_COMMIT"])
    b.case("an executable that is not upstream's", lambda a, r, e: a.executables.update(fzf=a.executables["fzf"] + b"\0"), ["executable"], ["fzf"])
    b.case("a file that nothing accounts for", lambda a, r, e: a.files.update({"zlib/LICENSE": b"planted"}), ["unknown"], ["zlib"])
    b.case("a line of the table that NOTICE.md lacks", lambda a, r, e: replace(a, "| farsh | ", "| fash | ", ("NOTICE.md",)), ["notice"], ["farsh"])

    def everywhere(a, r, e):
        entry(r, "bsd-execvp" if b.linux else "llvm-elf-relocations").pop("elsewhere", None)
        entry(r, "bsd-execvp" if b.linux else "llvm-elf-relocations")["shown_by"] = ["object:libHSunix:execvpe"]
    b.case("an object that is linked on a platform that its entry does not name", everywhere, ["linked"], ["bsd-execvp", "llvm-elf-relocations"])

    def too_wide(a, r, e):
        entry(r, "fiat-crypto")["shown_by"].append("file:crypto/internal/fips140/nistec/fiat/p256_fiat64.go")
    b.case("evidence in the record that holds nowhere", too_wide, ["dead"], ["fiat-crypto"], searching=True)
    b.case("the evidence of another archive", lambda a, r, e: e.update({"archive.sha256": b"%s  other.tar.gz\n" % (b"0" * 64)}), ["evidence"], ["the build"])
    b.case("the evidence of another program", lambda a, r, e: e.update({"program.sha256": b"0" * 64}), ["evidence"], ["the build"])
    b.case("evidence that is not there", lambda a, r, e: e.pop("himitsu-bako.map"), ["evidence"], ["the build"])
    b.case("a compiler that was built from another source", lambda a, r, e: e.update({"ghc-info.txt": e["ghc-info.txt"].replace(b'commit id","3', b'commit id","4')}), ["compiler"], ["GHC"])

    def stranger(a, r, e):
        e["himitsu-bako.map"] = e["himitsu-bako.map"].replace(b"/libHSdeepseq-1.5.0.0", b"/libplanted-1.0")
    b.case("a linked file that nothing owns", stranger, ["linked"], ["planted", "deepseq"])
    b.case("a build script that is missing", lambda a, r, e: a.files.pop("sources/build-scripts/release/lib.sh"), ["script"], ["lib.sh"])
    b.case("a build script that was changed", lambda a, r, e: a.files.update({"sources/build-scripts/release/lib.sh": a.files["sources/build-scripts/release/lib.sh"] + b"#\n"}), ["script"], ["lib.sh"])

    def other_program(a, r, e):
        r.got["own"] = dict(r.files("own"), **{"src/HimitsuBako/App.hs": b"planted"})
    b.case("a carried source that is not the program's at the commit named", other_program, ["material"], ["himitsu-bako"])
    b.case("the program's source is missing", lambda a, r, e: [a.files.pop(n) for n in list(a.files) if n.startswith("sources/himitsu-bako/")], ["material"], ["himitsu-bako"])
    b.case("the pinned compiler is not named for linking again", lambda a, r, e: replace(a, r.pins["GHC_SHA256_" + a.platform], "", ("NOTICE.md",)), ["relink"], ["gmp"])
    sentence = entry(b.ref, "linux-sha512")["notice"]
    if b.a.platform.endswith("arm64"):
        b.case("the sentence about a file that names the kernel's code is missing", lambda a, r, e: replace(a, sentence, "", ("NOTICE.md",)), ["sentence"], ["linux-sha512"])
    else:
        b.case("that sentence on a platform without the file", lambda a, r, e: a.files.update({"NOTICE.md": a.files["NOTICE.md"] + sentence.encode()}), ["sentence"], ["linux-sha512"])
    if not b.linux:
        return

    def alpine_licence(a, r, e):
        entry(r, "libx11")["licence"] = "MIT"
        for old, new in (("libx11\t%s\tX11", "libx11\t%s\tMIT"), ("| libx11 | %s | X11", "| libx11 | %s | MIT")):
            replace(a, old % a.alpine["libx11"][0], new % a.alpine["libx11"][0])
    b.case("record and archive agree on another licence name than Alpine's recipe", alpine_licence, ["licence"], ["libx11"])

    def alpine_version(a, r, e):
        old = a.alpine["musl"][0]
        replace(a, old, old.partition("-r")[0] + "-r999")
    b.case("another version of an Alpine package in every place of the archive", alpine_version, ["installed", "version"], ["musl"])

    def no_library_of_a_tool(a, r, e):
        without(a, "libsm", "libsm")
        drop(r, "libsm")
    b.case("a library inside a tool that neither archive nor record names", no_library_of_a_tool, ["linked"], ["libsm"])

    def no_description(a, r, e):
        without(a, "gtk-shell", "gtk-shell")
        drop(r, "gtk-shell")
    b.case("a description that code was generated from, and neither archive nor record names it", no_description, ["linked"], ["gtk-shell"])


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
    b.note("each work inside a component, its entry taken out of the record: the search finds it again", not wrong and sorted(set(silent)) == b.search["resting on reading"],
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
    b = Bench(a)
    for evidence, level in ((None, "archive only"), (b.evidence, "with build evidence")):
        found, receipt, b.search = P.check(b.archive, b.ref, evidence)
        b.note("the archive as it is, " + level, not found, "; ".join("%s: %s: %s" % f for f in found[:5]) or "%d components, 0 faults" % len(receipt), level)
        if found:
            print("the controls need an archive that passes", file=sys.stderr)
            return 1
    controls(b)
    bad = [r for r in b.results if not r["holds"]]
    print("provenance controls: %s: %d controls, %d do not hold" % (a.platform, len(b.results), len(bad)))
    if a.receipt:
        with open(a.receipt + ".json", "w", encoding="utf-8") as f:
            json.dump({"platform": a.platform, "controls": b.results}, f, indent=1, ensure_ascii=False)
        with open(a.receipt + ".txt", "w", encoding="utf-8") as f:
            f.write("".join("%-5s%s  [%s]\n       %s\n" % ("ok" if r["holds"] else "FAIL", r["control"], r["level"], r["reported"]) for r in b.results))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
