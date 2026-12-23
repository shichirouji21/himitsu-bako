"""Which third-party components are inside each executable of a release archive, and whether every one
of them has its notice, and where needed its source, in the archive.

  python3 components.py observe-map  --executable NAME --map FILE --owners FILE [--directory DIR]
                                     [--symbol PREFIX COMPONENT VERSION]        >> OBSERVED.tsv
  python3 components.py descriptions --log FILE --build DIR --packages FILE --reviewed FILE --version VERSION
                                                                                >> OWNERS.tsv
  python3 components.py observe-inner --executable NAME --map FILE --reviewed FILE --platform PLATFORM
                                                                                >> OBSERVED.tsv
  python3 components.py observe-upstream --executable NAME BINARY               >> OBSERVED.tsv
  python3 components.py check --root ARCHIVE_ROOT --os macos|linux

What is inside comes from the build or the binary:
- an executable linked here: the linker's map names every archive a member was taken from and every
  object file; --owners says what each path belongs to (written by the build, see build-linux.sh and
  build-haskell.sh), and a path that nothing owns ends the build, also one that the map names relative
  to the directory of the link (--directory). --symbol finds a library that has no archive of its own,
  because another one contains it, by the names of its functions;
- code that wl-clipboard's build generates from protocol descriptions: the build's log names the
  description of each library (`descriptions`), and one that belongs to no package and has no
  reviewed entry ends the build;
- a bundled upstream executable (age, age-keygen, fzf): the module list and the toolchain version
  that its compiler wrote into it.

One kind cannot be seen that way: the work of others that lies inside the source of a library, a
copied file for instance. Reading the sources finds it, and pins.sh lists it (INNER_WORKS) with the object
that brings it in. `observe-inner` compares each entry with what is linked: it takes over the work on a
platform that the entry names, and ends the build when the object is missing there, or is linked on
another platform and the entry does not say why the work is not in it. What the review overlooked is
not detected.

licenses/OBSERVED.tsv holds the result: executable, component, version. licenses/COMPONENTS.tsv holds
the notices: component, version, licence, origin, and where in licenses/ the text is (a file or a directory). `check` requires the
two sets of (component, version) to be equal, an observation for every executable, a text for every
notice, and, for every library inside an executable under a copyleft licence, its source.
"""

import argparse
import os
import re
import sys

PROGRAM = "himitsu-bako"
# Executables under the GPL, linked statically: everything inside them needs its source in the archive.
COPYLEFT = ("wl-copy", "wl-paste", "xclip")
# The one exception: the compiler's runtime library, whose licence has an exception for exactly this use.
RUNTIME_EXCEPTION = ("libgcc",)
# Libraries whose own licence asks for their source, whatever they are linked into.
SOURCE_ALWAYS = ("gmp",)
EXECUTABLES = {
    "macos": (PROGRAM, "age", "age-keygen", "fzf"),
    "linux": (PROGRAM, "age", "age-keygen", "fzf", "wl-copy", "wl-paste", "xclip"),
}


# ---------------------------------------------------------------- calculations

def linked_members(text, executable, removed=True):
    """(file, member) for everything that the linker map of an executable names (GNU ld's or Apple's):
    each archive with the members taken from it, and each other file with the member "" (a thin archive's
    members are such files). Paths are as in the map, relative ones too. Apple's linker can load an object
    and then remove all of it as unused; it counts unless removed is false. Raises ValueError when the text
    is not such a map, is the map of something else (Apple's says of what) or names nothing."""
    found = set()
    if text.startswith("# Path:"):
        if os.path.basename(text.partition("\n")[0]) != executable:
            raise ValueError("not the linker map of %s: %s" % (executable, text.partition("\n")[0]))
        objects = text.partition("# Object files:")[2].partition("# Sections:")[0]
        symbols = text.partition("# Symbols:")[2].partition("# Dead Stripped Symbols:")[0]
        kept = set(re.findall(r"^0x[0-9A-F]+\s+0x[0-9A-F]+\s+\[\s*(\d+)\]", symbols, re.M))
        for line in objects.splitlines():
            m = re.match(r"\[\s*(\d+)\]\s+(\S.*)$", line)
            # Not the system's shared libraries: they are not in the executable.
            if m and m.group(2) != "linker synthesized" and not m.group(2).endswith((".tbd", ".dylib")) \
                    and (removed or m.group(1) in kept):
                a = re.match(r"(.*?\.a)(?:\[\d+\])?\((.*)\)$", m.group(2))
                found.add(a.groups() if a else (m.group(2), ""))
    else:
        head, sep, rest = text.partition("Linker script and memory map")
        if not sep:
            raise ValueError("not a linker map")
        # One entry for each member that was taken, up to an empty line; what follows on the line, or on the
        # next one, indented, is what asked for it. The members of a thin archive are files of their own
        # and named as such. Whatever else is named here counts too.
        members = head.partition("Archive member included")[2].partition("\n")[2].lstrip("\n").partition("\n\n")[0]
        for entry in re.findall(r"^(\S.*?\.a\([^()]*\)|\S+)", members, re.M):
            a = re.match(r"(.*\.a)\((.*)\)$", entry)
            found.add(a.groups() if a else (entry, ""))
        # An archive is loaded before it is known whether a member is taken from it.
        found.update((f, "") for f in re.findall(r"^LOAD (\S.*)$", rest, re.M) if not f.endswith(".a") and f != "linker stubs")
    if not found:
        raise ValueError("the linker map names no file")
    return found


def linked_files(text, executable, directory=None):
    """The archives a member was taken from, and the other files, that the linker map of an executable
    names. A relative path is one below the directory of the link."""
    files = {f for f, _ in linked_members(text, executable)}
    relative = sorted(f for f in files if not f.startswith("/"))
    if relative and not directory:
        raise ValueError("the linker map names %s, relative to a directory that was not given" % relative[0])
    return sorted(f if f.startswith("/") else os.path.join(directory, f) for f in files)


def owner_of(path, owners):
    """(component, version) of a linked file: the longest match in owners, a list of (path, component,
    version). A directory, with "/" at its end, owns what is below it; a file owns itself and, as a thin
    archive, the members in the directory FILE.p. A component "-" is the executable's own code."""
    best = max((o for o in owners if path == o[0] or path.startswith(o[0] if o[0].endswith("/") else o[0] + ".p/")),
               key=lambda o: len(o[0]), default=None)
    if best is None:
        raise ValueError("nothing owns the linked file %s" % path)
    return best[1], best[2]


def description_owners(log, build, packages, reviewed, version):
    """(library, component, version) for each library of code that wayland-scanner generated in a build
    of wl-clipboard, from the build's log. The description belongs to a package of the system
    (packages: path, component, version), or it lies in wl-clipboard's own source and has a reviewed entry
    (reviewed: file name -> component)."""
    owners = {path: (c, v) for path, c, v in packages}
    found = []
    for description, code in sorted(set(re.findall(r"wayland-scanner private-code (\S+) (\S+)", log))):
        name = os.path.basename(description)
        if description.startswith("/"):
            owner = owners.get("/" + description.lstrip("/"))
        else:
            owner = (reviewed[name], version) if name in reviewed else None
        if owner is None:
            raise ValueError("nothing owns the description %s, and it has no reviewed entry" % description)
        library = "lib%s.a" % os.path.basename(code)[:-len(".c")]
        found.append((os.path.join(build, os.path.dirname(code), library),) + owner)
    if not found:
        raise ValueError("the log names no generated code")
    return found


def linked_symbols(text):
    """The part of a linker map that names symbols of what is linked: in GNU ld's the one for which each member
    was taken, in Apple's all that are left."""
    if text.startswith("# Path:"):
        return text.partition("# Symbols:")[2].partition("# Dead Stripped Symbols:")[0]
    return text.partition("Archive member included")[2].partition("\nMemory Configuration")[0]


def inner_works(members, symbols, reviewed, platform):
    """The (component, version) pairs of the reviewed works of others that are linked on this platform.

    members: linked_members(); symbols: linked_symbols(); reviewed: rows of library, objects, platforms,
    other platforms, component, version. An object is named by its file, or as "symbol:PART" by a part of the
    name of its symbols, where several objects have the same file name. The platforms are those where the
    object brings the work in ("all", or "none" for a work that is not linked today); the other platforms
    those where it is linked without the work. Several of a kind are separated by spaces."""
    linked = {(os.path.basename(f), m.partition(".")[0]) for f, m in members}
    found = []
    for library, objects, platforms, others, component, version in reviewed:
        here = [o for o in objects.split() if (o[len("symbol:"):] in symbols if o.startswith("symbol:") else any(
            m == o and re.match(r"libHS%s-\d" % re.escape(library), f) for f, m in linked))]
        if platforms == "all" or platform in platforms.split():
            if not here:
                raise ValueError("%s was reviewed as part of %s on %s, and no such object is linked" % (component, library, platform))
            found.append((component, version))
        elif here and platform not in others.split():
            raise ValueError("%s of %s is linked on %s, and the entry of %s does not name that platform"
                             % (", ".join(here), library, platform, component))
    return found


def uvarint(data, at):
    value = shift = 0
    while True:
        byte = data[at]
        at += 1
        value |= (byte & 0x7F) << shift
        shift += 7
        if byte < 0x80:
            return value, at


def embedded_modules(data):
    """The (component, version) pairs an upstream executable was built from, as its compiler recorded
    them: its modules, named without their host, and the toolchain as "runtime". Raises ValueError
    when there is no readable record, or when two modules would get the same name."""
    magic = bytes.fromhex("ff20476f206275696c64696e663a")  # what marks the record in the file format
    at = data.find(magic)
    while at >= 0 and not (at % 16 == 0 and data[at + 15] & 2):
        at = data.find(magic, at + 1)
    if at < 0:
        raise ValueError("no embedded build information")
    size, at = uvarint(data, at + 32)
    toolchain = data[at:at + size].decode()
    size, at = uvarint(data, at + size)
    record = data[at + 16:at + size - 16].decode()
    found = []
    for line in record.splitlines():
        fields = line.split("\t")
        if fields[0] == "=>":
            raise ValueError("a replaced module: %s" % line)
        if fields[0] == "dep":
            found.append((fields[1].partition("/")[2], fields[2]))
    names = [c for c, _ in found] + ["runtime"]
    if "" in names or len(set(names)) != len(names):
        raise ValueError("module names that are not distinct without their hosts: %s" % ", ".join(sorted(names)))
    if not found or not re.fullmatch(r"[a-z]+\d+(\.\d+)+", toolchain):
        raise ValueError("unreadable build information (toolchain %r, %d modules)" % (toolchain, len(found)))
    return sorted(found) + [("runtime", toolchain.lstrip("abcdefghijklmnopqrstuvwxyz"))]


def problems(executables, observed, notices, texts, sources):
    """What is wrong with an archive's notices, as a list of sentences.

    observed: (executable, component, version) rows; notices: (component, version, licence, origin,
    place) rows; texts: the places that hold a licence text; sources: the components whose
    source the archive holds."""
    found = []
    for exe in executables:
        if not any(row[0] == exe for row in observed):
            found.append("nothing was observed inside %s" % exe)
    for row in observed:
        if row[0] not in executables:
            found.append("an observation of %s, which is not in the archive" % row[0])
    inside = {(c, v) for _, c, v in observed}
    noticed = {(n[0], n[1]) for n in notices}
    for c, v in sorted(inside - noticed):
        where = sorted({e for e, c2, v2 in observed if (c2, v2) == (c, v)})
        found.append("%s %s is inside %s and has no notice" % (c, v, ", ".join(where)))
    for c, v in sorted(noticed - inside):
        found.append("a notice for %s %s, which is in no executable" % (c, v))
    for c, v, licence, origin, place in notices:
        if not (licence.strip() and origin.strip()):
            found.append("the notice for %s %s lacks a licence name or an origin" % (c, v))
        if place not in texts:
            found.append("no licence text for %s %s at licenses/%s" % (c, v, place))
    owed = {c for e, c, _ in observed if (e in COPYLEFT and c not in RUNTIME_EXCEPTION) or c in SOURCE_ALWAYS}
    for c in sorted(owed - set(sources)):
        found.append("%s needs its source in licenses/sources and has none" % c)
    return found


# ---------------------------------------------------------------- actions

def rows(path, width):
    with open(path, encoding="utf-8") as f:
        table = [tuple(line.split("\t")) for line in f.read().splitlines() if line]
    bad = [r for r in table if len(r) != width]
    if bad:
        raise ValueError("%s: %d fields expected: %r" % (path, width, bad[0]))
    return table


def holds_text(place):
    if os.path.isfile(place):
        return os.path.getsize(place) > 0
    return any(os.path.getsize(os.path.join(d, n)) > 0 for d, _, names in os.walk(place) for n in names)


def read_archive(root):
    lic = os.path.join(root, "licenses")
    notices = rows(os.path.join(lic, "COMPONENTS.tsv"), 5)
    texts = {n[4] for n in notices if n[4] and holds_text(os.path.join(lic, n[4]))}
    src = os.path.join(lic, "sources")
    sources = {d for d in (os.listdir(src) if os.path.isdir(src) else ()) if holds_text(os.path.join(src, d))}
    return rows(os.path.join(lic, "OBSERVED.tsv"), 3), notices, texts, sources


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="command", required=True)
    p = sub.add_parser("observe-map")
    p.add_argument("--executable", required=True)
    p.add_argument("--map", required=True)
    p.add_argument("--owners", required=True)
    p.add_argument("--directory")
    p.add_argument("--symbol", nargs=3, action="append", default=[], metavar=("PREFIX", "COMPONENT", "VERSION"))
    p = sub.add_parser("descriptions")
    for name in ("--log", "--build", "--packages", "--reviewed", "--version"):
        p.add_argument(name, required=True)
    p = sub.add_parser("observe-inner")
    for name in ("--executable", "--map", "--reviewed", "--platform"):
        p.add_argument(name, required=True)
    p = sub.add_parser("observe-upstream")
    p.add_argument("--executable", required=True)
    p.add_argument("binary")
    p = sub.add_parser("check")
    p.add_argument("--root", required=True)
    p.add_argument("--os", required=True, choices=sorted(EXECUTABLES))
    a = ap.parse_args()
    try:
        if a.command == "check":
            found = problems(EXECUTABLES[a.os], *read_archive(a.root))
            for line in found:
                print("FAIL components: " + line)
            return 1 if found else 0
        if a.command == "descriptions":
            with open(a.log, encoding="utf-8", errors="surrogateescape") as f:
                log = f.read()
            for row in description_owners(log, a.build, rows(a.packages, 3), {r[0]: r[1] for r in rows(a.reviewed, 2)}, a.version):
                print("%s\t%s\t%s" % row)
            return 0
        if a.command in ("observe-map", "observe-inner"):
            with open(a.map, encoding="utf-8", errors="surrogateescape") as f:
                text = f.read()
        if a.command == "observe-inner":
            pairs = sorted(inner_works(linked_members(text, a.executable, removed=False), linked_symbols(text),
                                       rows(a.reviewed, 6), a.platform))
        elif a.command == "observe-map":
            linked = [os.path.realpath(p) for p in linked_files(text, a.executable, a.directory)]
            owners = [(os.path.realpath(p) + ("/" if p.endswith("/") else ""), c, v) for p, c, v in rows(a.owners, 3)]
            pairs = {owner_of(p, owners) for p in linked}
            pairs |= {(c, v) for prefix, c, v in a.symbol if re.search(r"\s" + re.escape(prefix), text)}
            pairs = sorted(x for x in pairs if x[0] != "-")
        else:
            with open(a.binary, "rb") as f:
                pairs = embedded_modules(f.read())
    except (OSError, ValueError, IndexError) as e:
        print("components: %s" % e, file=sys.stderr)
        return 1
    for component, version in pairs:
        print("%s\t%s\t%s" % (a.executable, component, version))
    return 0


if __name__ == "__main__":
    sys.exit(main())
