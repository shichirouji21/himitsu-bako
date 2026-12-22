"""Which third-party components are inside each executable of a release archive, and whether every one
of them has its notice, and where needed its source, in the archive.

  python3 components.py observe-map  --executable NAME --map FILE --owners FILE
                                     [--symbol PREFIX COMPONENT VERSION]        >> OBSERVED.tsv
  python3 components.py observe-upstream --executable NAME BINARY               >> OBSERVED.tsv
  python3 components.py check --root ARCHIVE_ROOT --os macos|linux

What is inside comes from the build or the binary, never from a list kept by hand:
- an executable linked here: the linker's map names every archive a member was taken from and every
  object file; --owners says what each path belongs to (written by the build, see build-linux.sh and
  build-haskell.sh), and a path that nothing owns ends the build. --symbol finds a library that has no
  archive of its own, because another one contains it, by the names of its functions;
- a bundled upstream executable (age, age-keygen, fzf): the module list and the toolchain version
  that its compiler wrote into it.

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

def linked_files(text, executable):
    """The archives a member was taken from, and the object files, that the linker map of an
    executable names (GNU ld's or Apple's). Raises ValueError when the text is not such a map, is
    the map of something else (Apple's says of what) or names nothing."""
    found = set()
    if text.startswith("# Path:"):
        if os.path.basename(text.partition("\n")[0]) != executable:
            raise ValueError("not the linker map of %s: %s" % (executable, text.partition("\n")[0]))
        objects = text.partition("# Object files:")[2].partition("# Sections:")[0]
        for line in objects.splitlines():
            # Not the system's shared libraries (.tbd, .dylib): they are not in the executable.
            m = re.match(r"\[\s*\d+\]\s+(/.*?\.(?:a|o))(?:[\[(].*)?$", line)
            if m:
                found.add(m.group(1))
    else:
        head, sep, rest = text.partition("Linker script and memory map")
        if not sep:
            raise ValueError("not a linker map")
        members = head.partition("Archive member included")[2]
        for stop in ("\nDiscarded input sections", "\nMemory Configuration", "\nAs-needed library", "\nAllocating common"):
            members = members.partition(stop)[0]
        found.update(re.findall(r"^(/\S+\.a)\(", members, re.M))
        found.update(re.findall(r"^LOAD (/\S+\.o)$", rest, re.M))
    if not found:
        raise ValueError("the linker map names no file")
    return sorted(found)


def owner_of(path, owners):
    """(component, version) of a linked file: the longest matching prefix in owners, a list of
    (prefix, component, version). A component "-" is the executable's own code."""
    best = max((o for o in owners if path.startswith(o[0])), key=lambda o: len(o[0]), default=None)
    if best is None:
        raise ValueError("nothing owns the linked file %s" % path)
    return best[1], best[2]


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
    p.add_argument("--symbol", nargs=3, action="append", default=[], metavar=("PREFIX", "COMPONENT", "VERSION"))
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
        if a.command == "observe-map":
            with open(a.map, encoding="utf-8", errors="surrogateescape") as f:
                text = f.read()
            linked = [os.path.realpath(p) for p in linked_files(text, a.executable)]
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
