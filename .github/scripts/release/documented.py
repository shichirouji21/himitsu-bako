"""Prints the shell commands that a document gives under one heading, to run them as a reader would.

  python3 documented.py DOCUMENT.md "### Heading" [--repo OWNER/NAME]

Every bash block of the section, in order. --repo puts another repository in the place of the real one
(a rehearsal); nothing else is changed. A section without such a block is an error.
"""

import argparse
import re
import sys

REAL = "shichirouji21/himitsu-bako"


def commands(text, heading):
    lines = text.splitlines()
    if lines.count(heading) != 1:
        raise ValueError("%d headings %r" % (lines.count(heading), heading))
    level = len(heading) - len(heading.lstrip("#"))
    section, fenced = [], False
    for line in lines[lines.index(heading) + 1:]:
        if not fenced and re.match(r"#{1,%d} " % level, line):
            break
        fenced ^= line.startswith("```")
        section.append(line)
    blocks = re.findall(r"^```bash\n(.*?)^```$", "\n".join(section) + "\n", re.M | re.S)
    if not blocks:
        raise ValueError("no commands under %r" % heading)
    return blocks


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("document")
    ap.add_argument("heading")
    ap.add_argument("--repo", default=REAL)
    a = ap.parse_args()
    with open(a.document, encoding="utf-8") as f:
        blocks = commands(f.read(), a.heading)
    sys.stdout.write("".join(blocks).replace(REAL, a.repo))


if __name__ == "__main__":
    main()
