"""Writes the notices of a release archive from the record of components.

  python3 notices.py --licenses STAGE/licenses --tools STAGE/libexec/himitsu-bako/tools --platform PLATFORM --program SOURCE_DIR
                     --work DIR [--apk FILE]

For each entry of components.toml that applies to the platform: its texts from its own authenticated source (sources.py), the
extract of the notices in its files, and where its licence asks for it the source, which on Linux build-linux.sh has put into
licenses/sources already. Then the tables COMPONENTS.tsv (component, version, licence, origin, place) and OBSERVED.tsv
(executable, component, version), and NOTICE.md. BUILD-INFO.txt must be there. --apk is Alpine's database of installed
packages. provenance.py checks the result and uses none of this."""

import argparse
import collections
import fnmatch
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import readers  # noqa: E402
import record  # noqa: E402
import sources  # noqa: E402

EXTRACT = "NOTICES-IN-SOURCE.txt"
HASKELL = (".hs", ".hsc", ".lhs")
SOURCE_FILES = HASKELL + (".c", ".h", ".h.in", ".cmm", ".S", ".s", ".asm", ".xml", ".go")
# Parts of a source that are not in an executable: tests, manuals, build systems, other systems.
APART = {"test", "tests", "testsuite", "testdata", "bench", "benchmark", "benchmarks", "example", "examples", "demo", "demos", "doc", "docs", "man", "specs",
         "m4", "tune", "msvc_build", "win32", "wasm", "js", "jsbits"}
HOLDER = re.compile(r"(?i:copyright.*(?:\(c\)|©|\d{4}|\bby\b))|(?i:©\s*\d{4})|^\([cC]\) ?(?:[A-Z\d]|The )")
TERMS = re.compile(r"(?i)permission|redistribut|warrant|licen[cs]e|public domain|freely|disclaim|all rights reserved")


# ---------------------------------------------------------------- the notices in source files

def comment_blocks(text, name):
    """The comments of a file as lists of lines without the marks around them."""
    if name.endswith(".xml"):
        found = [(a or b).splitlines() for a, b in re.findall(r"<copyright>(.*?)</copyright>|<!--(.*?)-->", text, re.S)]
        return [[line.strip() for line in block] for block in found]
    begin, end, single = (r"\{-", r"-\}", r"--+") if name.endswith(HASKELL) else (r"/\*", r"\*/", r"//+") if name.endswith((".c", ".h", ".h.in", ".cmm", ".go")) \
        else (r"/\*", r"\*/", r"(?://+|#|;+|@|!|dnl\b|C\b)")
    blocks = [m.group(1).splitlines() for m in re.finditer(begin + r"(.*?)" + end, text, re.S)]
    blocks += [m.group(0).splitlines() for m in re.finditer(r"(?:^[ \t]*%s.*\n?)+" % single, text, re.M)]
    return [[re.sub(r"^\s*(?:\*+|%s)?\s?\|?|[\s*]+$" % single, "", line) for line in block] for block in blocks]


def notices_in(files):
    """[(terms, [(line that names a holder, files)])]: the holders in {name: text}, together where the words that follow them in
    their comment are the same. Words that say nothing about terms are left out."""
    groups = collections.OrderedDict()
    for name in sorted(files):
        for block in comment_blocks(files[name], name):
            holders, body = [], []

            def close():
                if holders:
                    terms = "\n".join(body).strip("\n") if TERMS.search("\n".join(body)) else ""
                    group = groups.setdefault(re.sub(r"\W+", " ", terms).strip().lower(), (terms, collections.OrderedDict()))
                    for h in holders:
                        where = group[1].setdefault(h, [])
                        if name not in where:
                            where.append(name)
            field = None
            for line in block:
                s = line.strip()
                m = re.match(r"(Module|Copyright|License|Maintainer|Stability|Portability)\s*:\s*(.*)", s)
                field = m[1] if m else field if s else None
                if field == "Copyright" and name.endswith(HASKELL):
                    if (m and m[2]) or (not m and s):
                        holders.append(re.sub(r"\s+", " ", s))
                elif field and name.endswith(HASKELL):
                    if field == "License":
                        body.append(re.sub(r"\s+", " ", s))
                    if m and field == "Maintainer":
                        close()
                        holders, body = [], []
                elif HOLDER.search(s):
                    if any(body):
                        close()
                        holders, body = [], []
                    holders.append(s)
                elif holders and not body and s and re.search(r"(?:,|-|\band|\bby)$", holders[-1]):
                    holders[-1] += " " + s
                elif holders:
                    body.append(line.rstrip())
            close()
    return [(terms, list(holders.items())) for terms, holders in groups.values()]


def extract(name, authority, files):
    """The text of NOTICES-IN-SOURCE.txt for a component."""
    out = ["Notices in the source files of %s" % name, "",
           "An extract by search, made when the archive was built: the lines that name a holder in the comments of the files,",
           "each with a file that has it, and the terms that follow them there. Tests, manuals and build systems are left out.",
           "Some of the files are compiled for other systems only. It does not claim to be complete. The authority is the",
           "source itself: %s." % authority]
    found = notices_in(files)
    if not found:
        out += ["", "No such line was found."]
    for terms, holders in found:
        first = holders[0][1][0]
        out += ["", "=" * 20 + " " + first, ""]
        out += ["%s  [%s%s]" % (h, where[0], " and %d more" % (len(where) - 1) if len(where) > 1 else "") for h, where in holders]
        out += ["", terms] if terms else []
    return "\n".join(out) + "\n"


def in_executables(path):
    return path.endswith(SOURCE_FILES) and not APART & set(path.split("/")[:-1]) and not path.endswith(("Setup.hs", "_test.go"))


# ---------------------------------------------------------------- texts

def piece(files, item):
    """[(file name or None, bytes)] for an item of an entry's texts, in one source. None: a piece cut out of a file."""
    lines = re.fullmatch(r"(.+):(\d+)-(\d+)", item)
    if lines:
        return [(None, b"".join(files[lines[1]].splitlines(True)[int(lines[2]) - 1:int(lines[3])]))]
    if "~" in item:
        path, first, *others = item.split("~")
        text = next(files[p] for p in sorted(files) if ("/" + p).endswith("/" + path)).decode("utf-8", "replace")
        blocks = ["\n".join(b).strip("\n") for b in comment_blocks(text, path)]
        parts = [next(b for b in blocks if first in b).partition("\n\n")[0]] + [next(b for b in blocks if w in b) for w in others]
        return [(None, ("\n\n".join(parts) + "\n").encode())]
    if "*" in item:
        return [(p, files[p]) for p in sorted(files) if fnmatch.fnmatch(p, item)]
    if "+" in item:
        return [(os.path.basename(item.split("+")[0]), b"".join(files[p] for p in item.split("+")))]
    return [(os.path.basename(item), files[item])]


class Writer:
    def __init__(self, args):
        self.args, self.platform = args, args.platform
        table, entries, _ = record.load()
        self.here = [c for c in entries if self.platform in record.platforms(c)]
        self.shelf = sources.Shelf(args.work, table)
        self.records, self.tables = {}, {}
        for exe in record.UPSTREAM:
            with open(os.path.join(args.tools, exe), "rb") as f:
                data = f.read()
            self.records[exe], self.tables[exe] = readers.record_of(data), readers.function_table(data)
        self.apk = {}
        if args.apk:
            with open(args.apk, encoding="utf-8") as f:
                for block in f.read().split("\n\n"):
                    fields = dict(re.findall(r"^([oVc]):(.*)$", block, re.M))
                    if "o" in fields:
                        self.apk[fields["o"]] = (fields["V"], fields["c"])
        with open(os.path.join(args.program, "himitsu-bako.cabal"), encoding="utf-8") as f:
            self.version = re.search(r"^version:\s*(\S+)", f.read(), re.M)[1]

    def version_of(self, c):
        if c["version"] == "source":
            return self.version
        if c["version"] == "himitsu-bako":
            return "himitsu-bako-" + self.version
        if c["version"] == "recorded":
            return dict(readers.embedded_modules_of(self.records[c["inside"][0]]))[c["name"]]
        if c["version"] == "installed":
            return self.apk["gcc" if c["name"] == "libgcc" else c["name"]][0]
        return "%s-%s" % (c["version"], self.apk[c["version"]][0]) if c["version"] in self.apk else c["version"]

    def files(self, c, name):
        """(files, what authenticated them, what they are) of one source of an entry."""
        exe = c["inside"][0]
        what = self.shelf.table.get(name, {}).get("what", "")
        if name == "own":
            files = {}
            for path in ("LICENSE", "himitsu-bako.cabal"):
                with open(os.path.join(self.args.program, path), "rb") as f:
                    files[path] = f.read()
            return files, "", "https://github.com/shichirouji21/himitsu-bako"
        if name in ("age", "fzf"):
            files = self.shelf.recorded(name, self.records[name])
        elif name == "module":
            module = next(m for m in self.records[exe]["modules"] if readers.bare(m[0]) == c.get("in", c["name"]))
            files = self.shelf.recorded("module", None, module)
            name, what = "module:%s@%s" % module[:2], "the module's archive, by the hash that the executable records"
        elif name == "alpine":
            origin = c.get("in", c["name"])
            top, files = os.path.join(self.args.licenses, "sources", origin), {}
            for n in sorted(os.listdir(top)):
                if ".tar." in n:
                    with open(os.path.join(top, n), "rb") as f:
                        files.update(sources.tar(f.read()))
            return files, "", "Alpine %s %s (aports %s)" % (origin, *self.apk[origin])
        else:
            files = self.shelf.files(name)
        return files, self.shelf.identity[name], what

    def covered(self, c, files):
        """The files whose notices go into an entry's extract."""
        if c["source"] == "ghc":
            return {p: b for p, b in files.items() if p.startswith(c["in"] + "/") and in_executables(p)}
        if not set(c["inside"]) & set(record.UPSTREAM):
            return {p: b for p, b in files.items() if in_executables(p)}
        # The packages that the executables' tables of functions name, and the generators beside them.
        packages = set().union(*(self.tables[e][0] for e in c["inside"]))
        root = {"age": "age", "fzf": "junegunn/fzf"}.get(c["source"], c["name"] if c["source"] == "module" else "")
        out = {}
        for p, b in files.items():
            if not in_executables(p):
                continue
            directory = os.path.dirname(p).partition("/_asm")[0]
            if c["source"].startswith("toolchain"):
                wanted = directory.startswith("src/") and directory[4:] in packages
            else:
                wanted = (root + "/" + directory).rstrip("/") in packages or c["source"] == "age" and directory in ["cmd/" + e for e in c["inside"]] or c["source"] == "fzf" and directory == ""
            if wanted:
                out[p] = b
        return out

    def write(self, path, data):
        full = os.path.join(self.args.licenses, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "wb") as f:
            f.write(data)

    def entry(self, c):
        """Writes an entry's texts and gives its line of COMPONENTS.tsv."""
        version = self.version_of(c)
        place = c["place"].replace("{version}", version)
        names = c["source"] if isinstance(c["source"], list) else [c["source"]]
        cut, origins = [], []
        for item in c["text"]:
            other = item.partition(":")[0]
            files, identity, what = self.files(c, other if other in self.shelf.table else names[0])
            item = item[len(other) + 1:] if other in self.shelf.table else item
            if item == "cabal":
                own = [p for p in files if os.path.dirname(p) == c["in"] and p.endswith((".cabal", ".cabal.in"))]
                item = re.search(r"(?im)^license-files?:[ \t]*(\S+)", files[own[0]].decode())[1]
                item = c["in"] + "/" + item
            for name, data in piece(files, item):
                if name is None:
                    cut.append((item, data))
                else:
                    self.write(place if place.endswith(".LICENSE") else "%s/%s" % (place, name), data)
            said = what + (" (%s)" % identity if identity else "")
            origins += [said] if said not in origins else []
        if len(cut) == 1:
            self.write(place + "/LICENSE", cut[0][1])
        elif cut:
            heads = ["== %s, lines %s to %s\n\n" % re.fullmatch(r"(.+):(\d+)-(\d+)", item).groups() for item, _ in cut]
            self.write(place + "/LICENSE", b"\n".join(h.encode() + d for h, (_, d) in zip(heads, cut)))
        origin = "; ".join(origins)
        if c["name"] == "libgcc":
            origin = "Alpine gcc %s; %s" % (version, origin)
        kept = "sources/" + c.get("in", c["name"])
        if {"source", "relink"} & set(c["asks"].split()) and c["source"] != "own":
            origin += "; its source is in licenses/%s" % kept
        if c.get("extract"):
            files, _, _ = self.files(c, names[0])
            authority = "in licenses/" + kept if "source" in c["asks"].split() else origin
            texts = {p: b.decode("utf-8", "replace") for p, b in self.covered(c, files).items()}
            self.write("%s/%s" % (place, EXTRACT), extract("%s %s" % (c["name"], version), authority, texts).encode())
        return c["name"], version, c["licence"], origin + (". " + c["why"] if c.get("why") else ""), place

    def run(self):
        for c in self.here:
            if c["source"] == "ghc-gmp":
                for n, b in self.shelf.files("ghc-gmp-carried").items():
                    self.write("sources/%s/%s" % (c["name"], n), b)
        rows = sorted(self.entry(c) for c in self.here)
        self.write("COMPONENTS.tsv", "".join("\t".join(r) + "\n" for r in rows).encode())
        inside = sorted({(e, c["name"], self.version_of(c)) for c in self.here for e in c["inside"]})
        self.write("OBSERVED.tsv", "".join("\t".join(r) + "\n" for r in inside).encode())
        self.write("NOTICE.md", notice(self.version, self.platform, rows, [c["notice"] for c in self.here if c.get("notice")], self.shelf.pins).encode())
        print("notices: %d components for %s" % (len(rows), self.platform))


def notice(version, platform, rows, sentences, pinned):
    compiler = "%s/%s, sha256 %s" % (pinned["GHC_URL_BASE"], pinned["GHC_ASSET_" + platform], pinned["GHC_SHA256_" + platform])
    cabal = "%s/%s, sha256 %s" % (pinned["CABAL_URL_BASE"], pinned["CABAL_ASSET_" + platform], pinned["CABAL_SHA256_" + platform])
    container = "\n- on Linux the container in which the archive was built: %s" % pinned["ALPINE_IMAGE"] if platform.startswith("linux") else ""
    return """# Third-party software in himitsu-bako %s (%s)

This archive bundles the programs and libraries below, with the licence text of each in `licenses/` or, for a work that has
none, what its file says of itself. Every project whose code is inside an executable has an entry: a library that is linked, a
file that a library took over from another project, a description or table that code was generated from, or code that a file
says was carried over. Which is inside which executable is in `licenses/OBSERVED.tsv`.

Each text comes from the project's own source at the version that is inside; the table names that source and the checksum,
commit or hash that it was checked against. Where a version cannot be known, the entry says which source was taken.

Where a licence asks for the source, it is in `licenses/sources/`. Beside many licences, `NOTICES-IN-SOURCE.txt` has the lines
that name a holder in the project's source files. It is an extract by search and does not claim to be complete; the source is
the authority.

What is linked comes from the linkers and from what the compilers wrote into the executables. Works of other projects inside a
component do not show there. They were found by reading and searching the sources. A work that no word in the source points to
would have been missed.

The modules inside age, age-keygen and fzf are named as in the record that their compiler wrote into them, without the host in
front: x/sys is the module that the record calls HOST/x/sys. "runtime" is the language runtime and standard library.

These notices are an engineering reading of the licences, not legal advice.

%s| Component | Version | Licence | Origin | Licence text |
| --- | --- | --- | --- | --- |
%s
## Linking the program with another GMP

The himitsu-bako program links GMP statically (LGPL-3.0-or-later). It can be rebuilt and relinked with a modified GMP. In this
archive are:

- the source of the GMP that was used: `licenses/sources/gmp/`
- the program's own source (BSD-2-Clause): `licenses/sources/himitsu-bako/`
- the scripts that built this archive, `package-release-asset.sh` first: `licenses/sources/build-scripts/`

The last two are also in https://github.com/shichirouji21/himitsu-bako, at the two commits that `licenses/BUILD-INFO.txt` names.
What else is needed is not in the archive:

- the compiler, GHC %s: %s
- its build tool, cabal-install %s: %s%s
""" % (version, platform.replace("_", "-"), "".join(s + "\n\n" for s in sentences), "".join("| %s | %s | %s | %s | `licenses/%s` |\n" % r for r in rows),
       pinned["GHC_VERSION"], compiler, pinned["CABAL_VERSION"], cabal, container)


def main():
    ap = argparse.ArgumentParser()
    for name in ("--licenses", "--tools", "--program", "--work"):
        ap.add_argument(name, required=True)
    ap.add_argument("--platform", required=True, choices=record.PLATFORMS)
    ap.add_argument("--apk")
    a = ap.parse_args()
    try:
        Writer(a).run()
    except (OSError, ValueError, KeyError, StopIteration) as e:
        print("notices: %s: %s" % (type(e).__name__, e), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
