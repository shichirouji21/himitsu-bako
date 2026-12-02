#!/usr/bin/env python3
"""Source-order control for cbits/windows.c (it cannot run on Linux).

For each function that reads or inspects an existing path through links,
the first CreateFileW that may follow a redirect (no
FILE_FLAG_OPEN_REPARSE_POINT on that call) must come after the path was
classified (a call to hb_resolve or open_resolved_attributes). Prints one
line per function and exits 1 on any violation.

    python3 tests/windows/call-order-check.py cbits/windows.c
"""
import re
import sys

FUNCTIONS = ["hb_win_open_read", "hb_win_kind", "hb_win_object_id", "open_resolved_attributes"]


def body(src, name):
    m = re.search(r"^[a-zA-Z_][^\n;]*\b" + name + r"\(([^)]*)\)\s*\{", src, re.M)
    if not m:
        return None
    depth, i = 0, m.end() - 1
    for j in range(i, len(src)):
        if src[j] == "{":
            depth += 1
        elif src[j] == "}":
            depth -= 1
            if depth == 0:
                return src[i:j + 1]
    return None


def calls(text):
    """CreateFileW calls with their argument text, in order."""
    out = []
    for m in re.finditer(r"CreateFileW\(", text):
        depth, j = 1, m.end()
        while depth and j < len(text):
            depth += {"(": 1, ")": -1}.get(text[j], 0)
            j += 1
        out.append((m.start(), text[m.end():j - 1]))
    return out


def main(path):
    src = open(path).read()
    bad = 0
    for name in FUNCTIONS:
        b = body(src, name)
        if b is None:
            print(f"FAIL {name}: not found")
            bad += 1
            continue
        classified = min([b.find(k) for k in ("hb_resolve(", "open_resolved_attributes(") if b.find(k) >= 0] or [len(b)])
        problems = []
        for pos, args in calls(b):
            follows = "FILE_FLAG_OPEN_REPARSE_POINT" not in args or "?" in args.split("FILE_FLAG_OPEN_REPARSE_POINT")[0][-40:]
            if follows and pos < classified:
                problems.append(f"CreateFileW that may follow a redirect before classification: {' '.join(args.split())[:90]}")
            if "GENERIC_READ" in args and pos < classified:
                problems.append("data open before classification")
        print(("FAIL " if problems else "PASS ") + name + (": " + "; ".join(problems) if problems else ""))
        bad += bool(problems)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "cbits/windows.c"))
