"""Checks the notices of a release archive against the sources that they come from.

  python3 provenance.py --root UNPACKED_ARCHIVE --platform macos_arm64|linux_arm64|linux_x64 --work DIR
                        [--archive FILE [--evidence DIR]] [--program REPOSITORY] [--receipt FILE]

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
import io
import json
import os
import re
import sys
import tarfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import marks  # noqa: E402
import readers  # noqa: E402
import record  # noqa: E402
import sources  # noqa: E402

REPOSITORY = "https://github.com/shichirouji21/himitsu-bako.git"
UPSTREAM = {"age": ("AGE", "age/age"), "age-keygen": ("AGE", "age/age-keygen"), "fzf": ("FZF", "fzf")}
TABLES = {"COMPONENTS.tsv", "OBSERVED.tsv", "NOTICE.md", "BUILD-INFO.txt"}
PACKAGES = "build-container-packages.txt"  # of the container, on Linux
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


def tree(top):
    """{path: bytes} of what is below a directory; None for what is neither a file nor a directory with something in it: a link,
    an empty directory, one that cannot be listed."""
    found = {}

    def walk(directory, name):
        try:
            entries = sorted(os.scandir(directory), key=lambda e: e.name)
        except OSError:
            entries = []
        if not entries:
            found[name] = None
        for e in entries:
            path = os.path.join(name, e.name)
            if e.is_dir(follow_symlinks=False):
                walk(e.path, path)
            elif e.is_file(follow_symlinks=False):
                with open(e.path, "rb") as f:
                    found[path] = f.read()
            else:
                found[path] = None
    walk(top, "")
    return found


def packed(path):
    """The same of a packed archive, read from the file itself."""
    found, above = {}, {"."}
    with tarfile.open(path) as t:
        for m in t:
            name = os.path.normpath(m.name)
            twice = name in found and not m.isdir()
            found[name] = "twice" if twice else t.extractfile(m).read() if m.isreg() else None
            while os.path.dirname(name):
                name = os.path.dirname(name)
                above.add(name)
    return {n: b for n, b in found.items() if n not in above}


def against(there, archive, name):
    """Where the tree that is checked is not what the archive holds that the receipt names."""
    return [Finding("archive", n, "%s, and in %s it is %s" % tuple(["the tree has it %s" % how(there.get(n, 0)), name, how(archive.get(n, 0))]))
            for n in sorted(set(there) | set(archive)) if there.get(n, 0) != archive.get(n, 0)]


def how(content):
    return "not at all" if content == 0 else "as no plain file" if content is None else content if content == "twice" else "with sha256 " + sources.digest(content)


class Reference:
    """The authenticated sources, each fetched when it is first asked for: {path: bytes} by the source's name."""

    def __init__(self, work, archive, program):
        self.work, self.archive, self.program = work, archive, program
        self.record, self.entries, self.excluded = archive.record
        self.pins = sources.pins()
        self.shelf, self.got, self.told = sources.Shelf(work, self.record, self.pins), {}, {}
        self.memo = {}  # what was worked out from file contents alone, by the contents

    def package(self, origin):
        """(version, commit) of an Alpine package: the commit is the archive's word, the version that of the recipe there."""
        commit = self.commit_of(origin)
        self.files("alpine:" + origin)
        return self.got["recipe:" + origin]["version"], commit

    def commit_of(self, origin):
        if not self.archive.aports.get(origin):
            raise sources.Unauthentic("the archive does not say from which commit of Alpine's recipes its %s was built" % origin)
        return self.archive.aports[origin][0]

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
            of = {readers.bare(m[0]): m for m in self.archive.upstream(exe)["modules"]}
            if module not in of:
                raise ValueError("%s records no module %s" % (exe, module))
            module = of[module]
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
        commit = self.commit_of(origin)
        recipe = None
        for section in ("main", "community"):
            try:
                recipe = sources.git(self.work, self.record["alpine"]["recipe"], commit, "%s/%s" % (section, origin))
                break
            except sources.Unauthentic as e:
                why = e
        if recipe is None:
            raise why
        text = recipe["APKBUILD"].decode()
        fields = dict(re.findall(r'^(pkgver|pkgrel|license)="?([^"\n]*)"?$', text, re.M))
        sums = {n: s for s, n in re.findall(r"^\s*([0-9a-f]{128})  (\S+)$", text.partition('sha512sums="')[2], re.M)}
        self.told["alpine:" + origin] = "recipe at aports commit " + commit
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
        self.whole, self.files, self.executables = tree(root), {}, {}
        for n, b in self.whole.items():
            if n.startswith("licenses/"):
                self.files[n[len("licenses/"):]] = b
        for exe in (record.PROGRAM, *record.UPSTREAM, *(record.LINUX_TOOLS if platform.startswith("linux") else ())):
            path = "libexec/himitsu-bako/" + (exe if exe == record.PROGRAM else "tools/" + exe)
            if self.whole.get(path) is None:
                raise ValueError("the archive has no %s" % path)
            self.executables[exe] = self.whole[path]
        self.read_tables()

    def text(self, name):
        return (self.files.get(name) or b"").decode("utf-8", "replace")

    def read_tables(self):
        lines = lambda name: self.text(name).removesuffix("\n").split("\n") if self.text(name) else []  # noqa: E731
        self.rows = [tuple(line.split("\t")) for line in lines("COMPONENTS.tsv")]
        self.inside = [tuple(line.split("\t")) for line in lines("OBSERVED.tsv")]
        # What only the archive can say: the two commits that it was built from, the commit of each Alpine package's recipe, and
        # the number of Alpine's build of gcc.
        self.commits = dict(re.findall(r"^(source|packaging scripts): commit ([0-9a-f]{40})\b", self.text("BUILD-INFO.txt"), re.M))
        self.aports = collections.defaultdict(list)
        for r in self.rows:
            for origin, commit in re.findall(r"\bAlpine (\S+) \S+ \(aports ([0-9a-f]{40})\)", "\t".join(r)):
                self.aports[origin] += [commit] if commit not in self.aports[origin] else []
        self.gcc_build = next((m[0] for r in self.rows if r[0] == "libgcc" and len(r) == 5 for m in [re.search(r"-r\d+$", r[1])] if m), "")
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


# Where a source says its own version.
DECLARED = {
    "fzf": ("install", r"^version=(\S+)$"),
    "xclip": ("configure.ac", r"^AC_INIT\(xclip, ([\d.]+)\)"),
    "wl-clipboard": ("meson.build", r"^\s*version: '([\d.]+)'"),
    "libXau": ("configure", r"^PACKAGE_VERSION='([\d.]+)'"),
    "libXt": ("configure", r"^PACKAGE_VERSION='([\d.]+)'"),
    "ghc-gmp": ("configure", r"^PACKAGE_VERSION='([\d.]+)'"),
    "ghc-libffi": ("configure", r"^PACKAGE_VERSION='([\d.]+)'"),
}
UNICODE = "libraries/ghc-internal/src/GHC/Internal/Unicode/Version.hs"


def declared(ref, name):
    path, pattern = DECLARED[name]
    m = re.search(pattern, ref.files(name)[path].decode("utf-8", "replace"), re.M)
    if not m:
        raise ValueError("%s of %s does not say its version" % (path, name))
    return m[1]


# Where a source says its own name, and what it calls itself where that is another name than the entry's.
NAMED = {
    "xclip": ("configure.ac", r"^AC_INIT\((\w+),"),
    "wl-clipboard": ("meson.build", r"^project\('([\w-]+)'"),
    "libXau": ("configure", r"^PACKAGE_NAME='([^']*)'"),
    "libXt": ("configure", r"^PACKAGE_NAME='([^']*)'"),
    "ghc-gmp": ("configure", r"^PACKAGE_NAME='([^']*)'"),
    "ghc-libffi": ("configure", r"^PACKAGE_NAME='([^']*)'"),
}
# The source of a component that the table of sources has under another name.
OWN_SOURCE = {"gmp": "ghc-gmp", "libffi-ghc": "ghc-libffi"}
CALLED = {"ghc-gmp": "GNU MP", "ghc-libffi": "libffi"}
# In which executables each kind of evidence can show something. The others are read from the linkers' maps, which only what is
# built here has.
SEEN_IN = {**dict.fromkeys(("module", "toolchain", "project", "file", "package"), record.UPSTREAM), "program": (record.PROGRAM,)}
# What is built here, and from which component's own code.
MADE_FROM = {record.PROGRAM: record.PROGRAM, "xclip": "xclip", "wl-copy": "wl-clipboard", "wl-paste": "wl-clipboard"}
LICENCE_FILE = re.compile(r"(?i)^(un)?licen[cs]e|^copying|^copyright|^notice|^patents|\.licen[cs]e(\.txt)?$")


def whole(c):
    """Whether an entry is a component of its own and not a work inside another one. Such a component says itself what it is: in the
    record of an executable, in a Cabal file, a recipe, or the file from which it is configured."""
    kinds = {x.partition(":")[0] for x in c["shown_by"]}
    return bool(kinds & {"library", "module", "toolchain", "project", "apk", "built"}) or c["version"] in ("source", "recorded", "installed") or c["name"] in (record.PROGRAM, "gmp")


def says_itself(ref, c, source):
    """(name, version) that a source gives for itself, None for a version that it does not give; None when it says nothing of itself."""
    files = ref.files(source_key(c, source, c["inside"][0]))
    found = lambda path, pattern: (re.search(pattern, files[path].decode("utf-8", "replace"), re.M) or [None, None])[1]  # noqa: E731
    if source == "own" or source == "ghc" and c["place"].startswith("haskell/"):
        fields = cabal_file(files, c.get("in", ""))
        return fields["name"], fields["version"]
    if source in ("module", "age", "fzf"):
        path = found("go.mod", r"^module (\S+)")
        return (readers.bare(path), None) if path else None
    if source.startswith("toolchain-"):
        return "runtime", found("VERSION", r"^\D+(\d\S*)")
    if source == "alpine":
        origin = c.get("in", c["name"])
        version, recipe = ref.package(origin)[0], ref.got["recipe:" + origin]["files"]["APKBUILD"].decode()
        return re.search(r"^pkgname=(\S+)", recipe, re.M)[1], version
    if source in NAMED:
        return found(*NAMED[source]), declared(ref, source)
    m = re.search(r"/gcc-mirror/gcc/releases/gcc-([\d.]+)/", ref.record[source].get("url", ""))
    return ("libgcc", m[1]) if m else None


def toolchain_of(ref, exe):
    """The toolchain that an upstream executable records; None when it has no record, which is said where the executables are read."""
    try:
        return ref.archive.upstream(exe)["toolchain"]
    except ValueError:
        return None


def check_tie(c, ref, version, fail):
    """The record's choices for an entry, against what the component and its source say themselves: from which source its text is, which
    files are its licence, whether it has an extract, what its licence asks for."""
    name, inside = c["name"], c["inside"]
    no = lambda what: fail("record", name, what)  # noqa: E731
    named = {c["source"]} if isinstance(c["source"], str) else set(c["source"])
    named |= {x.partition(":")[0] for x in c["text"] if ":" in x and x.partition(":")[0] in ref.record}
    kinds = {x.partition(":")[0] for x in c["shown_by"]}
    unseen = [e for e in inside if not any(e in SEEN_IN.get(k, (record.PROGRAM, *record.LINUX_TOOLS)) for k in kinds)]
    if unseen:
        no("it is said to be inside %s, and what shows it (%s) shows nothing there" % (", ".join(unseen), ", ".join(sorted(kinds))))
    for exe in [e for e, n in MADE_FROM.items() if n == name and e not in inside]:
        no("%s is built from it, and the record does not say so" % exe)
    tools = set(inside) & set(record.LINUX_TOOLS)
    if tools and name != "libgcc" and "source" not in c["asks"].split():
        no("it is inside %s, which is under the GPL, and the record does not ask for its source" % ", ".join(sorted(tools)))
    if name == "gmp" and "relink" not in c["asks"].split():
        no("it is under the LGPL and linked into the program, and the record does not ask for what linking it again needs")
    if "in" in c and not c["place"].startswith("haskell/") and version and not version.startswith(c["in"] + "-"):
        no("it lies in %s, and its version is that of something else: %s" % (c["in"], version))
    for source in sorted(named):
        said, what = says_itself(ref, c, source), ref.record.get(source, {}).get("what", "")
        if source.startswith("toolchain-"):
            users = {e for e in record.UPSTREAM if toolchain_of(ref, e) in (None, said[1]) and e in set(re.findall(r"\b(age-keygen|age|fzf)\b", what)) or toolchain_of(ref, e) == said[1]}
            if set(re.findall(r"\b(age-keygen|age|fzf)\b", what)) != users:
                no("the record calls the source %r, and the executables with its version are %s" % (what, ", ".join(sorted(users)) or "none"))
        else:
            # The number in the name of a source is that source's: of GHC's release, not of a library in it.
            number = ref.files("ghc")["VERSION"].decode().strip() if source == "ghc" else said and said[1]
            if number and set(re.findall(r"\d+(?:\.\d+)+", what)) - {number}:
                no("the record calls the source %r, and the source says that it is version %s" % (what, number))
        if whole(c):
            want = readers.bare(ref.archive.upstream(inside[0])["project"][0]) if "project" in c["shown_by"] else CALLED.get(source, name)
            if said is None or said[0] != want:
                no("its text is taken from the source %s, which %s" % (source, "says that it is %s" % said[0] if said else "does not say what it is"))
            elif said[1] and version and not (version == said[1] or name == "libgcc" and version.startswith(said[1] + "-r")):
                no("its text is taken from the source %s, which is of version %s, and it is %s" % (source, said[1], version))
    if not whole(c) and all(x.startswith("toolchain-") for x in named) and record.PROGRAM not in inside:
        have, want = {says_itself(ref, c, x)[1] for x in named}, set(recorded(ref, "runtime", inside))
        if have != want:
            no("its text is taken from the toolchain %s, and it is inside executables made with %s" % (", ".join(sorted(have)), ", ".join(sorted(want))))
    if whole(c) and name != "libgcc" and not c["place"].startswith("haskell/") and name != record.PROGRAM:
        top = {n for n in ref.files(source_key(c, c["source"], inside[0])) if "/" not in n and LICENCE_FILE.search(n)}
        taken = {n for item in c["text"] for part in item.split("+") for n in (fnmatch.filter(top, part) if "*" in part else [part])}
        lost, other = sorted(top - taken), sorted(n for n in taken - top if not n.startswith(".github/"))
        if lost or other:
            no("the licence files at the top of its source are %s, and the record takes %s" % (", ".join(sorted(top)), ", ".join(sorted(taken))))
    if name == "libgcc" and {os.path.basename(ref.record[x].get("url", "")) for x in named} != {"COPYING.RUNTIME", "COPYING3"}:
        no("its terms are GCC's exception and the licence that it is an exception to, and the record takes %s" % ", ".join(c["text"]))
    if bool(c.get("extract")) != (whole(c) and name not in ("libgcc", record.PROGRAM)):
        no("a component with a source of its own has an extract of the notices in it, and a work inside another one has none; the record says otherwise")


def check_alike(c, ref, fail):
    """An entry that is inside several of upstream's executables is the same thing in each: the same version and the same hash, commit or
    toolchain."""
    kinds, seen = set(c["shown_by"]), {}
    for exe in c["inside"] if kinds & {"module", "toolchain", "project"} else ():
        r = ref.archive.upstream(exe)
        seen[exe] = r["toolchain"] if "toolchain" in kinds else (*r["project"], r["settings"].get("vcs.revision")) if "project" in kinds else next((tuple(m) for m in r["modules"] if readers.bare(m[0]) == c["name"]), None)
    if len(set(seen.values())) > 1:
        fail("module", c["name"], "it is not the same in each: %s" % "; ".join("%s records %s" % (e, " ".join(map(str, v)) if isinstance(v, tuple) else v) for e, v in seen.items()))


def recorded(ref, name, executables):
    """The versions of a module, of the toolchain or of the project itself that upstream's executables record, in their order."""
    out = []
    for exe in executables:
        r = ref.archive.upstream(exe)
        of = dict({readers.bare(m[0]): m[1] for m in r["modules"]}, runtime=r["toolchain"], **{readers.bare(r["project"][0]): r["project"][1].removeprefix("v")})
        out += [of[name]] if name in of and of[name] not in out else []
    if not out:
        raise ValueError("%s records no %s" % (", ".join(executables), name))
    return out


def version_of(c, ref):
    """The version of what an entry names, as its own source, the recipe or the executable says it. The record's version is compared
    with this and never used for it."""
    name, said, source, inside = c["name"], c["version"], c["source"], c["inside"]
    program = lambda: re.search(r"^version:\s*(\S+)", ref.files("own")["himitsu-bako.cabal"].decode(), re.M)[1]  # noqa: E731
    ghc = lambda path, pattern: re.findall(pattern, ref.files("ghc")[path].decode("utf-8", "replace"), re.M)  # noqa: E731
    if name == record.PROGRAM:
        return program()
    if c["place"].startswith("haskell/"):
        return cabal_file(ref.files("ghc"), c["in"])["version"]
    if name == "libgcc":
        return ref.pins["GCC_RUNTIME_VERSION"] + ref.archive.gcc_build
    if {"module", "toolchain", "project"} & set(c["shown_by"]) and name != "fzf":
        return recorded(ref, name, inside)[0]
    if said == "installed":
        return ref.package(name)[0]
    if {"built", "library", "symbol", "project"} & {x.partition(":")[0] for x in c["shown_by"]} and OWN_SOURCE.get(name, name) in DECLARED:
        return declared(ref, OWN_SOURCE.get(name, name))
    if name == "xxHash":
        return ".".join(ghc("rts/xxhash.h", r"^#define XXH_VERSION_(?:MAJOR|MINOR|RELEASE) +(\d+)"))
    if name == "unicode-character-database" and record.PROGRAM in inside:
        return ".".join(ghc(UNICODE, r"^unicodeVersion = makeVersion \[(\d+), (\d+), (\d+)\]")[0])
    if name == "unicode-character-database":
        tables = {ref.files("toolchain-" + v.replace(".", "_"))["src/unicode/tables.go"] for v in recorded(ref, "runtime", inside)}
        return " and ".join(sorted({re.search(rb'^const Version = "([\d.]+)"', t, re.M)[1].decode() for t in tables}))
    if name == "filepath-in-template-haskell":
        return ghc("libraries/template-haskell/vendored-filepath/System/FilePath/Posix.hs", r"^-- Vendored from filepath v([\d.]+)")[0].rstrip(".")
    # A work inside something else is named after that, with its version.
    if said == record.PROGRAM:
        return "%s-%s" % (said, program())
    if source == "alpine":
        return "%s-%s" % (c["in"], ref.package(c["in"])[0])
    host = said.rpartition("-")[0]
    if host == "ghc":
        return "ghc-" + ref.files("ghc")["VERSION"].decode().strip()
    if host in ("libffi", "wl-clipboard"):
        return "%s-%s" % (host, declared(ref, {"libffi": "ghc-libffi"}.get(host, host)))
    return "%s-%s" % (host, " and ".join(recorded(ref, host, inside)))


def cabal_file(files, directory):
    """The Cabal file of a library of GHC, as {field: value}, by the library's own directory: other packages in GHC's
    source have the same names."""
    names = [n for n in files if os.path.dirname(n) == directory and n.endswith((".cabal", ".cabal.in"))]
    if len(names) != 1:
        raise ValueError("%d Cabal files in %s" % (len(names), directory))
    text = files[names[0]].decode("utf-8", "replace")
    if re.search(r"(?im)^(name|version|license|license-files?):[ \t]*$", text):
        raise ValueError("%s has a field whose value stands on another line, which is not read here" % names[0])
    fields = {k.lower(): v.strip() for k, v in reversed(re.findall(r"(?im)^(name|version|license|license-files?):[ \t]*(\S.*)$", text))}
    # Two libraries have the compiler's version, one of them as 9.1003 for 9.10.3.
    if "@" in fields["version"]:
        ghc = files["VERSION"].decode().strip()
        major, minor, patch = ghc.split(".")
        fields["version"] = fields["version"].replace("@ProjectVersionMunged@", ghc).replace("@ProjectVersionForLib@", major + "." + minor + patch.zfill(2))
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
            got = [(None, statement(files[path], words), "%s in %s" % (path, where))]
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


def origin_of(c, ref, version):
    """What the archive must say about where an entry's text is from: the source as the record describes it, with the checksum,
    commit or hash by which this check, and not the packaging, found it authentic."""
    names, said = c["source"] if isinstance(c["source"], list) else [c["source"]], []
    for item in c["text"]:
        first = item.partition(":")[0]
        name = first if first in ref.record else names[0]
        key = source_key(c, name, c["inside"][0])
        ref.files(key)
        if name == "own":
            one = "https://github.com/shichirouji21/himitsu-bako"
        elif name == "alpine":
            origin = c.get("in", c["name"])
            one = "Alpine %s %s (aports %s)" % (origin, *ref.package(origin))
        else:
            one = "%s (%s)" % ("the module's archive, by the hash that the executable records" if name == "module" else ref.record[name]["what"], ref.told[key])
        said += [one] if one not in said else []
    said = "; ".join(said)
    if c["name"] == "libgcc":
        said = "Alpine gcc %s; %s" % (version, said)
    if {"source", "relink"} & set(c["asks"].split()) and c["source"] != "own":
        said += "; its source is in licenses/sources/" + c.get("in", c["name"])
    return said


def statement(source, words):
    """What a C file says of itself, by a reading of this check's own: the first paragraph of the comment that has the first of the
    words, and whole the comments that have the others."""
    comments = ["\n".join(re.sub(r"^[\s*]+|[\s*]+$", "", x) for x in m[1].split("\n")).strip("\n")
                for m in re.finditer(r"/\*(.*?)\*/", source.decode("utf-8", "replace"), re.S)]
    out = []
    for w in words:
        comment = next((c for c in comments if w in c), None)
        if comment is None:
            raise ValueError("no comment has %r" % w)
        out.append(comment if out else comment.partition("\n\n")[0])
    return ("\n\n".join(out) + "\n").encode()


def covered(ref, component, exe_tables, archive):
    """{path: bytes} of the source files whose notices of single files belong into the extract of a component."""
    name, exe = component["name"], component["inside"][0]
    key = source_key(component, component["source"], exe)
    files, kept = ref.files(key), ref.memo.get(("code", key))
    if not kept or kept[0] is not files:
        kept = ref.memo[("code", key)] = files, [(n, b, os.path.dirname(n)) for n, b in files.items() if n.endswith(CODE + (".h.in",)) and not APART.search("/" + n)]
    code = kept[1]
    if key == "ghc":
        top = component["in"] + "/"
        return {n: b for n, b, _ in code if n.startswith(top) and n.endswith(CODE)}
    if exe not in record.UPSTREAM:
        return {n: b for n, b, _ in code}
    # Of the upstream executables: every file of the packages that a table of functions names, with the generators beside them.
    prefix = {"module": name + "/", "age": "age/", "fzf": "junegunn/fzf/"}.get(component["source"], "")
    packages = set().union(*(exe_tables[e][0] for e in component["inside"]))
    top = "src/" if component["source"].startswith("toolchain") else ""
    project = archive.upstream(exe)["project"][0]
    dirs = {top + p[len(prefix):] for p in packages if p.startswith(prefix)} | ({""} if prefix and prefix[:-1] in packages else set())
    if component["source"] in ("age", "fzf"):
        dirs |= {"cmd/" + e for e in component["inside"]} if component["source"] == "age" else {""}
        assert project
    return {n: b for n, b, d in code if n.endswith(CODE) and (d in dirs or "/_asm/" in n and d.partition("/_asm")[0] in dirs)}


# ---------------------------------------------------------------- the checks

def trouble(fail, who, e):
    """A source that is not authentic is one fault, and one in which something is not where the record says it is another."""
    fail("unauthentic" if isinstance(e, sources.Unauthentic) else "source", who, str(e) if isinstance(e, ValueError) else "not found in its source: %r" % e)


def check(archive, ref, evidence=None, searching=True):
    """(findings, a line of the receipt for each component, what the search for marks came to). evidence: {file name: bytes}
    of the build, with "archive" -> (name, sha256). Without searching: for controls that do not concern the search."""
    found, receipt = [], []
    platform = archive.platform
    here = [c for c in ref.entries if platform in record.platforms(c)]
    fail = lambda kind, who, what: found.append(Finding(kind, who, what))  # noqa: E731
    for what in read_test(archive, evidence):
        fail("reader", what, "is not read as it is")

    # ------------------------------------------------ the upstream executables are upstream's, and what they record
    tables = {}
    for exe in record.UPSTREAM:
        pin, member = UPSTREAM[exe]
        tables[exe] = (set(), set())
        try:
            asset = ref.pins["%s_ASSET_%s" % (pin, platform)]
            data = sources.fetch(ref.work, asset, "%s/%s" % (ref.pins[pin + "_URL_BASE"], asset), ref.pins["%s_SHA256_%s" % (pin, platform)])
            if ref.once(member, data, lambda b: sources.tar(b, strip=0)[member]) != archive.executables[exe]:
                fail("executable", exe, "it is not the one of upstream's %s" % asset)
        except (ValueError, KeyError) as e:
            trouble(fail, exe, e)
        try:
            tables[exe] = ref.once("table", archive.executables[exe], readers.function_table)
            r = archive.upstream(exe)
        except (ValueError, KeyError) as e:
            trouble(fail, exe, e)
            continue
        has = {readers.bare(m[0]) for m in r["modules"]} | {"runtime", r["project"][0].rpartition("/")[2]}
        named = {c["name"] for c in here if exe in c["inside"] and {"module", "toolchain", "project"} & set(c["shown_by"])}
        for c in sorted(has - named):
            fail("module", c, "%s records it, and no entry has it" % exe)
        for c in sorted(named - has):
            fail("module", c, "an entry says that %s has it, and the record in it does not" % exe)

    # ------------------------------------------------ each entry: its line in the tables, and its texts
    expected, unsure = {}, {}  # path in licenses/ -> component; an entry whose own source cannot tell -> its place
    lines, inside = [], []
    for c in here:
        name, exe = c["name"], c["inside"][0]
        line = {"component": name, "inside": c["inside"], "version": None, "licence": c["licence"], "place": "licenses/" + c["place"], "texts": []}
        receipt.append(line)
        try:
            # What the record chooses is compared also where the version cannot be found.
            version, why = None, None
            try:
                version = version_of(c, ref)
            except (KeyError, IndexError, TypeError, AttributeError, ValueError) as e:
                why = e
            check_tie(c, ref, version, fail)
            check_alike(c, ref, fail)
            if why:
                raise why
            if c["version"] not in ("source", "recorded", "installed", record.PROGRAM, c.get("in")) and c["version"] != version:
                fail("version", name, "the record says %s, its source or the executable %s" % (c["version"], version))
            place = c["place"].replace("{version}", version)
            # What the source itself declares. Where it names its licence file, the record is not asked.
            licence, items = c["licence"], c["text"]
            if c["place"].startswith("haskell/") or name == record.PROGRAM:
                fields = cabal_file(ref.files("ghc"), c["in"]) if name != record.PROGRAM else cabal_file(ref.files("own"), "")
                licence = SPDX.get(fields.get("license"), fields.get("license"))
                own = fields.get("license-file") or fields.get("license-files")
                if own:
                    items = ["cabal"] if name != record.PROGRAM else [own]
                    if c["text"] != ["cabal"] and c["text"] != [own]:
                        fail("record", name, "the record names the licence file %s, the library's own Cabal file %s" % (" ".join(c["text"]), own))
            elif c["source"] == "alpine" and "in" not in c:
                ref.package(name)
                licence = ref.got["recipe:" + name]["licence"]
            if c["licence"] != licence:
                fail("licence", name, "the record says %s, the source declares %s" % (c["licence"], licence))
            origin = origin_of(c, ref, version)
            lines.append((name, version, licence, origin + (". " + c["why"] if c.get("why") else ""), place))
            inside += [(e, name, version) for e in c["inside"]]
            line.update(version=version, licence=licence, place="licenses/" + place)
            pieces, wanted = [], []
            for item in items:
                for filename, data, where in text_of(ref, c, item, exe):
                    if filename is None:
                        pieces.append((data, where))
                    else:
                        wanted.append((place if place.endswith(".LICENSE") else "%s/%s" % (place, filename), data, where, "text"))
            if pieces:
                data = pieces[0][0] if len(pieces) == 1 else b"\n".join(("== %s\n\n" % w.partition(", in ")[0]).encode() + d for d, w in pieces)
                wanted.append(("%s/LICENSE" % place, data, "; ".join(w for _, w in pieces), "statement"))
            for path, data, where, kind in wanted:
                expected[path] = name
                shipped = archive.files.get(path)
                line["texts"].append({"file": "licenses/" + path, "expected": sources.digest(data), "found": sources.digest(shipped) if shipped is not None else None, "source": where})
                if shipped is None:
                    fail("missing", name, "licenses/%s is not there; it is %s" % (path, where))
                elif shipped != data:
                    fail(kind, name, "licenses/%s is not the component's own text, %s" % (path, where))
            # What says that the work is there, or which version it is.
            check_said(c, ref, fail)
            if c.get("extract"):
                path = "%s/%s" % (place, EXTRACT)
                expected[path] = name
                head = record.EXTRACT % {"name": "%s %s" % (name, version), "authority": "in licenses/sources/" + c.get("in", name) if "source" in c["asks"].split() else origin}
                check_extract(name, path, archive, ref, covered(ref, c, tables, archive), head, fail)
        except (KeyError, IndexError, TypeError, AttributeError, ValueError) as e:
            unsure[name] = c["place"].partition("{")[0]
            trouble(fail, name, e)

    # ------------------------------------------------ the tables, whole and in both directions
    compare_rows(archive.rows, sorted(lines), unsure, fail)
    there, want = collections.Counter(archive.inside), collections.Counter(inside)
    for row, says in sorted([(x, "lacks") for x in want - there] + [(x, "has twice" if x in want else "has, and nothing shows it,") for x in there - want]):
        if len(row) < 2 or row[1] not in unsure:
            fail("inside", row[1] if len(row) > 1 else "OBSERVED.tsv", "OBSERVED.tsv %s the line %r" % (says, " ".join(row)))
    check_words(archive, ref, here, sorted(lines), unsure, fail)

    # ------------------------------------------------ the sources, and that nothing else is there
    versions = {n: v for n, v, *_ in lines}
    check_materials(archive, ref, here, versions, unsure, expected, fail)
    if platform.startswith("linux"):
        expected[PACKAGES] = "the container"
        if not archive.files.get(PACKAGES):
            fail("container", PACKAGES, "the list of the container's packages is not there")
    for path in sorted(set(archive.files) - set(expected) - TABLES):
        if not any(place and path.startswith(place) for place in unsure.values()):
            fail("unknown", path, "nothing accounts for licenses/%s" % path)

    # ------------------------------------------------ works inside the upstream executables, both ways
    for c in ref.entries:
        shown = [s.partition(":")[::2] for s in c["shown_by"] if s.startswith(("file:", "package:"))]
        for exe in record.UPSTREAM if shown else ():
            hits, named = [p for kind, p in shown if p in tables[exe][kind == "file"]], c in here and exe in c["inside"]
            if hits and not named:
                fail("work", c["name"], "%s has %s inside, and the entry does not name it on %s" % (exe, hits[0], platform))
            if named and not hits:
                fail("work", c["name"], "the entry says that %s has it, and its table names none of %s" % (exe, ", ".join(p for _, p in shown)))
    for pin, value in sorted(archive.reviewed.items()):
        if ref.pins.get(pin) != value:
            fail("reviewed", pin, "pins.sh has %s, and the source that was read for works of others is %s" % (ref.pins.get(pin), value))
    search = check_marks(ref, fail) if searching else {}
    if evidence is not None:
        check_evidence(archive, ref, here, versions, evidence, fail)
    for line in receipt:
        line["result"] = "FAIL" if any(f.who == line["component"] for f in found) else "ok"
    return found, receipt, search


def compare_rows(rows, wanted, unsure, fail):
    """The lines of COMPONENTS.tsv against those that they must be, every field of each. Lines of one name that differ are paired so
    that the most alike are compared."""
    left = list(rows)
    missing = [w for w in wanted if w not in left or left.remove(w)]
    pairs = {}
    for _, n, m in sorted((sum(x != y for x, y in zip(r, w)), n, m) for n, w in enumerate(missing) for m, r in enumerate(left) if len(r) == 5 and r[0] == w[0]):
        if n not in pairs and m not in pairs.values():
            pairs[n] = m
    for n, w in enumerate(missing):
        if n not in pairs:
            fail("entry", w[0], "COMPONENTS.tsv has no line for it, at licenses/%s" % w[4])
            continue
        for kind, x, y in zip(("version", "licence", "origin", "place"), left[pairs[n]][1:], w[1:]):
            if x != y:
                at = next((k for k, (a, b) in enumerate(zip(x, y)) if a != b), min(len(x), len(y)))
                fail(kind, w[0], "the archive says %s, it is %s" % tuple(("... " if at > 30 else "") + z[max(0, at - 30):at + 120] for z in (x, y)))
    left = [r for m, r in enumerate(left) if m not in pairs.values()]
    for r in left:
        if r[0] not in unsure:
            fail("entry", r[0], "a line of COMPONENTS.tsv that no entry explains: %s" % " | ".join(r)[:200])


def check_words(archive, ref, here, lines, unsure, fail):
    """NOTICE.md and BUILD-INFO.txt, whole: the words are the record's, and what is filled in is what this check found."""
    if record.PROGRAM in unsure:
        return  # without the program's own version nothing of this can be filled in
    pins, platform, linux = ref.pins, archive.platform, archive.platform.startswith("linux")
    version = {n: v for n, v, *_ in lines}
    address = lambda tool: "%s/%s, sha256 %s" % (pins[tool + "_URL_BASE"], pins["%s_ASSET_%s" % (tool, platform)], pins["%s_SHA256_%s" % (tool, platform)])  # noqa: E731
    sentences = {c["notice"]: c["name"] for c in here if c.get("notice")}
    want = record.NOTICE % {
        "gmp_licence": next((l for n, _, l, *_ in lines if n == "gmp"), "").partition(" OR ")[0], "program_licence": next((l for n, _, l, *_ in lines if n == record.PROGRAM), ""),
        "version": version.get(record.PROGRAM), "platform": platform.replace("_", "-"), "sentences": "".join(x + "\n\n" for x in sentences),
        "rows": "".join("| %s | %s | %s | %s | `licenses/%s` |\n" % r for r in lines), "ghc": pins["GHC_VERSION"], "compiler": address("GHC"),
        "cabal": pins["CABAL_VERSION"], "build_tool": address("CABAL"), "container": "\n" + record.CONTAINER % pins["ALPINE_IMAGE"] if linux else ""}
    have, want = archive.text("NOTICE.md").split("\n"), want.split("\n")
    lost, more = collections.Counter(want) - collections.Counter(have), collections.Counter(have) - collections.Counter(want)
    told = {c["notice"]: c["name"] for c in ref.entries if c.get("notice")}
    for some, says in ((lost, "NOTICE.md lacks"), (more, "NOTICE.md has, and nothing says so")):
        for line in some:
            m = re.match(r"\| (\S+) \| ", line)
            who = m[1] if m else next((n for x, n in told.items() if x in line), "NOTICE.md")
            who = "gmp" if "links GMP statically" in line and "gmp" in unsure else who
            if who not in unsure:
                fail("notice", who, "%s: %s" % (says, line[:200] or "an empty line"))
    if have != want and not lost and not more:
        fail("notice", "NOTICE.md", "its lines are in another order")

    tools = "age %s, age-keygen %s, fzf %s" % (version.get("age"), version.get("age"), version.get("fzf"))
    tools += ", wl-clipboard %s (wl-copy, wl-paste), xclip %s" % (version.get("wl-clipboard"), version.get("xclip")) if linux else ""
    built = "GHC %s and cabal-install %s (official binary distributions)" % (pins["GHC_VERSION"], pins["CABAL_VERSION"])
    built += " in Alpine %s, static (musl)" % pins["ALPINE_IMAGE"].partition("alpine:")[2] if linux else ", macOS %s or later" % pins["MACOS_DEPLOYMENT_TARGET"]
    v, commit = re.escape(str(version.get(record.PROGRAM))), "[0-9a-f]{40}"
    patterns = ["himitsu-bako %s for %s" % (v, platform.replace("_", "-")), r"source: commit %s \((tag v%s|candidate for v%s, not a tag)\)" % (commit, v, v), "packaging scripts: commit " + commit,
                re.escape("toolchain: " + built), re.escape("bundled tools: " + tools), r"built by: https://\S+/actions/runs/\d+ \(attempt \d+\)"]
    info = archive.text("BUILD-INFO.txt").removesuffix("\n").split("\n")
    # Whoever builds an archive somewhere else than in a workflow has no last line.
    for n in range(max(len(info), len(patterns) - 1)):
        if n >= len(info) or n >= len(patterns) or not re.fullmatch(patterns[n], info[n]):
            if not {"age", "fzf", "wl-clipboard", "xclip"} & set(unsure):
                fail("build info", "BUILD-INFO.txt", "line %d is %r" % (n + 1, info[n] if n < len(info) else "missing"))


def check_said(component, ref, fail):
    for item in component.get("said_by", ()):
        key, _, rest = item.partition(":")
        path, tilde, words = rest.partition("~")
        if key not in ref.record:
            exe = next((e for e in record.UPSTREAM if key in {readers.bare(m[0]) for m in ref.archive.upstream(e)["modules"]}), None)
            if exe is None:
                raise ValueError("no upstream executable records the module %s" % key)
            key = "module:%s:%s" % (exe, key)
        files = ref.files(key)
        data = files.get(path) if not path.endswith("/") else next((b for n, b in sorted(files.items()) if n.startswith(path)), None)
        if data is None:
            fail("said", component["name"], "%s is not in %s" % (path, key))
        elif tilde and plain(words) not in plain(data.decode("utf-8", "replace")):
            fail("said", component["name"], "%s in %s does not say %r" % (path, key, words))


def check_extract(name, path, archive, ref, files, head, fail):
    """Both directions: what the extract quotes is in the file that it cites, and every holder's line of a covered file is in it. Its
    head is the one that it must have."""
    if path not in archive.files:
        fail("extract", name, "licenses/%s is not there" % path)
        return
    # The same extract against the same files is looked at once.
    key = (path, head, archive.files[path], frozenset((n, hash(b)) for n, b in files.items()))
    if key not in ref.memo:
        ref.memo[key] = []
        read_extract(name, path, archive, ref, files, head, lambda *f: ref.memo[key].append(f))
    for f in ref.memo[key]:
        fail(*f)


def as_written(text):
    """A comment's text on one line, letter by letter with its case and punctuation, but without the marks of a comment at the ends of
    each line."""
    ends = " \t\r\f*/#;@!|-{}<>"
    return " ".join(" ".join(re.sub(r"^(?:dnl|C)(?=\s|$)", "", line.strip(ends)).strip(ends) for line in text.splitlines()).split())


def read_extract(name, path, archive, ref, files, head, fail):
    text = archive.text(path)
    body = text[len(head):] if text.startswith(head) else ""
    sections = re.split(r"(?m)^={20} ", body)
    if body != "\n\n%s\n" % record.NO_HOLDER and (sections[0] != "\n\n" or len(sections) < 2):
        fail("extract", name, "licenses/%s does not begin as it must, with its source and its first notice" % path)
    # The mark of a comment in GMP's assembly is a word, and stands between the lines of a notice.
    said = plain(text)
    for n in sorted(files):
        for line in ref.once("holders", files[n], lambda b: holder_lines(b.decode("utf-8", "replace"))):
            if plain(line) not in said:
                fail("holder", name, "%s names a holder that licenses/%s lacks: %s" % (n, path, line[:100]))
    written = lambda n: ref.once("written", files[n], lambda b: as_written(b.decode("utf-8", "replace")))  # noqa: E731
    # A notice: the file that it is from, the lines that name a holder, each with a file, and the terms as that first file has them.
    for section in sections[1:]:
        cited, _, rest = section.partition("\n")
        first, *lines = rest.split("\n")
        holders = lines[:lines.index("")] if "" in lines else lines
        named = [re.fullmatch(r"(.*\S)  \[(\S+?)(?: and \d+ more)?\]", x) for x in holders]
        if cited not in files or first or not named or not all(named) or named[0][2] != cited:
            fail("extract", name, "licenses/%s has a notice of no form that it can have: %s" % (path, repr(section[:120])))
            continue
        for quoted, where in [(m[1], m[2]) for m in named] + [(x, cited) for x in lines[len(holders):]]:
            if as_written(quoted) and (where not in files or as_written(quoted) not in written(where)):
                fail("quote", name, "licenses/%s quotes from %s what is not there as it is written: %s" % (path, where, quoted[:100]))


def repository(files, top, name, want):
    """What is wrong with a source that is carried as an archive that Git made of a commit, as sentences: its name, and that it has the
    files of that commit in one directory and nothing beside it."""
    if sorted(files) != [name + ".tar.gz"]:
        return ["licenses/%s has %s, and must have %s.tar.gz alone" % (top, ", ".join(sorted(files)) or "nothing", name)]
    data = files[name + ".tar.gz"]
    try:
        with tarfile.open(fileobj=io.BytesIO(data or b"")) as t:
            members = list(t)
    except (tarfile.TarError, EOFError, OSError) as e:
        return ["licenses/%s%s.tar.gz cannot be read: %s" % (top, name, e)]
    beside = [m.name for m in members if m.name != name and not m.name.startswith(name + "/")]
    if beside:
        return ["licenses/%s%s.tar.gz has %s beside its directory" % (top, name, beside[0])]
    # Every member that is no directory counts, also a link that leads nowhere, of which there is no content to compare.
    named = collections.Counter(m.name[len(name) + 1:] for m in members if not m.isdir())
    twice = sorted(n for n, k in named.items() if k > 1)
    if twice:
        return ["licenses/%s%s.tar.gz has %s twice" % (top, name, twice[0])]
    have = dict(dict.fromkeys(named), **sources.tar(data))
    return ["licenses/%s%s.tar.gz: %s is not that of the commit" % (top, name, n) for n in sorted(set(have) | set(want)) if n not in have or n not in want or have[n] != want[n]]


def check_materials(archive, ref, here, versions, unsure, expected, fail):
    """The sources that a licence asks for, each the authentic one, the program's own, and the scripts."""
    owed = {c["name"] for c in here if "source" in c["asks"].split() and "in" not in c}
    for c in here:
        name = c["name"]
        if "source" not in c["asks"].split():
            continue
        if "in" in c:
            if c["in"] not in owed:
                fail("material", name, "its source is that of %s, which is not carried" % c["in"])
            continue
        top = "sources/%s/" % name
        carried = {p[len(top):]: b for p, b in archive.files.items() if p.startswith(top)}
        if name in unsure:  # its source is not authentic or not whole, and that is said already
            expected.update({top + n: name for n in carried})
            continue
        pin = ref.record.get(c["source"], {}).get("pin", "")
        if c["source"] == "alpine":
            recipe, algorithm = ref.got["recipe:" + name], "sha512"
            want = {"aports/" + n: sources.digest(b, "sha512") for n, b in recipe["files"].items()}
            want.update({n: x for n, x in recipe["sums"].items() if n not in recipe["files"]})
        elif c["source"] == "ghc-gmp":
            want, algorithm = {n: sources.digest(b) for n, b in ref.files("ghc-gmp-carried").items()}, "sha256"
        elif pin.endswith("_SHA256"):
            want, algorithm = {os.path.basename(ref.pins[pin.replace("_SHA256", "_URL")]): ref.pins[pin]}, "sha256"
        else:
            kept = "%s-%s" % (name, versions[name])
            expected[top + kept + ".tar.gz"] = name
            for what in repository(carried, top, kept, ref.files(c["source"])):
                fail("material", name, what)
            continue
        expected.update({top + n: name for n in want})
        for n in sorted(want):
            if carried.get(n) is None:
                fail("material", name, "its source is owed, and licenses/%s%s is not there" % (top, n))
            elif sources.digest(carried[n], algorithm) != want[n]:
                fail("material", name, "licenses/%s%s is not the authentic one" % (top, n))
    # The program's source and the scripts, each at the commit that the archive names.
    top = "sources/himitsu-bako/"
    try:
        own = {p[len(top):]: b for p, b in archive.files.items() if p.startswith(top)}
        name = "himitsu-bako-%s" % versions.get(record.PROGRAM)
        expected[top + name + ".tar.gz"] = record.PROGRAM
        for what in repository(own, top, name, ref.files("own"))[:5]:
            fail("material", record.PROGRAM, what)
        scripts, size = ref.files("scripts"), sum(len(b or b"") for b in own.values())
        for path in archive.build_scripts:
            kept = "sources/build-scripts/" + path[len(".github/scripts/"):]
            expected[kept] = "build scripts"
            size += len(archive.files.get(kept) or b"")
            if archive.files.get(kept) is None:
                fail("script", os.path.basename(path), "the build reads it, and licenses/%s is not there" % kept)
            elif archive.files[kept] != scripts.get(path):
                fail("script", os.path.basename(path), "licenses/%s is not %s at the commit that the archive names" % (kept, path))
        ref.told["relink"] = "The program's source and the scripts of its build are carried in %d bytes, %d files." % (size, len(own) + len(archive.build_scripts))
    except ValueError as e:
        expected.update({p: record.PROGRAM for p in archive.files if p.startswith((top, "sources/build-scripts/"))})
        trouble(fail, record.PROGRAM, e)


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
        trouble(fail, "the search", e)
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
    for name in sorted((works - again) ^ (works & set(ref.archive.rests_on_reading))):
        fail("search", name, "the search does not find it again, and the record does not say so" if name not in again else "the record says that the search does not find it, and it does")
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


def check_evidence(archive, ref, here, versions, evidence, fail):
    """The set of components against the linkers' maps, the build plan, Alpine's database and the generators' log."""
    get = lambda n: evidence[n].decode("utf-8", "surrogateescape")  # noqa: E731
    needed = ["given.txt", "archive.sha256", "program.sha256", "ghc-info.txt", "plan.json", "himitsu-bako.map"]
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
    info = re.search(r"^source: commit ([0-9a-f]{40}) \((tag|candidate) .*\)\npackaging scripts: commit ([0-9a-f]{40})$", archive.text("BUILD-INFO.txt"), re.M)
    if get("given.txt") != ("source %s\nscripts %s\nkind %s\n" % (info[1], info[3], info[2]) if info else None):
        fail("given", "the build", "BUILD-INFO.txt says %s, and the job was given %s" % (" ".join(info.group(1, 3, 2)) if info else "nothing of it", " ".join(get("given.txt").split())))
    commit = (re.search(r'"Project Git commit id","([0-9a-f]{40})"', get("ghc-info.txt")) or [None, None])[1]
    want = ref.files("ghc")["GIT_COMMIT_ID"].decode().strip()
    if commit != want:
        fail("compiler", "GHC", "the compiler that built the program is of commit %s, the source release of %s" % (commit, want))
    libraries = {c["name"] for c in here if c["place"].startswith("haskell/")}
    allowed = libraries | {x for e in ref.excluded for x in e.get("in_plan", ())}
    planned = {p["pkg-name"]: p["pkg-version"] for p in json.loads(get("plan.json"))["install-plan"]}
    plan = set(planned) - {record.PROGRAM}
    for x in sorted(libraries | {record.PROGRAM}):
        if x in planned and x in versions and planned[x] != versions[x]:
            fail("plan", x, "it is %s in the build plan, and %s by its own source" % (planned[x], versions[x]))
    for x in sorted(plan ^ allowed):
        fail("plan", x, "it is in the build plan and not in the record" if x in plan else "the record has it, and the build plan does not")
    apk, installed = {}, {}
    if tools:
        entry, directory, packages = {}, "", []
        for line in get("apk-installed.txt").splitlines() + [""]:
            key, _, value = line.partition(":")
            if not line:
                installed[entry.get("o")] = (entry.get("V"), entry.get("c"))
                packages += ["%s-%s" % (entry["P"], entry["V"])] if "P" in entry else []
                entry = {}
            entry[key] = value
            directory = value if key == "F" else directory
            if key == "R":
                apk["/%s/%s" % (directory, value)] = "libgcc" if entry.get("o") == "gcc" else entry.get("o")
        for origin in sorted({c.get("in", c["name"]) for c in here if c["source"] == "alpine"}):
            try:
                named = ref.package(origin)
            except ValueError:
                continue  # said already
            if installed.get(origin) != named:
                fail("installed", origin, "the archive names %s at %s, Alpine's database %s" % (*named, " at ".join(installed.get(origin, ("nothing", "all")))))
        if installed.get("gcc", (None,))[0] != versions.get("libgcc"):
            fail("installed", "libgcc", "the archive names %s, Alpine's database %s" % (versions.get("libgcc"), installed.get("gcc", ("nothing",))[0]))
        if sorted(archive.text(PACKAGES).split()) != sorted(packages):
            fail("container", PACKAGES, "it is not the list of what Alpine's database has")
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
                fail("unowned", exe, "nothing owns the linked file %s" % path)
                continue
            kind, thing = who
            if kind == "generated":
                desc = log.get(thing)
                if desc is None:
                    fail("generated", exe, "the generators' log does not say what %s was made from" % path)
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
            marks_of = ["apk:" + c["name"] if s == "apk" else "built:" + c["name"] if s == "built" else s for s in c["shown_by"]]
            own = [s for s in marks_of if s in shown or s in linked or s.startswith("symbol:") and s.split(":", 2)[2] in symbols]
            if exe not in c["inside"]:
                # Libraries, packages and descriptions are asked for below, by what is linked.
                for s in [s for s in own if s.startswith(("object:", "symbol:"))][:1]:
                    fail("linked", c["name"], "%s is linked into %s, and the entry does not name it" % (s, exe))
                continue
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
    """Whether an entry rests on something else than the linker's map of this executable: it is the executable's own code."""
    return all(s.startswith("program:") for s in component["shown_by"]) or MADE_FROM.get(exe) == component["name"]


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
    if evidence and evidence.get("himitsu-bako.map"):
        try:
            members = readers.linked_members(evidence["himitsu-bako.map"].decode("utf-8", "surrogateescape"), record.PROGRAM)
        except ValueError:
            return wrong + ["the linker's map of the program"]
        names = {(readers.library_name(f), readers.object_name(m)) for f, m in members if m}
        if not {("libHSrts", "Hash"), ("libHSbytestring", "fpstring")} <= names or any("mtl" in f for f, _ in members):
            wrong.append("the linker's map of the program")
    return wrong


def load(root, platform):
    archive = Archive(root, platform)
    data = record.read()
    archive.build_scripts, archive.dismissed, archive.reviewed = data["build_scripts"]["files"], data.get("dismissed", []), data["reviewed"]
    archive.rests_on_reading = data["search"]["rests_on_reading"]
    return archive


def read_evidence(directory, archive_file):
    evidence = {}
    for n in os.listdir(directory):
        with open(os.path.join(directory, n), "rb") as f:
            evidence[n] = f.read()
    with open(archive_file, "rb") as f:
        evidence["archive"] = (os.path.basename(archive_file), sources.digest(f.read()))
    return evidence


def judged_by(files, used, what="archive"):
    """Which record a check went by: its checksum, and whether it is the one in the archive, or in the tree when no archive was named
    (files: those of licenses/)."""
    carried = files.get("sources/build-scripts/release/components.toml")
    return {"sha256": sources.digest(used), "compared": "the %s carries none" % what if carried is None else "%sthe one that the %s carries" % ("" if carried == used else "not ", what)}


def summary(platform, level, archive, program, by, found, receipt, search, told):
    """The readable receipt."""
    out = ["Notices of the archive for %s, checked against their sources" % platform, "", "Level: %s" % level, "Archive: %s, sha256 %s" % archive if archive else "Archive: none was named; an unpacked tree was checked"] + ["Program and scripts read from: %s" % program,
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
    ap.add_argument("--archive", help="the packed archive that the tree is from: the tree is compared with it, and the receipt names it")
    ap.add_argument("--program", default=REPOSITORY)
    ap.add_argument("--receipt", help="writes RECEIPT.json and RECEIPT.txt")
    a = ap.parse_args()
    if a.evidence and not a.archive:
        ap.error("--evidence needs --archive")
    for kept in [a.receipt + x for x in (".json", ".txt") if a.receipt]:
        if os.path.exists(kept):
            os.remove(kept)  # an older receipt says nothing about this check
    try:
        archive = load(a.root, a.platform)
        evidence = read_evidence(a.evidence, a.archive) if a.evidence else None
        ref = Reference(os.path.abspath(a.work), archive, a.program)
        found, receipt, search = check(archive, ref, evidence)
        whole_file = None
        if a.archive:
            with open(a.archive, "rb") as f:
                whole_file = os.path.basename(a.archive), sources.digest(f.read())
            found = against(archive.whole, packed(a.archive), whole_file[0]) + found
    except (OSError, ValueError, KeyError) as e:
        print("provenance: %s: %s" % (type(e).__name__, e), file=sys.stderr)
        return 1
    level = "with build evidence" if evidence else "archive only"
    for f in found:
        print("FAIL %s: %s: %s" % f)
    print("provenance: %s, %s: %d components, %d faults" % (a.platform, level, len(receipt), len(found)))
    if a.receipt:
        name, digest = whole_file or (None, None)
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "components.toml"), "rb") as f:
            by = judged_by(archive.files, f.read(), "archive" if whole_file else "tree")
        out = {"platform": a.platform, "level": level, "archive": name, "sha256": digest, "program": sources.digest(archive.executables[record.PROGRAM]), "program read from": a.program, "record": by, "components": receipt, "search": search, "sources": ref.told, "faults": [f._asdict() for f in found]}
        with open(a.receipt + ".json", "w", encoding="utf-8") as f:
            json.dump(out, f, indent=1, ensure_ascii=False)
        with open(a.receipt + ".txt", "w", encoding="utf-8") as f:
            f.write(summary(a.platform, level, whole_file, a.program, by, found, receipt, search, ref.told))
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
