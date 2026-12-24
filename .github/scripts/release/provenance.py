"""Checks the notices of a release archive against the sources that they come from.

  python3 provenance.py --root UNPACKED_ARCHIVE --platform macos_arm64|linux_arm64|linux_x64 --work DIR
                        [--evidence DIR --archive FILE] [--program REPOSITORY] [--receipt FILE]

It takes nothing from the packaging but the record (components.toml), the pins, and two modules that both use: sources.py
fetches and authenticates, readers.py reads linkers' maps and executables' records. What a text must be, which files
belong to which component and whose code is inside is worked out here again. Nothing of the archive is run.

Two levels. "Archive only" needs the archive and the network. "With build evidence" adds what the tools of the build
wrote themselves (EVIDENCE_DIR of package-release-asset.sh). README.md beside this file says what each establishes, and
what neither can show. --program names the repository, or a checkout, that has the commits of the program and of the
packaging scripts; the receipt says which was read. A source that cannot be fetched or authenticated is a failure."""

import argparse
import collections
import fnmatch
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import marks  # noqa: E402
import readers  # noqa: E402
import record  # noqa: E402
import sources  # noqa: E402

REPOSITORY = "https://github.com/shichirouji21/himitsu-bako.git"
UPSTREAM = {"age": ("AGE", "age/age"), "age-keygen": ("AGE", "age/age-keygen"), "fzf": ("FZF", "fzf")}
TABLES = {"COMPONENTS.tsv", "OBSERVED.tsv", "NOTICE.md", "BUILD-INFO.txt", "build-container-packages.txt"}
EXTRACT = "NOTICES-IN-SOURCE.txt"
CODE = (".hs", ".hsc", ".lhs", ".c", ".h", ".cmm", ".S", ".s", ".asm", ".xml", ".go")
APART = re.compile(r"(^|/)(tests?|testsuite|testdata|bench(marks?)?|examples?|demos?|docs?|man|specs|m4|tune|msvc_build|win32|wasm|js|jsbits)/|(^|/)Setup\.hs$|_test\.go$")
SPDX = {"BSD3": "BSD-3-Clause", "BSD2": "BSD-2-Clause"}
# Sources in which every file has its licence at its head, so that terms in a comment are no mark there.
OWN_TERMS = ("xclip", "wl-clipboard", "libXau", "libXt", "ghc-libffi")
FUNCTION = re.compile(rb"^func\b", re.M)
SMALL = 16  # bytes of code: an object that is linked and holds nothing of the work

Finding = collections.namedtuple("Finding", "kind who what")


def plain(text):
    """Text without marks, case and line ends: what is left to compare when a comment was taken out of its file."""
    return " ".join(re.findall(r"\w+", text)).lower()


def holder_lines(text):
    """The lines of a source file that name a holder, by a rule of this check's own."""
    found = []
    for line in text.splitlines():
        s = re.sub(r"^[\s/*#;@!{-]+|[\s*]+$", "", line)
        if re.match(r"(?i)(?:portions |\(c\)\s*|©\s*)?copyright\s*:?\s*(\(c\)|©|\d{4}|by )", s) or re.match(r"\((c|C)\) ?(The |\d{4}|[A-Z][a-z]+ [A-Z])", s) and re.search(r"\d{4}|Augustsson", s):
            found.append(s)
    return found


class Reference:
    """The authenticated sources, each fetched when it is first asked for: {path: bytes} by the source's name."""

    def __init__(self, work, archive, program):
        self.work, self.archive, self.program = work, archive, program
        self.record, self.entries, self.excluded = archive.record
        self.pins = sources.pins()
        self.shelf, self.got, self.told = sources.Shelf(work, self.record, self.pins), {}, {}
        self.memo = {}  # what was worked out from file contents alone, by the contents

    def files(self, name):
        if name not in self.got:
            self.got[name] = self._fetch(name)
        return self.got[name]

    def _fetch(self, name):
        shelf, told = self.shelf, self.told
        if name in ("age", "fzf"):
            files = shelf.recorded(name, self.archive.upstream(name))
            told[name] = shelf.identity[name]
        elif name.startswith("module:"):
            _, exe, module = name.split(":")
            module = next(m for m in self.archive.upstream(exe)["modules"] if readers.bare(m[0]) == module)
            files, told[name] = shelf.recorded("module", None, module), module[2]
        elif name in ("own", "scripts"):
            commit = self.archive.commits.get({"own": "source", "scripts": "packaging scripts"}[name], "")
            files, told[name] = sources.git(self.work, self.program, commit), "commit %s in %s" % (commit, self.program)
        elif name.startswith("alpine:"):
            files = self._alpine(name.partition(":")[2])
        else:
            files = shelf.files(name)
            told[name] = shelf.identity[name]
        return files

    def once(self, what, data, work):
        """work(data), done once for the same bytes."""
        key = (what, hash(data), len(data))
        if key not in self.memo:
            self.memo[key] = work(data)
        return self.memo[key]

    def _alpine(self, origin):
        """The files of an Alpine package's source, as the archive carries it, once its recipe has authenticated it."""
        row = self.archive.alpine.get(origin)
        if row is None:
            raise sources.Unauthentic("the archive does not say with which version and commit of Alpine's %s it was built" % origin)
        recipe = None
        for section in ("main", "community"):
            try:
                recipe = sources.git(self.work, self.record["alpine"]["recipe"], row[1], "%s/%s" % (section, origin))
                break
            except sources.Unauthentic as e:
                why = e
        if recipe is None:
            raise why
        text = recipe["APKBUILD"].decode()
        fields = dict(re.findall(r'^(pkgver|pkgrel|license)="?([^"\n]*)"?$', text, re.M))
        sums = {n: s for s, n in re.findall(r"^\s*([0-9a-f]{128})  (\S+)$", text.partition('sha512sums="')[2], re.M)}
        self.told["alpine:" + origin] = "recipe at aports commit " + row[1]
        self.got["recipe:" + origin] = {"files": recipe, "version": "%s-r%s" % (fields.get("pkgver"), fields.get("pkgrel")), "licence": fields.get("license"), "sums": sums}
        out = {}
        for n, want in sums.items():
            data = self.archive.files.get("sources/%s/%s" % (origin, n))
            if data is not None and sources.digest(data, "sha512") == want and ".tar." in n:
                out.update(sources.tar(data))
        if not out:
            raise sources.Unauthentic("the archive has no source of Alpine's %s that its recipe authenticates" % origin)
        return out


class Archive:
    """What an unpacked archive says and holds. Files are named relative to licenses/."""

    def __init__(self, root, platform):
        self.root, self.platform = root, platform
        self.record = record.load()
        self.files, base = {}, os.path.join(root, "licenses")
        for d, _, names in os.walk(base):
            for n in names:
                with open(os.path.join(d, n), "rb") as f:
                    self.files[os.path.relpath(os.path.join(d, n), base)] = f.read()
        self.executables = {}
        for exe in (record.PROGRAM, *record.UPSTREAM, *(record.LINUX_TOOLS if platform.startswith("linux") else ())):
            path = os.path.join(root, "libexec/himitsu-bako", exe if exe == record.PROGRAM else "tools/" + exe)
            with open(path, "rb") as f:
                self.executables[exe] = f.read()
        self.read_tables()

    def text(self, name):
        return self.files.get(name, b"").decode("utf-8", "replace")

    def read_tables(self):
        self.rows = [tuple(line.split("\t")) for line in self.text("COMPONENTS.tsv").splitlines() if line]
        self.inside = [tuple(line.split("\t")) for line in self.text("OBSERVED.tsv").splitlines() if line]
        info = self.text("BUILD-INFO.txt")
        self.commits = dict(re.findall(r"^(source|packaging scripts): commit ([0-9a-f]{40})\b", info, re.M))
        self.version = (re.match(r"himitsu-bako (\S+) for %s\n" % self.platform.replace("_", "-"), info) or [None, None])[1]
        # Alpine's packages: version and commit, as the archive names them. gcc has no commit there.
        self.alpine = {m[0]: (m[1], m[2]) for r in self.rows if len(r) == 5 for m in re.findall(r"\bAlpine (\S+) (\S+) \(aports ([0-9a-f]{40})\)", r[3])}
        self.gcc = next((m[1] for r in self.rows if len(r) == 5 for m in [re.search(r"\bAlpine gcc ([\w.]+-r\d+)", r[3])] if m), None)
        self._upstream = {}

    def upstream(self, exe):
        if exe not in self._upstream:
            self._upstream[exe] = readers.record_of(self.executables[exe])
        return self._upstream[exe]


# ---------------------------------------------------------------- what the archive must have

def source_key(component, name, exe):
    """The name in Reference of a source that an entry or a text names."""
    if name == "alpine":
        return "alpine:" + component.get("in", component["name"])
    if name == "module":
        return "module:%s:%s" % (exe, component.get("in", component["name"]))
    return name


def versions(component, archive):
    """The version that the archive must give a component; (version, None) or (None, why it is not known)."""
    v, exe = component["version"], component["inside"][0]
    if v == "source":
        return archive.version
    if v == "recorded":
        r = archive.upstream(exe)
        return r["toolchain"] if component["name"] == "runtime" else next((m[1] for m in r["modules"] if readers.bare(m[0]) == component["name"]), None)
    if v == "installed":
        return archive.gcc if component["name"] == "libgcc" else archive.alpine.get(component["name"], (None,))[0]
    if v == "himitsu-bako":
        return "himitsu-bako-%s" % archive.version
    if v in ("libffi", "libxdmcp"):
        return "%s-%s" % (v, archive.alpine.get(v, ("?",))[0])
    return v


def cabal_file(files, directory):
    """The Cabal file of a library of GHC, as {field: value}, by the library's own directory: other packages in GHC's
    source have the same names."""
    names = [n for n in files if os.path.dirname(n) == directory and n.endswith((".cabal", ".cabal.in"))]
    if len(names) != 1:
        raise ValueError("%d Cabal files in %s" % (len(names), directory))
    text = files[names[0]].decode("utf-8", "replace")
    fields = {k.lower(): v.strip() for k, v in reversed(re.findall(r"(?im)^(name|version|license|license-files?):[ \t]*(\S.*)$", text))}
    # Two libraries have the compiler's version, one of them as 9.1003 for 9.10.3.
    whole = files["VERSION"].decode().strip()
    major, minor, patch = whole.split(".")
    fields["version"] = fields["version"].replace("@ProjectVersionMunged@", whole).replace("@ProjectVersionForLib@", major + "." + minor + patch.zfill(2))
    return fields


def text_of(ref, component, item, exe):
    """[(name of the file in the archive, bytes, where it is from)] for one item of an entry's `text`. A piece cut out of a file
    has no name."""
    first, colon, rest = item.partition(":")
    names = component["source"] if isinstance(component["source"], list) else [component["source"]]
    if colon and first in ref.record:
        names, item = [first], rest
    out = None
    for name in names:
        key = source_key(component, name, exe)
        files, where = ref.files(key), "%s (%s)" % (key, ref.told.get(key, ""))
        inside = component.get("in", "") + "/" if name == "ghc" and component.get("in") else ""
        if item == "cabal":
            fields = cabal_file(files, component["in"])
            given = fields.get("license-file") or fields.get("license-files")
            if not given:
                raise ValueError("the Cabal file of %s names no licence file" % component["name"])
            got = [(os.path.basename(given), files[inside + given], "%s%s in %s" % (inside, given, where))]
        elif "~" in item:
            path, *words = item.split("~")
            path = next((n for n in sorted(files) if n == path or n.endswith("/" + path)), path)
            got = [(None, None, (files[path], words, "%s in %s" % (path, where)))]
        elif re.search(r":\d+-\d+$", item):
            path, a, b = re.fullmatch(r"(.*):(\d+)-(\d+)", item).groups()
            lines = files[path].split(b"\n")
            if int(b) > len(lines):
                raise ValueError("%s has no line %s" % (path, b))
            got = [(None, b"\n".join(lines[int(a) - 1:int(b)]) + b"\n", "%s, lines %s to %s, in %s" % (path, a, b, where))]
        elif "*" in item:
            got = [(n, files[n], "%s in %s" % (n, where)) for n in sorted(files) if fnmatch.fnmatch(n, item)]
        elif "+" in item:  # joined, as the project's own release does it
            got = [(os.path.basename(item.partition("+")[0]), b"".join(files[p] for p in item.split("+")), "%s in %s" % (item, where))]
        else:
            path = item if item in files and not (inside and inside + item in files) else inside + item
            got = [(os.path.basename(item), files[path], "%s in %s" % (path, where))]
        if not got:
            raise ValueError("%s has no %s" % (where, item))
        if out is not None and [g[1] for g in out] != [g[1] for g in got]:
            raise ValueError("%s is not the same in %s" % (item, " and ".join(names)))
        out = got
    return out


def origin_of(c, ref, exe, version):
    """What the archive must say about where an entry's text is from: the source as the record describes it, with the checksum,
    commit or hash by which this check, and not the packaging, found it authentic."""
    names, said = c["source"] if isinstance(c["source"], list) else [c["source"]], []
    for item in c["text"]:
        first = item.partition(":")[0]
        name = first if first in ref.record else names[0]
        key = source_key(c, name, exe)
        ref.files(key)
        if name == "own":
            one = "https://github.com/shichirouji21/himitsu-bako"
        elif name == "alpine":
            origin = c.get("in", c["name"])
            one = "Alpine %s %s (aports %s)" % (origin, *ref.archive.alpine[origin])
        else:
            one = "%s (%s)" % ("the module's archive, by the hash that the executable records" if name == "module" else ref.record[name]["what"], ref.told[key])
        said += [one] if one not in said else []
    said = "; ".join(said)
    if c["name"] == "libgcc":
        said = "Alpine gcc %s; %s" % (version, said)
    if {"source", "relink"} & set(c["asks"].split()) and c["source"] != "own":
        said += "; its source is in licenses/sources/" + c.get("in", c["name"])
    return said + (". " + c["why"] if c.get("why") else "")


def says(shipped, source, words):
    """Why a statement is not what a file says of itself; None when it is. Every line of it is in the file, in this order, and so
    are the words."""
    text, at = plain(source.decode("utf-8", "replace")), 0
    lines = [plain(x) for x in shipped.decode("utf-8", "replace").splitlines() if plain(x)]
    for line in lines:
        at = text.find(line, at)
        if at < 0:
            return "%r is not in it" % line[:60]
    return next(("it lacks %r" % w for w in words if plain(w) not in plain(shipped.decode("utf-8", "replace"))), None) if lines else "it is empty"


def covered(ref, component, exe_tables, archive):
    """{path: bytes} of the source files whose notices of single files belong into the extract of a component."""
    name, exe = component["name"], component["inside"][0]
    key = source_key(component, component["source"], exe)
    files = ref.files(key)
    if key == "ghc":
        top = component["in"] + "/"
        return {n: b for n, b in files.items() if n.startswith(top) and n.endswith(CODE) and not APART.search("/" + n)}
    if exe not in record.UPSTREAM:
        return {n: b for n, b in files.items() if n.endswith(CODE + (".h.in",)) and not APART.search("/" + n)}
    # Of the upstream executables: every file of the packages that a table of functions names, with the generators beside them.
    prefix = {"module": name + "/", "age": "age/", "fzf": "junegunn/fzf/"}.get(component["source"], "")
    packages = set().union(*(exe_tables[e][0] for e in component["inside"]))
    top = "src/" if component["source"].startswith("toolchain") else ""
    project = archive.upstream(exe)["project"][0]
    dirs = {top + p[len(prefix):] for p in packages if p.startswith(prefix)} | ({""} if prefix and prefix[:-1] in packages else set())
    if component["source"] in ("age", "fzf"):
        dirs |= {"cmd/" + e for e in component["inside"]} if component["source"] == "age" else {""}
        assert project
    return {n: b for n, b in files.items() if n.endswith(CODE) and not APART.search("/" + n) and (os.path.dirname(n) in dirs or os.path.dirname(n).partition("/_asm")[0] in dirs and "/_asm/" in n)}


# ---------------------------------------------------------------- the checks

def check(archive, ref, evidence=None, searching=True):
    """(findings, a line of the receipt for each component, what the search for marks came to). evidence: {file name: bytes}
    of the build, with "archive" -> (name, sha256). Without searching: for controls that do not concern the search."""
    found, receipt = [], []
    platform = archive.platform
    here = [c for c in ref.entries if platform in record.platforms(c)]
    fail = lambda kind, who, what: found.append(Finding(kind, who, what))  # noqa: E731
    expected = {}  # path in licenses/ -> component

    # ------------------------------------------------ the upstream executables are upstream's, and what they record
    tables = {}
    for exe in record.UPSTREAM:
        pin, member = UPSTREAM[exe]
        try:
            asset = ref.pins["%s_ASSET_%s" % (pin, platform)]
            data = sources.fetch(ref.work, asset, "%s/%s" % (ref.pins[pin + "_URL_BASE"], asset), ref.pins["%s_SHA256_%s" % (pin, platform)])
            if ref.once(member, data, lambda b: sources.tar(b, strip=0)[member]) != archive.executables[exe]:
                fail("executable", exe, "it is not the one of upstream's %s" % asset)
            tables[exe] = ref.once("table", archive.executables[exe], readers.function_table)
            r = archive.upstream(exe)
        except (ValueError, StopIteration) as e:
            fail("executable", exe, str(e))
            tables.setdefault(exe, (set(), set()))
            continue
        recorded = {(readers.bare(m[0]), m[1]) for m in r["modules"]} | {("runtime", r["toolchain"])}
        said = {(c["name"], versions(c, archive)) for c in here if exe in c["inside"] and {"module", "toolchain"} & set(c["shown_by"])}
        for c, v in sorted(recorded - said, key=str):
            fail("module", c, "%s records %s %s, and no entry has it" % (exe, c, v))
        for c, v in sorted(said - recorded, key=str):
            fail("module", c, "an entry says that %s has %s %s, and its record does not" % (exe, c, v))
        shown = {(row[1], row[2]) for row in archive.inside if len(row) == 3 and row[0] == exe}
        for c, v in sorted(recorded - shown, key=str):
            fail("module", c, "%s records %s %s, and the archive's table does not" % (exe, c, v))

    # ------------------------------------------------ each entry: version, licence, texts
    rows = collections.defaultdict(list)
    for row in archive.rows:
        if len(row) != 5:
            fail("table", "COMPONENTS.tsv", "a line without five fields: %r" % (row,))
            continue
        rows[(row[0], row[4])].append(row)
    wanted_rows, wanted_inside = set(), set()
    for c in here:
        name, exe = c["name"], c["inside"][0]
        line = {"component": name, "inside": c["inside"], "licence": c["licence"], "texts": []}
        before = len(found)
        version = versions(c, archive)
        place = c["place"].replace("{version}", version or "?")
        line.update(version=version, place="licenses/" + place)
        wanted_rows.add((name, place))
        wanted_inside |= {(e, name, version) for e in c["inside"]}
        got = rows.get((name, place), [])
        if len(got) != 1 and not (c["place"].startswith("haskell/") and [r for r in archive.rows if r[0] == name]):
            fail("entry", name, "the archive has %d lines for it in COMPONENTS.tsv, at licenses/%s" % (len(got), place))
        try:
            # What the source itself declares. Where it names its licence file, the record is not asked.
            declared, items = dict(version=version, licence=c["licence"]), c["text"]
            if c["source"] == "ghc" and c["place"].startswith("haskell/"):
                fields = cabal_file(ref.files("ghc"), c["in"])
                declared = dict(version=fields["version"], licence=SPDX.get(fields.get("license"), fields.get("license")))
                own = fields.get("license-file") or fields.get("license-files")
                if own:
                    items = ["cabal"]
                    if c["text"] != items and c["text"] != [own]:
                        fail("record", name, "the record names the licence file %s, the library's own Cabal file %s" % (" ".join(c["text"]), own))
                if fields["name"] != name:
                    fail("record", name, "the source at %s is of %s" % (c["in"], fields["name"]))
                if c["version"] != fields["version"]:
                    fail("version", name, "the record says %s, the library's own Cabal file %s" % (c["version"], fields["version"]))
            elif c["source"] == "alpine" and "in" not in c:
                ref.files("alpine:" + name)
                recipe = ref.got["recipe:" + name]
                declared = dict(version=recipe["version"], licence=recipe["licence"])
            elif c["source"] == "own":
                own = ref.files("own")
                text = own["himitsu-bako.cabal"].decode()
                declared = dict(version=re.search(r"^version:\s*(\S+)", text, re.M)[1], licence=re.search(r"^license:\s*(\S+)", text, re.M)[1])
            if c["licence"] != declared["licence"]:
                fail("licence", name, "the record says %s, the source declares %s" % (c["licence"], declared["licence"]))
            for r in [r for r in archive.rows if len(r) == 5 and r[0] == name and (r[4] == place or c["place"].startswith("haskell/"))]:
                if r[1] != declared["version"]:
                    fail("version", name, "the archive says %s, the source %s" % (r[1], declared["version"]))
                if r[2] != declared["licence"]:
                    fail("licence", name, "the archive says %s, the source declares %s" % (r[2], declared["licence"]))
                said = origin_of(c, ref, exe, r[1])
                if r[3] != said:
                    n = next((n for n, (x, y) in enumerate(zip(r[3], said)) if x != y), min(len(r[3]), len(said)))
                    fail("origin", name, "the archive says of its text that it is from: %s; it is from: %s" % tuple(("... " if n > 30 else "") + x[max(0, n - 30):n + 120] for x in (r[3], said)))
            pieces = []
            for item in items:
                for filename, data, where in text_of(ref, c, item, exe):
                    if filename is None:
                        pieces.append((data, where))
                        continue
                    path = place if place.endswith(".LICENSE") else "%s/%s" % (place, filename)
                    expected[path] = name
                    line["texts"].append({"file": "licenses/" + path, "expected": sources.digest(data), "found": sources.digest(archive.files[path]) if path in archive.files else None, "source": where})
                    if path not in archive.files:
                        fail("missing", name, "licenses/%s is not there; it is %s" % (path, where))
                    elif archive.files[path] != data:
                        fail("text", name, "licenses/%s is not the component's own text, %s" % (path, where))
            if pieces:
                path = "%s/LICENSE" % place
                expected[path] = name
                shipped = archive.files.get(path)
                line["texts"].append({"file": "licenses/" + path, "found": sources.digest(shipped) if shipped is not None else None, "source": "; ".join(w if isinstance(w, str) else w[2] for _, w in pieces)})
                if shipped is None:
                    fail("missing", name, "licenses/%s is not there; it is cut from %s" % (path, line["texts"][-1]["source"]))
                elif len(pieces) == 1 and pieces[0][0] is None:
                    source, words, where = pieces[0][1]
                    why = says(shipped, source, words)
                    if why:
                        fail("statement", name, "licenses/%s is not what %s says of itself: %s" % (path, where, why))
                else:
                    want = pieces[0][0] if len(pieces) == 1 else b"\n".join(("== %s\n\n" % w.partition(", in ")[0]).encode() + d for d, w in pieces)
                    line["texts"][-1]["expected"] = sources.digest(want)
                    if shipped != want:
                        fail("statement", name, "licenses/%s does not have the bytes of %s" % (path, line["texts"][-1]["source"]))
            # What says that the work is there, or which version it is.
            check_said(c, ref, fail)
            if c.get("extract"):
                path = "%s/%s" % (place, EXTRACT)
                expected[path] = name
                check_extract(name, path, archive, ref, covered(ref, c, tables, archive), fail)
        except (KeyError, TypeError, AttributeError) as e:
            fail("source", name, "not found in its source: %r" % e)
        except ValueError as e:
            fail("source", name, str(e))
        line["result"] = "ok" if len(found) == before else "FAIL"
        receipt.append(line)

    # ------------------------------------------------ the tables, and that nothing else is there
    for (name, place) in sorted(set(rows) - wanted_rows):
        if not [c for c in here if c["name"] == name and c["place"].startswith("haskell/")]:
            fail("entry", name, "the archive has a line for it at licenses/%s, and the record has no entry for %s" % (place, platform))
    have = {row for row in archive.inside if len(row) == 3}
    for e, n, v in sorted(wanted_inside - have, key=str):
        fail("inside", n, "OBSERVED.tsv does not say that %s has %s %s" % (e, n, v))
    for e, n, v in sorted(have - wanted_inside, key=str):
        fail("inside", n, "OBSERVED.tsv says that %s has %s %s, and the record does not" % (e, n, v))
    listed = {tuple(x.strip() for x in line.strip("| ").split(" | ")) for line in archive.text("NOTICE.md").splitlines() if re.match(r"\| .* \| `licenses/", line)}
    for row in archive.rows:
        if len(row) == 5 and (*row[:4], "`licenses/%s`" % row[4]) not in listed:
            fail("notice", row[0], "NOTICE.md does not have its line of COMPONENTS.tsv")
    if len(listed) != len(archive.rows):
        fail("notice", "NOTICE.md", "it lists %d components, COMPONENTS.tsv %d" % (len(listed), len(archive.rows)))
    check_materials(archive, ref, here, expected, fail)
    for path in sorted(set(archive.files) - set(expected) - TABLES):
        fail("unknown", path, "nothing accounts for licenses/%s" % path)

    # ------------------------------------------------ works inside the upstream executables, both ways
    for c in ref.entries:
        shown = [s.partition(":")[::2] for s in c["shown_by"] if s.startswith(("file:", "package:"))]
        for exe in c["inside"] if shown else ():
            hits = [p for kind, p in shown if p in tables[exe][kind == "file"]]
            if hits and c not in here:
                fail("work", c["name"], "%s has %s inside, and the entry does not name %s" % (exe, hits[0], platform))
            if not hits and c in here:
                fail("work", c["name"], "the entry says that %s has it, and its table names none of %s" % (exe, ", ".join(p for _, p in shown)))
    for pin, value in sorted(archive.reviewed.items()):
        if ref.pins.get(pin) != value:
            fail("reviewed", pin, "pins.sh has %s, and the source that was read for works of others is %s" % (ref.pins.get(pin), value))
    search = check_marks(ref, fail) if searching else {}
    if evidence is not None:
        check_evidence(archive, ref, here, evidence, fail)
    return found, receipt, search


def check_said(component, ref, fail):
    for item in component.get("said_by", ()):
        key, _, rest = item.partition(":")
        path, tilde, words = rest.partition("~")
        exe = next((e for e in record.UPSTREAM if key in {readers.bare(m[0]) for m in ref.archive.upstream(e)["modules"]}), None)
        files = ref.files(key if key in ref.record else "module:%s:%s" % (exe, key))
        data = files.get(path) if not path.endswith("/") else next((b for n, b in sorted(files.items()) if n.startswith(path)), None)
        if data is None:
            fail("said", component["name"], "%s is not in %s" % (path, key))
        elif tilde and plain(words) not in plain(data.decode("utf-8", "replace")):
            fail("said", component["name"], "%s in %s does not say %r" % (path, key, words))


def check_extract(name, path, archive, ref, files, fail):
    """Both directions: what the extract quotes is in the file that it cites, and every holder's line of a covered file is in it."""
    if path not in archive.files:
        fail("extract", name, "licenses/%s is not there" % path)
        return
    text = archive.text(path)
    # The mark of a comment in GMP's assembly is a word, and stands between the lines of a notice.
    texts = {n: ref.once(".asm" if n.endswith(".asm") else "plain", b, lambda b: plain(re.sub(r"(?m)^\s*(?:dnl|C)\b", "", b.decode("utf-8", "replace")) if n.endswith(".asm") else b.decode("utf-8", "replace")))
             for n, b in files.items()}
    whole = plain(text)
    for n in sorted(files):
        for line in ref.once("holders", files[n], lambda b: holder_lines(b.decode("utf-8", "replace"))):
            if plain(line) not in whole:
                fail("holder", name, "%s names a holder that licenses/%s lacks: %s" % (n, path, line[:100]))
    for part in re.split(r"^={20} ", text, flags=re.M)[1:]:
        cited, _, body = part.partition("\n")
        for line in body.splitlines():
            m = re.fullmatch(r"(.*\S)  \[(\S+?)(?: and \d+ more)?\]", line)
            quoted, where = (m[1], m[2]) if m else (line, cited.split()[0])
            if plain(quoted) and plain(quoted) not in texts.get(where, ""):
                fail("quote", name, "licenses/%s quotes from %s what is not there: %s" % (path, where, quoted[:100]))


def check_materials(archive, ref, here, expected, fail):
    """The sources that a licence asks for, each the authentic one, the scripts, and what is said about relinking."""
    for c in here:
        name = c["name"]
        if "source" not in c["asks"].split() or name in ("dlmalloc", "des-eay") or c.get("in") == "wl-clipboard":
            continue
        top = "sources/%s/" % name
        carried = {p[len(top):]: b for p, b in archive.files.items() if p.startswith(top)}
        try:
            if c["source"] == "alpine":
                ref.files("alpine:" + name)
                recipe = ref.got["recipe:" + name]
                want = {"aports/" + n: sources.digest(b, "sha512") for n, b in recipe["files"].items()}
                want.update({n: s for n, s in recipe["sums"].items() if n not in recipe["files"]})
                have = {n: sources.digest(b, "sha512") for n, b in carried.items()}
            elif name in ("libXau", "libXt"):
                want = {os.path.basename(ref.pins[name.upper() + "_URL"]): ref.pins[name.upper() + "_SHA256"]}
                have = {n: sources.digest(b) for n, b in carried.items()}
            elif c["source"] == "ghc-gmp":
                want = {n: sources.digest(b) for n, b in ref.files("ghc-gmp-carried").items()}
                have = {n: sources.digest(b) for n, b in carried.items()}
            else:  # an archive that Git made of the pinned commit
                want = ref.files(c["source"])
                have = sources.tar(next(iter(carried.values()))) if len(carried) == 1 else {}
                expected.update({top + n: name for n in carried})
        except (ValueError, KeyError) as e:
            fail("material", name, "its source cannot be checked: %s" % e)
            continue
        if c["source"] in ("alpine", "ghc-gmp") or name in ("libXau", "libXt"):
            expected.update({top + n: name for n in want})
        for n in sorted(set(want) - set(have)):
            fail("material", name, "its source is owed, and licenses/%s%s is not there" % (top, n))
        for n in sorted(set(want) & set(have)):
            if want[n] != have[n]:
                fail("material", name, "licenses/%s%s is not the authentic one" % (top, n))
        for n in sorted(set(have) - set(want)):
            fail("material", name, "licenses/%s has %s, which its source does not have" % (top, n))
    # The program's source and the scripts, each at the commit that the archive names.
    try:
        scripts = ref.files("scripts")
        for path in ref.archive.build_scripts:
            kept = "sources/build-scripts/" + path[len(".github/scripts/"):]
            expected[kept] = "build scripts"
            if kept not in archive.files:
                fail("script", os.path.basename(path), "the build reads it, and licenses/%s is not there" % kept)
            elif archive.files[kept] != scripts.get(path):
                fail("script", os.path.basename(path), "licenses/%s is not %s at the commit that the archive names" % (kept, path))
        carried = [p for p in archive.files if p.startswith("sources/himitsu-bako/")]
        expected.update(dict.fromkeys(carried, "himitsu-bako"))
        have, want = sources.tar(archive.files[carried[0]]) if len(carried) == 1 else {}, ref.files("own")
        if have != want:
            n = next((n for n in sorted(set(have) | set(want)) if have.get(n) != want.get(n)), "")
            fail("material", "himitsu-bako", "licenses/sources/himitsu-bako is not the program's source at the commit that the archive names: %s" % (n or "not there"))
        size = sum(len(archive.files[p]) for p in archive.files if p in carried or p.startswith("sources/build-scripts/"))
        ref.told["relink"] = "The program's source and the scripts of its build are carried in %d bytes, %d files." % (size, len(carried) + len(ref.archive.build_scripts))
    except ValueError as e:
        fail("script", "build scripts", str(e))
    words, pins = plain(archive.text("NOTICE.md")), ref.pins
    said = ["relinked with a modified", "licenses/sources/himitsu-bako/", "licenses/sources/build-scripts/", "licenses/BUILD-INFO.txt",
            pins["GHC_ASSET_" + archive.platform], pins["GHC_SHA256_" + archive.platform]] + ([pins["ALPINE_IMAGE"]] if archive.platform.startswith("linux") else [])
    for c in ref.entries:
        if "relink" in c["asks"].split() and c in here:
            for w in ["licenses/sources/%s/" % c["name"]] + said:
                if plain(w) not in words:
                    fail("relink", c["name"], "NOTICE.md does not say what linking with another version needs: %s" % w)
        if c.get("notice") and (plain(c["notice"]) in words) != (c in here):
            fail("sentence", c["name"], "NOTICE.md %s the sentence about it" % ("lacks" if c in here else "has, on a platform without it,"))


def check_marks(ref, fail):
    """Every hit of the search is an entry's or a reviewed dismissal's. The same files in every job: the libraries of GHC, the
    upstream executables of all platforms, and the sources that were read. Returns what the receipt says about it."""
    files, held = {}, set()
    try:
        for c in ref.entries:
            if c["place"].startswith("haskell/"):
                top = c["in"] + "/"
                files.update({("ghc", n): b for n, b in ref.files("ghc").items() if n.startswith(top) and not APART.search("/" + n)
                              and (n.endswith(CODE) or marks.LICENCE_FILE.match(os.path.basename(n)) and os.path.dirname(n) != c["in"])})
        for name in OWN_TERMS:
            files.update({(name, n): b for n, b in ref.files(name).items() if n.endswith(CODE) and not APART.search("/" + n)})
        for platform in record.PLATFORMS:
            for exe in record.UPSTREAM:
                pin, member = UPSTREAM[exe]
                asset = ref.pins["%s_ASSET_%s" % (pin, platform)]
                packed = sources.fetch(ref.work, asset, "%s/%s" % (ref.pins[pin + "_URL_BASE"], asset), ref.pins["%s_SHA256_%s" % (pin, platform)])
                data = ref.once(member, packed, lambda b: sources.tar(b, strip=0)[member])
                packages, named = ref.once("table", data, readers.function_table)
                for c in ref.entries:
                    if exe in c["inside"] and platform in record.platforms(c):
                        held |= {(c["name"], c["version"], s) for s in c["shown_by"] for kind, _, p in [s.partition(":")] if p in {"file": named, "package": packages}.get(kind, ())}
                r = ref.once("record", data, readers.record_of)
                trees = [("toolchain-" + r["toolchain"].replace(".", "_"), "", "src/")] + [(pin.lower(), readers.bare(r["project"][0]) + "/", "")]
                trees += [("module:%s:%s" % (exe, readers.bare(m[0])), readers.bare(m[0]) + "/", "") for m in r["modules"]]
                for key, prefix, top in trees:
                    label = key.split(":")[-1]
                    for n, b in ref.files(key).items():
                        if not n.startswith(top) or not n.endswith(CODE) or APART.search("/" + n):
                            continue
                        path = prefix + n[len(top):]
                        beside = os.path.dirname(path).partition("/_asm")[0]
                        data_only = n.endswith(".go") and not re.search(r"_(windows|plan9|js|wasip1)\.go$", n) and beside in packages and not ref.once("func", b, FUNCTION.search)
                        if path in named or data_only or "/_asm/" in path and beside in packages or n.startswith("cmd/" + exe + "/") and label == "age":
                            files[(label, n)] = b
    except (ValueError, KeyError) as e:
        fail("search", "sources", "cannot be searched: %r" % e)
        return {}
    for c in ref.entries:
        for s in c["shown_by"]:
            if s.startswith(("file:", "package:")) and (c["name"], c["version"], s) not in held:
                fail("dead", c["name"], "%s holds in no executable on no platform that the entry names" % s)
    by_source = collections.defaultdict(dict)
    for (label, n), b in files.items():
        by_source[label][n] = b
    claims = collections.defaultdict(list)
    for c in ref.entries:
        for item in c.get("said_by", ()):
            key, _, rest = item.partition(":")
            path, _, words = rest.partition("~")
            claims[(key, path)].append((words, c["name"]))
    dismissed = [dict(d, used=False) for d in ref.archive.dismissed]
    total, again, open_hits = 0, set(), 0
    for label in sorted(by_source):
        content = tuple((n, hash(b)) for n, b in sorted(by_source[label].items()))
        if (label, content) not in ref.memo:
            ref.memo[(label, content)] = marks.hits(by_source[label], terms=label not in OWN_TERMS)
        for kind, name, line, matched, comment in ref.memo[(label, content)]:
            total += 1
            who = [w for words, w in claims.get((label, name), ()) if plain(words) in plain(comment) or not words and kind == "files"]
            who += [w for (key, top), said in claims.items() if key == label and top.endswith("/") and name.startswith(top) and kind == "files" for _, w in said]
            again |= set(who)
            ruled = [d for d in dismissed if fnmatch.fnmatch(label, d["in"]) and fnmatch.fnmatch(name, d["file"]) and plain(d["words"]) in plain(comment)]
            for d in ruled:
                d["used"] = True
            if not who and not ruled:
                open_hits += 1
                fail("mark", "%s:%s" % (label, name), "line %d, %s: %r in %r: no entry and no dismissal" % (line, kind, matched[:70], comment[max(0, comment.find(matched) - 60):comment.find(matched) + 100]))
    for d in dismissed:
        if not d["used"]:
            fail("dismissal", "%s:%s" % (d["in"], d["file"]), "it matches nothing any more: %r" % d["words"])
    works = {c["name"] for c in ref.entries if c.get("said_by")}
    return {"files": len(files), "hits": total, "dismissals": len(dismissed), "found again": sorted(again), "resting on reading": sorted(works - again), "open": open_hits}


# ---------------------------------------------------------------- the build's evidence

def owner(path, member, apk):
    """What a linked file belongs to, by its path alone: ("ghc", library), ("own", ""), ("built", library), ("generated", library),
    ("apk", origin); None when nothing owns it."""
    clean = os.path.normpath(path)
    m = re.search(r"/haskell/ghc/lib/.*/(lib(?:HS[A-Za-z][A-Za-z0-9-]*?|Cffi))(?:-\d[^/]*)?\.a$", clean)
    if m:
        return "ghc", m[1]
    if re.search(r"/haskell/(dist-release|tmp)/|^/hb/work/build/tmp/", clean) or re.fullmatch(r"(xclip|xclib|xcprint)\.o|src/(libwl-clipboard\.a|wl-copy|wl-paste)\.p/[\w.-]+\.o", clean):
        return "own", ""
    m = re.fullmatch(r"/hb/work/xprefix/lib/(\w+)\.a", clean)
    if m:
        return "built", m[1]
    m = re.fullmatch(r"src/protocol/lib([\w-]+)\.a\.p/meson-generated_\.\._\1\.c\.o", clean)
    if m:
        return "generated", m[1]
    return ("apk", apk[clean]) if clean in apk else None


def check_evidence(archive, ref, here, evidence, fail):
    """The set of components against the linkers' maps, the build plan, Alpine's database and the generators' log."""
    get = lambda n: evidence[n].decode("utf-8", "surrogateescape")  # noqa: E731
    needed = ["archive.sha256", "program.sha256", "ghc-info.txt", "plan.json", "himitsu-bako.map"]
    tools = record.LINUX_TOOLS if archive.platform.startswith("linux") else ()
    needed += [t + ".map" for t in tools] + (["apk-installed.txt", "wl-clipboard-compile.log"] if tools else [])
    missing = [n for n in needed if not evidence.get(n)]
    if missing:
        fail("evidence", "the build", "it left no %s" % ", ".join(missing))
        return
    name, digest = evidence["archive"]
    if get("archive.sha256").split() != [digest, name]:
        fail("evidence", "the build", "it is of the archive %s, not of %s %s" % (" ".join(get("archive.sha256").split()), digest, name))
    if get("program.sha256").strip() != sources.digest(archive.executables[record.PROGRAM]):
        fail("evidence", "the build", "it is of another program than the one in the archive")
    commit = (re.search(r'"Project Git commit id","([0-9a-f]{40})"', get("ghc-info.txt")) or [None, None])[1]
    want = ref.files("ghc")["GIT_COMMIT_ID"].decode().strip()
    if commit != want:
        fail("compiler", "GHC", "the compiler that built the program is of commit %s, the source release of %s" % (commit, want))
    libraries = {c["name"] for c in here if c["place"].startswith("haskell/")}
    allowed = libraries | {x for e in ref.excluded for x in e.get("in_plan", ())}
    plan = {p["pkg-name"] for p in json.loads(get("plan.json"))["install-plan"]} - {"himitsu-bako"}
    for x in sorted(plan ^ allowed):
        fail("plan", x, "it is in the build plan and not in the record" if x in plan else "the record has it, and the build plan does not")
    apk, installed = {}, {}
    if tools:
        entry, directory = {}, ""
        for line in get("apk-installed.txt").splitlines() + [""]:
            key, _, value = line.partition(":")
            if not line:
                installed[entry.get("o")] = (entry.get("V"), entry.get("c"))
                entry = {}
            entry[key] = value
            directory = value if key == "F" else directory
            if key == "R":
                apk["/%s/%s" % (directory, value)] = "libgcc" if entry.get("o") == "gcc" else entry.get("o")
        for origin, (version, commit) in sorted(archive.alpine.items()):
            if installed.get(origin) != (version, commit):
                fail("installed", origin, "the archive says %s at %s, Alpine's database %s" % (version, commit, " at ".join(installed.get(origin, ("nothing", "all")))))
        if installed.get("gcc", (None,))[0] != archive.gcc or not str(archive.gcc).startswith(ref.pins["GCC_RUNTIME_VERSION"] + "-r"):
            fail("installed", "libgcc", "the archive says %s, Alpine's database %s, and the pinned texts are of %s" % (archive.gcc, installed.get("gcc", ("nothing",))[0], ref.pins["GCC_RUNTIME_VERSION"]))
        log = dict((os.path.basename(code)[:-2], desc) for desc, code in re.findall(r"wayland-scanner private-code (\S+) (\S+\.c)\b", get("wl-clipboard-compile.log")))
    held = collections.defaultdict(set)
    for exe in (record.PROGRAM, *tools):
        try:
            text = get(exe + ".map")
            members = readers.linked_members(text, exe, removed=False)
            whole = readers.linked_members(text, exe)
        except ValueError as e:
            fail("evidence", exe, str(e))
            continue
        symbols, shown, linked = readers.linked_symbols(text), set(), set()
        for path, member in sorted(whole):
            who = owner(path, member, apk)
            if who is None:
                fail("linked", exe, "nothing owns the linked file %s" % path)
                continue
            kind, thing = who
            if kind == "generated":
                desc = log.get(thing)
                if desc is None:
                    fail("linked", exe, "the generators' log does not say what %s was made from" % path)
                elif desc.startswith("/"):
                    shown.add("apk:" + apk.get(os.path.normpath("/" + desc.lstrip("/")), desc))
                else:
                    shown.add("description:" + os.path.basename(desc))
            elif kind != "own":
                shown.add({"ghc": "library:", "built": "built:", "apk": "apk:"}[kind] + thing)
        for path, member in members:
            if member:
                linked.add("object:%s:%s" % (readers.library_name(path), readers.object_name(member)))
        for c in ref.entries:
            if exe not in c["inside"]:
                continue
            marks_of = ["apk:" + c["name"] if s == "apk" else "built:" + c["name"] if s == "built" else s for s in c["shown_by"]]
            own = [s for s in marks_of if s in shown or s in linked or s.startswith("symbol:") and s.split(":", 2)[2] in symbols]
            held[(c["name"], c["version"])] |= set(own)
            if s_program(c, exe):
                continue
            if c in here and not own:
                fail("linked", c["name"], "the record says that %s has it, and the linker's map shows none of %s" % (exe, ", ".join(marks_of)))
            if own and c not in here:
                sizes = [readers.code_size(text, *s.split(":")[1:]) for s in own if s.startswith("object:")]
                if not c.get("elsewhere") or len(sizes) != len(own) or any(n is None or n > SMALL for n in sizes):
                    fail("linked", c["name"], "%s of %s is linked, %s bytes of code, and the entry does not name %s" % (", ".join(own), exe, sizes, archive.platform))
                else:
                    ref.told["elsewhere:%s" % c["name"]] = "%s of %s has %s bytes of code: %s" % (", ".join(own), exe, sizes[0], c["elsewhere"])
        known = {("apk:" if s == "apk" else "built:") + c["name"] if s in ("apk", "built") else s for c in here if exe in c["inside"] for s in c["shown_by"]}
        for s in sorted(shown - known):
            fail("linked", s.partition(":")[2], "%s of %s is linked or generated, and no entry has it" % (s, exe))


    for c in here:
        for s in c["shown_by"]:
            if s.startswith(("library:", "object:", "symbol:", "description:")) and s not in held[(c["name"], c["version"])]:
                fail("dead", c["name"], "%s holds in no executable of this platform" % s)


def s_program(component, exe):
    """Whether an entry rests on something else than the linker's map of this executable."""
    return all(s.startswith("program:") for s in component["shown_by"]) or exe in ("wl-copy", "wl-paste") and component["name"] == "wl-clipboard" or exe == component["name"] == "xclip"


# ---------------------------------------------------------------- known content, and the command

def read_test(archive, evidence):
    """The readers that the packaging uses too, on things of known content in the real files."""
    wrong = []
    packages, files = readers.function_table(archive.executables["age"])
    if not {"crypto/ecdh", "age/internal/bech32", "x/crypto/chacha20poly1305"} <= packages or not {"age/internal/bech32/bech32.go", "runtime/proc.go", "math/big/nat.go"} <= files or "math/sin.go" in files:
        wrong.append("the table of functions of age")
    r = archive.upstream("fzf")
    if r["project"][0].rpartition("/")[2] != "fzf" or "rivo/uniseg" not in {readers.bare(m[0]) for m in r["modules"]}:
        wrong.append("the record of fzf")
    if evidence:
        members = readers.linked_members(evidence["himitsu-bako.map"].decode("utf-8", "surrogateescape"), record.PROGRAM)
        names = {(readers.library_name(f), readers.object_name(m)) for f, m in members if m}
        if not {("libHSrts", "Hash"), ("libHSbytestring", "fpstring")} <= names or any("mtl" in f for f, _ in members):
            wrong.append("the linker's map of the program")
    return wrong


def load(root, platform):
    archive = Archive(root, platform)
    data = record.read()
    archive.build_scripts, archive.dismissed, archive.reviewed = data["build_scripts"]["files"], data.get("dismissed", []), data["reviewed"]
    return archive


def read_evidence(directory, archive_file):
    evidence = {}
    for n in os.listdir(directory):
        with open(os.path.join(directory, n), "rb") as f:
            evidence[n] = f.read()
    with open(archive_file, "rb") as f:
        evidence["archive"] = (os.path.basename(archive_file), sources.digest(f.read()))
    return evidence


def judged_by(files, used):
    """Which record a check went by: its checksum, and whether it is the one in the archive (files: those of licenses/)."""
    carried = files.get("sources/build-scripts/release/components.toml")
    return {"sha256": sources.digest(used), "compared": "the archive carries none" if carried is None else "%sthe one that the archive carries" % ("" if carried == used else "not ")}


def summary(platform, level, archive, program, by, found, receipt, search, told):
    """The readable receipt."""
    out = ["Notices of the archive for %s, checked against their sources" % platform, "", "Level: %s" % level] + (["Archive: %s, sha256 %s" % archive] if archive else []) + ["Program and scripts read from: %s" % program,
           "Record of components: sha256 %(sha256)s, %(compared)s" % by,
           "Result: %d components, %d faults" % (len(receipt), len(found)), ""]
    for r in receipt:
        out.append("%-5s%s %s  [%s]  in %s, at %s" % (r["result"], r["component"], r["version"], r["licence"], ", ".join(r["inside"]), r["place"]))
        for t in r["texts"]:
            out.append("       %s  sha256 %s%s" % (t["file"], t["found"], "" if t.get("expected", t["found"]) == t["found"] else ", expected " + str(t["expected"])))
            out.append("         from %s" % t["source"])
    if search:
        out += ["", "Search for marks of another origin: %(files)d files, %(hits)d hits, %(dismissals)d reviewed dismissals, %(open)d hits that nothing explains." % search,
                "Works in the record that it finds again: %s." % ", ".join(search["found again"]),
                "Works that it does not find, which rest on reading and on the pins alone: %s." % ", ".join(search["resting on reading"]),
                "A work that no word in a source points to is found by neither."]
    out += ["", told["relink"]] if "relink" in told else []
    out += ["", "Linked without the work of an entry in it:"] + ["  " + v for k, v in sorted(told.items()) if k.startswith("elsewhere:")] if any(k.startswith("elsewhere:") for k in told) else []
    out += ["", "Faults:"] + ["  %s: %s: %s" % f for f in found] if found else []
    return "\n".join(out) + "\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True)
    ap.add_argument("--platform", required=True, choices=record.PLATFORMS)
    ap.add_argument("--work", required=True)
    ap.add_argument("--evidence")
    ap.add_argument("--archive")
    ap.add_argument("--program", default=REPOSITORY)
    ap.add_argument("--receipt", help="writes RECEIPT.json and RECEIPT.txt")
    a = ap.parse_args()
    if bool(a.evidence) != bool(a.archive):
        ap.error("--evidence and --archive belong together")
    try:
        archive = load(a.root, a.platform)
        evidence = read_evidence(a.evidence, a.archive) if a.evidence else None
        wrong = read_test(archive, evidence)
        ref = Reference(os.path.abspath(a.work), archive, a.program)
        found, receipt, search = check(archive, ref, evidence)
        found = [Finding("reader", w, "is not read as it is") for w in wrong] + found
    except (OSError, ValueError, KeyError) as e:
        print("provenance: %s: %s" % (type(e).__name__, e), file=sys.stderr)
        return 1
    level = "with build evidence" if evidence else "archive only"
    for f in found:
        print("FAIL %s: %s: %s" % f)
    print("provenance: %s, %s: %d components, %d faults" % (a.platform, level, len(receipt), len(found)))
    if a.receipt:
        name, digest = evidence["archive"] if evidence else (None, None)
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "components.toml"), "rb") as f:
            by = judged_by(archive.files, f.read())
        out = {"platform": a.platform, "level": level, "archive": name, "sha256": digest, "program": sources.digest(archive.executables[record.PROGRAM]), "program read from": a.program, "record": by, "components": receipt, "search": search, "sources": ref.told, "faults": [f._asdict() for f in found]}
        with open(a.receipt + ".json", "w", encoding="utf-8") as f:
            json.dump(out, f, indent=1, ensure_ascii=False)
        with open(a.receipt + ".txt", "w", encoding="utf-8") as f:
            f.write(summary(a.platform, level, evidence and evidence["archive"], a.program, by, found, receipt, search, ref.told))
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
