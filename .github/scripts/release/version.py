"""Whether a tree declares one version, everywhere.

  python3 version.py [TREE]      # a checkout; the one this file is in by default

The Cabal file has the version. Every other declaration is listed in DECLARED and must be there and say the same, the
documented commands among them. The version before it, which is the next heading of the changelog, may stand only
where HISTORY says that it is meant: anywhere else it is a declaration that was forgotten, wherever it is. A line of
either list that fits nothing any more is a fault too, so the lists stay exact."""

import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import documented  # noqa: E402

V = r"(\d+\.\d+\.\d+)"
# (file, what stands around the version, how often)
DECLARED = [
    ("himitsu-bako.cabal", r"^version: +%s$", 1),
    ("nix/package.nix", r'^ +version = "%s";$', 2),
    ("nix/package.nix", r'^pkgs\.runCommand "himitsu-bako-%s"$', 1),
    ("src/HimitsuBako/Core/Error.hs", r'^versionLine = BC\.pack "himitsu-bako %s\\n"$', 1),
    ("tests/Unit.hs", r'versionLine @\?= b "himitsu-bako %s\\n"$', 1),
    ("test/harness/hbh/expect.py", r'"port": b"himitsu-bako %s\\n"', 1),
    ("test/harness/hbh/catalogue/portonly.py", r'"port": b"himitsu-bako %s\\n"', 1),
    ("test/harness/allowances.json", r'"why": "version %s"', 1),
    ("test/harness/allowances.json", r'"to": "himitsu-bako %s\\n"', 1),
    ("test/class-i/packaging.sh", r"himitsu-bako %s\"", 2),
    ("test/smoke/check.py", r"OK: testing himitsu-bako %s", 1),
    ("docs/smoke-checklist.md", r"himitsu-bako %s'", 3),
    ("docs/smoke-checklist.md", r"Expected: `OK: testing himitsu-bako %s`", 1),
    ("docs/smoke-checklist.md", r"the binary under test is not %s$", 1),
    ("docs/contract.md", r"^- \*\*D10\*\* Version `%s` in ", 1),
    ("README.md", r"img\.shields\.io/badge/version-%s-blue", 1),
    ("docs/installation.md", r"^mise use -g github:shichirouji21/himitsu-bako@%s$", 1),
    ("docs/installation.md", r"^version=%s$", 1),
    ("docs/installation.md", r"^ln -sf ~/\.local/opt/himitsu-bako-%s/bin/himitsu-bako ", 1),
]
# version -> (file, a part of the line, why it stays)
HISTORY = {
    "2.0.2": [
        (r"CHANGELOG\.md", r"", "the history of releases"),
        (r"README\.md", r"^Version 2\.0\.2 is the last ", "where macOS on Intel ends"),
        (r"docs/installation\.md", r"\b2\.0\.2\b.*\bIntel\b|\bIntel\b.*\b2\.0\.2\b", "the same, and what to install there"),
        (r"\.github/scripts/release/README\.md", r"2\.0\.2 is the last release with an archive for macOS on Intel", "the same"),
        (r"\.github/scripts/release/release\.py", r'^RETIRED = ', "the sentence of the refusal"),
        (r"\.github/scripts/release/selftest\.py", r"2\.0\.2", "the controls of these checks"),
        (r"\.github/scripts/release/version\.py", r"2\\?\.0\\?\.2", "this list"),
    ],
}


def headings(changelog):
    """The versions of the changelog, the newest first."""
    return re.findall(r"^## %s$" % V, changelog, re.M)


def faults(tree):
    """What is wrong in a tree, {path: text}, as a list of sentences."""
    found = []
    cabal = re.findall(DECLARED[0][1] % V, tree.get("himitsu-bako.cabal", ""), re.M)
    if len(cabal) != 1:
        return ["himitsu-bako.cabal declares %d versions" % len(cabal)]
    version = cabal[0]
    for path, around, times in DECLARED:
        got = re.findall(around % V, tree.get(path, ""), re.M)
        if len(got) != times:
            found.append("%s: %d of %d declarations found (%s)" % (path, len(got), times, around % "VERSION"))
        found += ["%s declares %s, the Cabal file %s" % (path, g, version) for g in got if g != version]
    changelog = tree.get("CHANGELOG.md", "")
    order = headings(changelog)
    if order[:1] != [version]:
        found.append("CHANGELOG.md: the newest version is %s, the Cabal file's %s" % ((order or ["none"])[0], version))
    if not re.match(r"# Changelog\n\n## Unreleased\n", changelog):
        found.append("CHANGELOG.md does not begin with an Unreleased part")
    for name, wanted in (("readme-mise", ["mise use -g github:%s" % documented.REAL]),
                         ("guide-mise", ["mise use -g github:%s" % documented.REAL, "mise use -g github:%s@%s" % (documented.REAL, version)])):
        path, heading = documented.SECTIONS[name]
        try:
            blocks = [b.rstrip("\n") for b in documented.commands(tree.get(path, ""), heading)]
        except ValueError as e:
            blocks = [str(e)]
        if blocks != wanted:
            found.append("%s, %r: the commands are %r, wanted %r" % (path, heading, blocks, wanted))
    if len(order) > 1:
        before, used = order[1], set()
        places = HISTORY.get(before, [(r"CHANGELOG\.md", r"", "the history of releases")])
        for path, text in sorted(tree.items()):
            for no, line in enumerate(text.splitlines(), 1):
                if re.search(r"(?<![\d.])%s(?![\d]|\.\d)" % re.escape(before), line) or re.search(re.escape(re.escape(before)), line):
                    here = [n for n, (p, part, _) in enumerate(places) if re.fullmatch(p, path) and re.search(part, line)]
                    used.update(here)
                    if not here:
                        found.append("%s:%d still says %s: %s" % (path, no, before, line.strip()[:100]))
        found += ["HISTORY: nothing in %s fits any more (%s)" % (places[n][0], places[n][2]) for n in range(len(places)) if n not in used]
    return found


def read(root):
    """The tracked text files of a checkout."""
    names = subprocess.run(["git", "-C", root, "ls-files", "-z"], check=True, stdout=subprocess.PIPE).stdout.decode().split("\0")
    tree = {}
    for name in filter(None, names):
        path = os.path.join(root, name)
        if os.path.isfile(path):
            with open(path, "rb") as f:
                data = f.read()
            if b"\0" not in data:
                tree[name] = data.decode("utf-8", "replace")
    return tree


def main():
    root = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../..")
    tree = read(root)
    found = faults(tree)
    for line in found:
        print("FAIL version: " + line)
    if not found:
        print("version: %s, in %d declarations and the documented commands; no other place names the version before it"
              % (headings(tree["CHANGELOG.md"])[0], sum(n for _, _, n in DECLARED)))
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
