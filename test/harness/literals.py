"""C3 coverage of the baseline's own messages: every text its source authors.

  python3 -I -B literals.py --source <baseline>/main.go --report R.json [--report R2.json ...]
                            [--class-s-only]

Every string literal that main.go can print (errors.New, fmt.Errorf, the
Fprint* calls on stderr, Printf, and the prompts) must appear in the stdout or
stderr of at least one baseline observation in the given harness reports, or
be listed below as unreachable with its reason. A listed literal that does
appear is also an error, so that the list stays honest. Exit status 1 on any
gap.
"""

import argparse
import codecs
import json
import re
import sys

CALL = re.compile(r'(errors\.New|fmt\.Errorf|fmt\.Fprintf\(os\.Stderr,|fmt\.Fprintln\(os\.Stderr,|fmt\.Fprint\(os\.Stderr,'
                  r'|fmt\.Printf|promptSecretNameWithPrompt|return promptSecretNameWithPrompt)\s*\(?\s*"((?:[^"\\]|\\.)*)"')

UNREACHABLE = {
    "failed to create age identity: %w":
        "needs crypto/rand to fail inside age.GenerateX25519Identity; not stageable from outside the process",
    "secret payload has no name line":
        "internal error value; every caller discards it (decryptSecretName's callers skip or warn), never printed",
    "could not allocate unique secret file":
        "needs 100 consecutive random-name collisions; a Stat error other than ENOENT returns that error instead",
}
# Reachable only in a class-I run on macOS (HOME taken away), which never happens on the Mac.
CLASS_I_ONLY = {
    "could not resolve user config directory: %w":
        "on macOS only with HOME unset (class I, Linux only); on Linux reached in class S by a relative XDG_CONFIG_HOME",
}


def literals(source: str):
    found = {}
    for no, line in enumerate(source.splitlines(), 1):
        for m in CALL.finditer(line):
            text = codecs.decode(m.group(2).encode(), "unicode_escape")
            found.setdefault(text, []).append(no)
    return found


def pattern(text: str) -> re.Pattern:
    parts = re.split(r"(%[qsvwd])", text)
    rx = "".join(".*?" if re.fullmatch(r"%[qsvwd]", p) else re.escape(p) for p in parts)
    return re.compile(rx, re.S)


def outputs(paths):
    texts = []
    for path in paths:
        for r in json.load(open(path)):
            if r.get("side") != "baseline":
                continue
            for o in r.get("observations", []):
                for k in ("stdout", "stderr"):
                    if isinstance(o.get(k), str):
                        texts.append(o[k])
    return texts


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", required=True)
    ap.add_argument("--report", action="append", required=True)
    ap.add_argument("--class-s-only", action="store_true", help="the reports hold no class-I run (the Mac)")
    a = ap.parse_args()
    lits = literals(open(a.source).read())
    texts = outputs(a.report)
    if not texts:
        print("no baseline observations in the reports")
        return 1
    bad = 0
    for text, lines in sorted(lits.items(), key=lambda kv: kv[1][0]):
        hit = any(pattern(text).search(t) for t in texts)
        allowed = UNREACHABLE.get(text) or (a.class_s_only and CLASS_I_ONLY.get(text))
        if hit and text in UNREACHABLE:
            print("FAIL listed as unreachable but observed: %r (main.go:%s)" % (text, lines))
            bad += 1
        elif hit:
            print("ok   %-70r main.go:%s" % (text[:70], ",".join(map(str, lines))))
        elif allowed:
            print("unreachable %-62r main.go:%s - %s" % (text[:62], ",".join(map(str, lines)), allowed))
        else:
            print("FAIL no scenario shows %r (main.go:%s)" % (text, lines))
            bad += 1
    print("%d literals, %d without a scenario or a stated reason, %d observations read" % (len(lits), bad, len(texts)))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
