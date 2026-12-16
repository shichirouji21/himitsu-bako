"""The contract's labels, and what the repository's text may lean on.

  python3 -I -B test/contract/check.py              # the tracked files (every file when there is no Git)
  python3 -I -B test/contract/check.py --rev REV    # the tree at REV
  python3 -I -B test/contract/check.py --control REV  # both rules must be red at REV
  python3 -I -B test/contract/check.py --plants     # each rule fails on a planted case and passes its neighbour

1. Labels. Every contract label a file cites (C1, D18, CL4, INV-07, SAFE-9, ...)
   is defined in docs/contract.md by a line "- **LABEL** ...".
2. Self-contained text. No file leans on the development process that produced
   it: messages and their items, checkpoints, rulings, a plan and its sections,
   questions, headlines, notes, machines. Where a reason is needed, the text
   states the reason.

Run from the repository root.
"""

import argparse
import os
import re
import subprocess
import sys

CONTRACT = "docs/contract.md"
SELF = "test/contract/check.py"
SKIP_FILES = {SELF, "flake.lock"}
SKIP_DIRS = {".git", "dist-newstyle", "__pycache__"}

# Contract families; E and the single letters take one or two digits (a linter code such as E402 is not one).
LABEL = re.compile(r"(?<![\w])(CL\d+|INV-\d+|SAFE-\d+|[ACDEPRW]\d{1,2})(?![\w])")
DEFINITION = re.compile(r"^- \*\*(CL\d+|INV-\d+|SAFE-\d+|[ACDEPRW]\d+)\*\*", re.M)
# A cited range ("D1-D18", "INV-01–INV-08", "CL1-CL8"): every label inside it counts as cited.
RANGE = re.compile(r"(?<![\w])(CL|INV-|SAFE-|[ACDEPRW])(\d{1,2})\s*[-–]\s*(?:\1)?(\d{1,2})(?![\w])")

PROCESS = [
    ("message or role", r"\b(?:Lead|Operator|Advisor|Engineer)\b|(?<![\w&/#])#\d{2,3}\b"),
    ("checkpoint", r"\bcp-(?:baseline|store|cleaner)\b|\bcheckpoint\b"),
    ("ruling", r"\b[Rr]ulings?\b|\bhold #"),
    ("review item", r"\b(?:PD|ST|EV)-\d+\b|\bV-\d+\b|\bS-1\b|\bL-4\b|\bK-\d\b"),
    ("plan", r"\b[Pp]lan section\b|\b[Pp]lan \d|\bthe plan\b|\bplan's\b|\b[Aa]pproved plan\b|\bsection \d|§"
             r"|\b[Dd]ecision \d|\brows? [CD]\d"),
    ("question or headline", r"(?<![\w-])(?:Q\d+|H[1-7]|N[1-9])\b|\b(?:hb)?q\d+[-_]"),
    ("notes, machine or history", r"\bdesign note\b|cleaner-design|\bvenue\b|\bused to be called\b"),
]


def git(*args) -> bytes:
    return subprocess.run(["git"] + list(args), check=True, stdout=subprocess.PIPE).stdout


def files(rev):
    """(path, text) of every text file of the tree."""
    if rev is not None:
        for n in filter(None, git("ls-tree", "-r", "-z", "--name-only", rev).split(b"\0")):
            yield n.decode(), git("show", "%s:%s" % (rev, n.decode()))
        return
    if os.path.isdir(".git") or os.path.isfile(".git"):
        names = [n.decode() for n in filter(None, git("ls-files", "-z").split(b"\0"))]
    else:
        names = []
        for root, dirs, fs in os.walk("."):
            dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.startswith("result"))
            names += [os.path.relpath(os.path.join(root, f)) for f in sorted(fs)]
    for n in names:
        try:
            with open(n, "rb") as f:
                yield n, f.read()
        except (IsADirectoryError, FileNotFoundError):
            continue


def text_files(rev):
    for path, data in files(rev):
        if path in SKIP_FILES or b"\0" in data:
            continue
        yield path, data.decode("utf-8", "replace")


def defined(contract_text):
    return set(DEFINITION.findall(contract_text))


def cited_in(line):
    """The labels a line cites: each one written, and each one inside a written range."""
    labs = LABEL.findall(line)
    for fam, a, b in RANGE.findall(line):
        lo, hi = int(a), int(b)
        if lo < hi <= lo + 40:
            labs += [("INV-%02d" % n) if fam == "INV-" else "%s%d" % (fam, n) for n in range(lo, hi + 1)]
    return labs


def undefined_labels(path, text, known):
    """(path, line number, label) for each citation of a label not in known."""
    out = []
    for no, line in enumerate(text.splitlines(), 1):
        for lab in dict.fromkeys(cited_in(line)):
            if lab not in known:
                out.append((path, no, lab))
    return out


def process_refs(path, text):
    """(path, line number, class, matched text)."""
    out = []
    for no, line in enumerate(text.splitlines(), 1):
        for cls, rx in PROCESS:
            m = re.search(rx, line)
            if m:
                out.append((path, no, cls, m.group(0)))
    return out


def scan(rev):
    tree = dict(text_files(rev))
    known = defined(tree.get(CONTRACT, ""))
    bad_labels, refs, cited = [], [], set()
    for path, text in sorted(tree.items()):
        bad_labels += undefined_labels(path, text, known)
        refs += process_refs(path, text)
        cited |= {lab for line in text.splitlines() for lab in cited_in(line)}
    return known, cited, bad_labels, refs


def plants():
    known = {"C14", "D18", "CL4", "INV-07", "SAFE-9"}
    cases = [
        ("an undefined label is red", undefined_labels("x.hs", "-- the rule of C15 holds", known), True),
        ("an undefined label at a range's end is red", undefined_labels("x.hs", "-- (C14-C15)", known), True),
        ("an undefined label inside a range is red", undefined_labels("x.md", "D1–D18", known | {"D1"}), True),
        ("a range of defined labels passes", undefined_labels("x.md", "INV-06–INV-07, D17-D18",
                                                              known | {"INV-06", "D17"}), False),
        ("defined labels pass", undefined_labels("x.hs", "-- C14, D18, CL4, INV-07, SAFE-9; +RTS -N2", known), False),
        ("a message number is red", process_refs("x.py", "# as Lead #30 said"), True),
        ("a checkpoint is red", process_refs("x.py", "# added at cp-store"), True),
        ("a ruling is red", process_refs("x.py", "# ruling (e)"), True),
        ("a review item is red", process_refs("x.py", "# PD-4"), True),
        ("a plan section is red", process_refs("x.py", "# plan section 8"), True),
        ("a plan number is red", process_refs("x.md", "(plan 5.1)"), True),
        ("a question is red", process_refs("x.sh", "# Q10: what wl-copy writes"), True),
        ("a question's name is red", process_refs("x.py", 'scenario("q9-real-fzf-reveal")'), True),
        ("a role is red", process_refs("x.md", "as the Operator accepted"), True),
        ("the approved plan is red", process_refs("x.md", "as the approved plan says"), True),
        ("a plan row is red", process_refs("x.md", "(row D18)"), True),
        ("a former name is red", process_refs("x.py", "(what used to be called t0)"), True),
        ("ordinary text passes", process_refs("x.hs", "-- the duplicate rule of C8; +RTS -N2 -RTS; #!/bin/sh"), False),
    ]
    fail = 0
    for name, hits, red in cases:
        ok = bool(hits) == red
        print("%-4s plant: %s" % ("ok" if ok else "FAIL", name))
        fail += 0 if ok else 1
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
        known, cited, bad_labels, refs = scan(a.control)
        fail = 0
        for name, n in (("labels cited and not defined", len(bad_labels)), ("process references", len(refs))):
            print("%-4s control at %s: %s: %d" % ("ok" if n else "FAIL", a.control, name, n))
            fail += 0 if n else 1
        return 1 if fail else 0

    known, cited, bad_labels, refs = scan(a.rev)
    for path, no, lab in bad_labels:
        print("FAIL %s:%d: label %s is cited and not defined in %s" % (path, no, lab, CONTRACT))
    for path, no, cls, m in refs:
        print("FAIL %s:%d: %s: %r" % (path, no, cls, m))
    print("contract: %d labels defined, %d cited; %d undefined citations, %d process references"
          % (len(known), len(cited), len(bad_labels), len(refs)))
    return 1 if bad_labels or refs or not known else 0


if __name__ == "__main__":
    sys.exit(main())
