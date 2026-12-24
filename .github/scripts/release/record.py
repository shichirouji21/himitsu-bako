"""Reads components.toml, the record of whose code is inside the executables, and checks its form.

  python3 record.py                   # the form alone; exit status 1 and one line for each fault
  python3 record.py PLATFORM          # the entries that apply to macos_arm64, linux_arm64 or linux_x64
  python3 record.py alpine PLATFORM   # the Alpine packages among them whose source is collected
  python3 record.py scripts           # the scripts that every archive carries
  python3 record.py objects           # library and object of what a library of these tools did not make from a file of that name

What the record means is said at its top. Whether it is true is not checked here."""

import os
import re
import sys
import tomllib

PLATFORMS = ("macos_arm64", "linux_arm64", "linux_x64")
PROGRAM = "himitsu-bako"
UPSTREAM = ("age", "age-keygen", "fzf")
LINUX_TOOLS = ("wl-copy", "wl-paste", "xclip")
NEEDED = ("name", "version", "inside", "platforms", "shown_by", "source", "text", "licence", "place", "asks")
OPTIONAL = ("in", "elsewhere", "extract", "said_by", "notice", "why")
ASKS = {"notice", "source", "relink", "nothing"}
# The words of NOTICE.md and of the head of an extract. notices.py fills them in; provenance.py fills them in with what it
# found itself and compares the whole.
NOTICE = """# Third-party software in himitsu-bako %(version)s (%(platform)s)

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

%(sentences)s| Component | Version | Licence | Origin | Licence text |
| --- | --- | --- | --- | --- |
%(rows)s
## Linking the program with another GMP

The himitsu-bako program links GMP statically (%(gmp_licence)s). It can be rebuilt and relinked with a modified GMP. In this
archive are:

- the source of the GMP that was used: `licenses/sources/gmp/`
- the program's own source (%(program_licence)s): `licenses/sources/himitsu-bako/`
- the scripts that built this archive, `package-release-asset.sh` first: `licenses/sources/build-scripts/`

The last two are also in https://github.com/shichirouji21/himitsu-bako, at the two commits that `licenses/BUILD-INFO.txt` names.
What else is needed is not in the archive:

- the compiler, GHC %(ghc)s: %(compiler)s
- its build tool, cabal-install %(cabal)s: %(build_tool)s%(container)s
"""
CONTAINER = "- on Linux the container in which the archive was built: %s"
EXTRACT = """Notices in the source files of %(name)s

An extract by search, made when the archive was built: the lines that name a holder in the comments of the files,
each with a file that has it, and the terms that follow them there. Tests, manuals and build systems are left out.
Some of the files are compiled for other systems only. It does not claim to be complete. The authority is the
source itself: %(authority)s."""
NO_HOLDER = "No such line was found."
# How each kind of evidence is written: its number of parts after the kind.
EVIDENCE = {"library": 1, "object": 2, "symbol": 2, "module": 0, "toolchain": 0, "project": 0, "file": 1, "package": 1,
            "apk": 0, "built": 0, "description": 1, "program": 1}
AUTHENTICATED_BY = ("pin", "recorded", "recipe", "sha256")


def expand(data):
    """The entries with what their family gives them, and {name} and {version} filled in."""
    out = []
    for entry in data.get("component", []):
        c = dict(data.get("family", {}).get(entry.get("family"), {}), **{k: v for k, v in entry.items() if k != "family"})
        if "family" in entry and entry["family"] not in data.get("family", {}):
            c["family"] = entry["family"]  # reported by faults() as an unknown key
        names = {"name": c.get("name", ""), "version": c.get("version", "")}
        c["shown_by"] = [s.format(**names) for s in c.get("shown_by", [])]
        # The version stays open where the archive says it.
        c["place"] = c.get("place", "").replace("{name}", names["name"])
        if names["version"] not in ("recorded", "installed"):
            c["place"] = c["place"].replace("{version}", names["version"])
        out.append(c)
    return out


def platforms(component):
    return PLATFORMS if component["platforms"] == "all" else tuple(component["platforms"])


def faults(data):
    """What is wrong with the record's form, as a list of sentences."""
    found = []
    sources = data.get("source", {})
    for name, s in sorted(sources.items()):
        ways = [w for w in AUTHENTICATED_BY if w in s]
        if len(ways) != 1:
            found.append("source %s: exactly one of %s says how it is authenticated" % (name, ", ".join(AUTHENTICATED_BY)))
        if "sha256" in s and not (re.fullmatch(r"[0-9a-f]{64}", s["sha256"]) and s.get("url")):
            found.append("source %s: a checksum of 64 digits and an address belong together" % name)
        if not s.get("what"):
            found.append("source %s: it does not say what it is" % name)
    seen, used = {}, set()
    entries = expand(data)
    if not entries:
        found.append("the record has no entry")
    for c in entries:
        who = "%s %s" % (c.get("name", "an entry without a name"), c.get("version", ""))
        missing = [k for k in NEEDED if k not in c or c[k] == ""]
        unknown = sorted(set(c) - set(NEEDED) - set(OPTIONAL))
        found += ["%s: %s is missing" % (who, k) for k in missing] + ["%s: %s is not a field" % (who, k) for k in unknown]
        if missing:
            continue
        here = () if c["platforms"] != "all" and not set(c["platforms"]) <= set(PLATFORMS) else platforms(c)
        if c["platforms"] != "all" and not set(c["platforms"]) <= set(PLATFORMS):
            found.append("%s: a platform that is none" % who)
        linked = bool(here)
        if not c["inside"] or not set(c["inside"]) <= {PROGRAM, *UPSTREAM, *LINUX_TOOLS}:
            found.append("%s: an executable that is none" % who)
        elif set(c["inside"]) & set(LINUX_TOOLS) and "macos_arm64" in here:
            found.append("%s: %s are not on macOS" % (who, ", ".join(LINUX_TOOLS)))
        for s in c["shown_by"]:
            kind, *parts = s.split(":")
            if EVIDENCE.get(kind) != len(parts) or not all(parts):
                found.append("%s: %r is no evidence" % (who, s))
        if not c["shown_by"]:
            found.append("%s: nothing shows it" % who)
        if linked and not c["text"]:
            found.append("%s: it is inside and has no text" % who)
        if not set(c["asks"].split()) <= ASKS or not c["asks"].split():
            found.append("%s: %r is not something a licence asks for" % (who, c["asks"]))
        for t in c["text"]:
            first, sep, rest = t.partition(":")
            if sep and first in sources:
                used.add(first)
        for name in [s for s in (c["source"] if isinstance(c["source"], list) else [c["source"]]) if s != "own"]:
            used.add(name)
            if name not in sources:
                found.append("%s: the source %s is not in the record" % (who, name))
        if not (linked or c.get("why")):
            found.append("%s: it is nowhere inside, and no reason is given for the entry" % who)
        # One notice for each executable, platform and place.
        for key in {(e, p, c["place"], c["name"]) for e in c["inside"] for p in here}:
            if key in seen:
                found.append("%s: a second entry for %s on %s at %s" % (who, key[0], key[1], key[2]))
            seen[key] = who
        for item in c.get("said_by", []):
            if not re.fullmatch(r"[^:~]+:[^~]+(~.+)?", item):
                found.append("%s: %r does not say which file of which source" % (who, item))
    found += ["source %s: nothing uses it" % name for name in sorted(set(sources) - used)]
    for d in data.get("dismissed", []):
        if sorted(d) != ["file", "in", "why", "words"] or not all(d.values()):
            found.append("a dismissal without one of in, file, words and why: %r" % d)
    for x in data.get("excluded", []):
        if not (x.get("name") and x.get("why")):
            found.append("something is left out without a name or a reason: %r" % x.get("name"))
    return found


def read(path=os.path.join(os.path.dirname(os.path.abspath(__file__)), "components.toml")):
    with open(path, "rb") as f:
        return tomllib.load(f)


def load():
    """The record as (sources, entries, excluded). Raises ValueError when its form is wrong."""
    data = read()
    found = faults(data)
    if found:
        raise ValueError("components.toml: %s" % "; ".join(found))
    return data["source"], expand(data), data.get("excluded", [])


def main():
    try:
        sources, entries, excluded = load()
    except (OSError, ValueError) as e:
        print("record: %s" % e, file=sys.stderr)
        return 1
    asked = sys.argv[1:]
    if asked == ["scripts"]:
        print("\n".join(read()["build_scripts"]["files"]))
        return 0
    if asked == ["objects"]:
        own = [(lib, o) for lib, objects in read()["own_objects"].items() for o in objects]
        for lib, o in own + [tuple(s.split(":")[1:]) for c in entries if set(c["inside"]) <= set(LINUX_TOOLS) for s in c["shown_by"] if s.startswith("object:")]:
            print("%s\t%s" % (lib, o))
        return 0
    if len(asked) == 2 and asked[0] == "alpine" and asked[1] in PLATFORMS:
        print("\n".join(c["name"] for c in entries if c["source"] == "alpine" and "in" not in c and asked[1] in platforms(c)))
        return 0
    if asked:
        if asked[0] not in PLATFORMS or len(asked) > 1:
            print("record: %s?" % " ".join(asked), file=sys.stderr)
            return 1
        for c in entries:
            if asked[0] in platforms(c):
                print("\t".join((c["name"], c["version"], c["licence"], ",".join(c["inside"]), str(c["source"]), c["place"])))
        return 0
    print("record: %d entries, %d sources, %d left out" % (len(entries), len(sources), len(excluded)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
