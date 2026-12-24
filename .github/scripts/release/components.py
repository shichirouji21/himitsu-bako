"""Two checks of the components inside a release archive that need no network.

  python3 components.py check --root ARCHIVE_ROOT --platform macos_arm64|linux_arm64|linux_x64
  python3 components.py sources --executable NAME --map FILE --owners FILE --trees FILE --reviewed FILE

check compares an archive with the record (components.toml): every entry for the platform has its line, its text, its extract and,
where its licence asks for it, its source; nothing else has a line; the tables agree with each other. It is a part of the
structure checks (checks.py), also of an installation. Whether a text is the right one is not asked here: provenance.py
compares it with the project's own source.

sources is run by the build of the Linux tools. It ends the build when an object of a library was made from something that the
library's own source does not have, and the record does not say from what."""

import argparse
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import readers  # noqa: E402
import record  # noqa: E402

# The extract of the notices in a project's source files, beside its licence text.
EXTRACT = "NOTICES-IN-SOURCE.txt"


# ---------------------------------------------------------------- calculations

def owner_of(path, owners):
    """The component of a linked file: the longest match in owners, a list of (path, component). A directory, with "/" at its
    end, owns what is below it; a file owns itself. A component "-" is the executable's own code."""
    best = max((o for o in owners if path == o[0] or o[0].endswith("/") and path.startswith(o[0])), key=lambda o: len(o[0]), default=None)
    if best is None:
        raise ValueError("nothing owns the linked file %s" % path)
    return best[1]


def made_elsewhere(members, owners, trees, reviewed):
    """The objects of libraries that were made from something which the library's own source does not have, and
    that no entry explains, as a list of sentences; and every library whose source is not at hand, since its
    objects cannot be looked at. The executable's own code ("-") and the compiler's runtime library are left out.

    members: linked_members(); owners: as in owner_of; trees: component -> {file name: [text of each .c file of
    that name]}; reviewed: {(library, object)}, with the library as
    the name of its archive."""
    found = []
    for path, member in sorted(m for m in members if m[1]):
        component = owner_of(path, owners)
        library, name = os.path.basename(path)[:-len(".a")], readers.object_name(member)
        if component == "-" or component == "libgcc":
            continue
        if component not in trees:
            unseen = "the source of %s is not at hand, so nobody looked at what %s was made from" % (component, library)
            found += [unseen] if unseen not in found else []
            continue
        if (library, name) in reviewed:
            continue
        files = trees[component]
        texts = [t for end in (".c", ".S", ".s") for t in files.get(name + end, ())]
        if not texts:
            found.append("%s of %s has no source file in the source of %s" % (member, library, component))
        for code in sorted({c for t in texts for c in re.findall(r'^\s*#\s*include\s+[<"]([^>"]+\.c)[>"]', t, re.M)}):
            if os.path.basename(code) not in files:
                found.append("%s of %s includes %s, which the source of %s does not have" % (member, library, code, component))
    return found


def problems(entries, inside, notices, texts, sources, extracts):
    """What is wrong with an archive's notices, as a list of sentences.

    entries: the record's for this platform; inside: (executable, component, version) rows; notices: (component, version,
    licence, origin, place) rows; texts: the places that hold a licence text; sources: the components whose source the archive
    holds; extracts: the places whose NOTICES-IN-SOURCE.txt is there."""
    found = []
    have = {(e, c) for e, c, _ in inside}
    for e, c in sorted({(e, c["name"]) for c in entries for e in c["inside"]} ^ have):
        found.append("%s is inside %s by the archive's table and not by the record" % (c, e) if (e, c) in have
                     else "%s is inside %s by the record and not by the archive's table" % (c, e))
    noticed, shown = {(n[0], n[1]) for n in notices}, {(c, v) for _, c, v in inside}
    for c, v in sorted(shown - noticed):
        found.append("%s %s is inside %s and has no notice" % (c, v, ", ".join(sorted({e for e, c2, v2 in inside if (c2, v2) == (c, v)}))))
    for c, v in sorted(noticed - shown):
        found.append("a notice for %s %s, which is in no executable" % (c, v))
    if len(notices) != len(entries):
        found.append("%d lines of notices for %d entries" % (len(notices), len(entries)))
    for c, v, licence, origin, place in notices:
        if not (licence.strip() and origin.strip()):
            found.append("the notice for %s %s lacks a licence name or an origin" % (c, v))
        if place not in texts:
            found.append("no licence text for %s %s at licenses/%s" % (c, v, place))
        if any(e["name"] == c and e.get("extract") for e in entries) and place not in extracts:
            found.append("no %s for %s %s at licenses/%s" % (EXTRACT, c, v, place))
    for e in entries:
        kept = e.get("in", e["name"]) if e["source"] in ("alpine", "wl-clipboard", "gtk") else e["name"]
        if {"source", "relink"} & set(e["asks"].split()) and kept not in sources:
            found.append("%s needs its source in licenses/sources/%s and has none" % (e["name"], kept))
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
    """Whether a file, or a directory with any file, has something in it. The extract of a source's notices lies
    beside the licence text and does not stand for it."""
    if os.path.isfile(place):
        return os.path.getsize(place) > 0
    return any(os.path.getsize(os.path.join(d, n)) > 0 for d, _, names in os.walk(place) for n in names if n != EXTRACT)


def read_archive(root):
    lic = os.path.join(root, "licenses")
    notices = rows(os.path.join(lic, "COMPONENTS.tsv"), 5)
    texts = {n[4] for n in notices if n[4] and holds_text(os.path.join(lic, n[4]))}
    src = os.path.join(lic, "sources")
    sources = {d for d in (os.listdir(src) if os.path.isdir(src) else ()) if holds_text(os.path.join(src, d))}
    extracts = {n[4] for n in notices if n[4] and os.path.isfile(os.path.join(lic, n[4], EXTRACT)) and os.path.getsize(os.path.join(lic, n[4], EXTRACT))}
    return rows(os.path.join(lic, "OBSERVED.tsv"), 3), notices, texts, sources, extracts


def check(root, platform):
    """(problems, number of components) of an unpacked archive or an installation."""
    entries = [c for c in record.load()[1] if platform in record.platforms(c)]
    return problems(entries, *read_archive(root)), len(entries)


def tree(directory):
    """{file name: [text, ...]} of the C and assembly files below a directory."""
    found = {}
    for d, _, names in os.walk(directory):
        for name in names:
            if name.endswith((".c", ".S", ".s")):
                with open(os.path.join(d, name), "rb") as f:
                    found.setdefault(name, []).append(f.read().decode("utf-8", "replace"))
    return found


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="command", required=True)
    p = sub.add_parser("sources")
    for name in ("--executable", "--map", "--owners", "--trees", "--reviewed"):
        p.add_argument(name, required=True)
    p = sub.add_parser("check")
    p.add_argument("--root", required=True)
    p.add_argument("--platform", required=True, choices=record.PLATFORMS)
    a = ap.parse_args()
    try:
        if a.command == "check":
            found = ["FAIL components: " + line for line in check(a.root, a.platform)[0]]
            print("\n".join(found), end="\n" if found else "")
        else:
            with open(a.map, encoding="utf-8", errors="surrogateescape") as f:
                members = {(os.path.realpath(p), m) for p, m in readers.linked_members(f.read(), a.executable) if m}
            owners = [(os.path.realpath(p) + ("/" if p.endswith("/") else ""), c) for p, c in rows(a.owners, 2)]
            found = made_elsewhere(members, owners, {c: tree(d) for c, d in rows(a.trees, 2)}, set(rows(a.reviewed, 2)))
            for line in found:
                print("components: " + line, file=sys.stderr)
    except (OSError, ValueError, IndexError) as e:
        print("components: %s" % e, file=sys.stderr)
        return 1
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
