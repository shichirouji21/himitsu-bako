"""E11: removals and vocabulary (docs/contract.md).

  python3 -I -B test/e11/check.py [--rev REV]     # the tree at REV (default: the index's HEAD files)
  python3 -I -B test/e11/check.py --control BASE  # each class, and each README line BASE has, is red there
  python3 -I -B test/e11/check.py --plants        # a Go build instruction in src or tests stays red

No tracked *.go, go.mod or go.sum. Every tracked file is searched for each
vocabulary class; an occurrence passes only where an entry below permits it,
with its reason, and an entry that permits nothing fails the run (so the list
stays exact). Run from the repository root.
"""

import argparse
import re
import subprocess
import sys

CLASSES = {
    "windows": r"Windows|powershell|PowerShell|clip\.exe|\.exe\b|winget|AppData|os\(windows\)|mingw32",
    "arch": r"\bAUR\b|Arch Linux|\bparu\b|\byay\b",
    "go": (r"\bGo\b|\bgo (?:build|install|run|test|mod|env|vet|get)\b|golang|GOBIN|GOPATH|gopls|filippo\.io"
           r"|buildGoModule|vendorHash|not required at runtime"),
    "platforms": r"platforms\.unix",
}

# A line that names a behaviour of Go's library which 1.1.0 had and 2.0.0 reproduces ("as Go renders it",
# "Go's strings.TrimSpace", "forms Go rejects"), and carries no Go command or toolchain word.
GO_BEHAVIOUR = (r"^(?!.*\bgo (?:build|install|run|test|mod|env|vet|get)\b)"
                r"(?!.*(?:golang|GOBIN|GOPATH|gopls|filippo\.io|buildGoModule|vendorHash))"
                r".*(?:\bGo(?:'s\b|:| (?:renders|writes|reads|names|keeps|rejects|%q)\b)|\bfor Go\b)")

# A line with no Go command or toolchain word.
NO_GO_TOOLING = (r"^(?!.*\bgo (?:build|install|run|test|mod|env|vet|get)\b)"
                 r"(?!.*(?:golang|GOBIN|GOPATH|gopls|filippo\.io|buildGoModule|vendorHash|not required at runtime))")

# (path regex, classes, line regex or None, reason)
PERMITTED = [
    (r"CHANGELOG\.md", {"windows", "go"}, r"^\* (Remove the old|Encrypt secrets with `filippo\.io/age`|Cross-platform clipboard support)",
     "historical entries of 1.0.0 and 1.1.0"),
    (r"CHANGELOG\.md", {"windows"}, r"^\* Platforms: macOS and Linux\. Windows is no longer supported",
     "the 2.0.0 note: Windows discontinued"),
    (r"nix/baseline\.nix", {"go"}, None, "the pinned baseline 1.1.0 (built from Go at 46ffcb6)"),
    (r"docs/contract\.md", {"go"}, NO_GO_TOOLING + r".*\bGo\b",
     "the contract states 1.1.0's behaviour, Go's library behaviour among it, and what E9 and E11 exclude"),
    (r"docs/contract\.md", {"windows"}, r"^- \*\*(D2|E11)\*\*", "D2 (Windows removed) and E11's own statement"),
    (r"docs/maintainer\.md", {"go"}, r"Go (modules|toolchain)",
     "how the comparison builds the pinned baseline"),
    (r"src/HimitsuBako/.*\.hs", {"go"}, GO_BEHAVIOUR,
     "comments naming the Go library behaviour of 1.1.0 that the port reproduces (TrimSpace, flag, %q, ...)"),
    (r"src/HimitsuBako/(Core/Args|Shell/Files)\.hs", {"go"}, r"^-- Copyright \(c\) 2009 The Go Authors\. All rights reserved\.$",
     "the holder's line in the notice of two modules with functions derived from the standard library"),
    (r"\.github/scripts/release/sources\.py", {"go"}, r'^MODULE_PROXY = "https://proxy\.golang\.org"$',
     "the address from which the check of the notices fetches the archives of the upstream executables' modules"),
    (r"tests/Unit\.hs", {"go"}, GO_BEHAVIOUR, "unit tests of that reproduced behaviour, named after it"),
    (r"test/harness/.*", {"go", "windows"}, None,
     "the comparison harness and its evidence, describing the pinned baseline (D2's removed Windows paths among it)"),
    (r"test/e9/run\.sh", {"go"}, None, "E9 checks that no Go is in the closure"),
    (r"test/e11/check\.py", {"windows", "arch", "go", "platforms"}, None, "this check's own vocabulary"),
    (r"test/mutants/.*\.patch", {"go"}, None, "context lines of product comments (above)"),
]


def git(*args) -> bytes:
    return subprocess.run(["git"] + list(args), check=True, stdout=subprocess.PIPE).stdout


def files_at(rev):
    if rev is None:
        names = git("ls-files", "-z").split(b"\0")
        for n in filter(None, names):
            try:
                with open(n, "rb") as f:
                    yield n.decode(), f.read()
            except (IsADirectoryError, FileNotFoundError):
                continue
    else:
        for n in filter(None, git("ls-tree", "-r", "-z", "--name-only", rev).split(b"\0")):
            yield n.decode(), git("show", "%s:%s" % (rev, n.decode()))


def scan(rev):
    """(path, line number, class, line) for every occurrence."""
    hits = []
    for path, data in files_at(rev):
        text = data.decode("utf-8", "replace")
        for no, line in enumerate(text.splitlines(), 1):
            for cls, rx in CLASSES.items():
                if re.search(rx, line):
                    hits.append((path, no, cls, line))
    return hits


def permitted(hit):
    path, _, cls, line = hit
    for k, (prx, classes, lrx, _) in enumerate(PERMITTED):
        if re.fullmatch(prx, path) and cls in classes and (lrx is None or re.search(lrx, line)):
            return k
    return None


def plants():
    """A Go build instruction in the product's sources or tests stays red; a named behaviour passes."""
    cases = [
        ("src/HimitsuBako/Core/X.hs", "-- build it with: go build ./...", False),
        ("src/HimitsuBako/Core/X.hs", "-- Build with Go 1.22 or later", False),
        ("tests/Unit.hs", '    , testCase "golang flag forms" $ do', False),
        ("src/HimitsuBako/Core/X.hs", "-- | An OS error as Go renders it: \"op path: cause\".", True),
        ("tests/Unit.hs", '    , testCase "forms Go rejects" $ do', True),
        ("src/HimitsuBako/Core/Args.hs", "-- Copyright (c) 2009 The Go Authors. All rights reserved.", True),
        ("src/HimitsuBako/Core/X.hs", "-- Copyright (c) 2009 The Go Authors. All rights reserved.", False),
        (".github/scripts/release/sources.py", 'TOOL = "https://proxy.golang.org/tool"', False),
    ]
    fail = 0
    for path, line, ok in cases:
        hits = [(path, 1, cls, line) for cls, rx in CLASSES.items() if re.search(rx, line)]
        passes = bool(hits) and all(permitted(h) is not None for h in hits)
        good = passes == ok
        print("%-4s plant: %s %s: %s" % ("ok" if good else "FAIL", path, "passes" if ok else "is red", line.strip()))
        fail += 0 if good else 1
    print("plants: %d cases, %d failures" % (len(cases), fail))
    return 1 if fail else 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rev")
    ap.add_argument("--control")
    ap.add_argument("--plants", action="store_true")
    a = ap.parse_args()
    if a.plants:
        return plants()
    if a.control:
        hits = scan(a.control)
        bad = [h for h in hits if permitted(h) is None]
        fail = 0
        for cls in CLASSES:
            n = len([h for h in bad if h[2] == cls])
            ok = n > 0 or cls == "platforms" and not any(h[2] == cls for h in hits)
            print("%-4s control: class %-9s red on the base tree: %d occurrences%s" % (
                "ok" if n > 0 else "FAIL", cls, n, "" if n else " (none to find)"))
            fail += 0 if n > 0 else (0 if cls == "platforms" else 1)
        readme = [h for h in hits if h[0] == "README.md"]
        for h in readme:
            red = permitted(h) is None
            print("%-4s control: README.md:%d (%s) red: %s" % ("ok" if red else "FAIL", h[1], h[2], h[3].strip()[:70]))
            fail += 0 if red else 1
        print("control: %d README lines, %d failures" % (len(readme), fail))
        return 1 if fail else 0

    fail = 0
    go_files = [p for p, _ in files_at(a.rev) if p.endswith(".go") or p in ("go.mod", "go.sum")]
    for p in go_files:
        print("FAIL tracked Go file: %s" % p)
    fail += len(go_files)
    used = set()
    for h in scan(a.rev):
        k = permitted(h)
        if k is None:
            print("FAIL %s:%d [%s] %s" % (h[0], h[1], h[2], h[3].strip()[:100]))
            fail += 1
        else:
            used.add(k)
    for k, (prx, classes, lrx, reason) in enumerate(PERMITTED):
        print("%-4s permitted %-28s %s: %s" % ("ok" if k in used else "FAIL", prx, sorted(classes), reason))
        fail += 0 if k in used else 1
    print("E11: %d tracked Go files, %d failures" % (len(go_files), fail))
    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main())
