#!/usr/bin/env python3
"""The difference ledger (D8, D9, ruling (d) of the cp-baseline review),
made from the runs' own reports:

    ledger.py --compare COMPARE.json --port PORT.json > ledger.md

Part 1: every difference the comparison allowed, by D-row and scenario, with
the field and both texts (the baseline's after the harness's normalisation of
random names). Part 2: every error text the port printed in a scenario only
the port runs (age missing or failing, faults, races), with the scenario as
its trigger. Part 3: the entries that are rulings rather than observations.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from hbh.catalogue import load_all  # noqa: E402


def text(v, n=400):
    s = str(v)
    return s if len(s) <= n else s[:n] + " …"


def scrub(t: str, scenario: str) -> str:
    """No machine paths or account names in a text bound for documentation:
    the run root of the scenario becomes <root>."""
    return re.sub(r"[^\s'\"]*/" + re.escape(scenario) + r"(?=[/'\"\s]|$)", "<root>", t)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--compare", required=True, help="main.py --compare --report output")
    ap.add_argument("--port", required=True, help="main.py --port --report output")
    a = ap.parse_args()
    cmp_rep = json.load(open(a.compare))
    port_rep = json.load(open(a.port))
    out = []
    out.append("# Difference ledger\n")
    out.append("Binaries: baseline sha256 `%s`, port sha256 `%s`.\n" % (cmp_rep["binaries"]["baseline"],
                                                                     cmp_rep["binaries"]["port"]))
    out.append("## 1. Differences the comparison allowed (E3)\n")
    by_row = defaultdict(list)
    for r in cmp_rep["results"]:
        for call, field, vb, vp, row in r["differences"]:
            if row:
                by_row[row].append((r["scenario"], call, field, vb, vp))
    for row in sorted(by_row, key=lambda x: int(x[1:])):
        items = by_row[row]
        out.append("### %s (%d differences in %d scenarios)\n" % (row, len(items), len({i[0] for i in items})))
        seen = set()
        for sc, call, field, vb, vp in items:
            key = (field.split(":")[0], vb, vp)
            if key in seen:
                out.append("- `%s` call %d `%s`: same texts as above" % (sc, call, field))
                continue
            seen.add(key)
            out.append("- `%s` call %d `%s`\n  - baseline: `%s`\n  - port: `%s`" % (sc, call, field, scrub(text(vb), sc),
                                                                                     scrub(text(vp), sc)))
        out.append("")
    port_only = {s.name for s in load_all() if s.sides == ("port",)}
    out.append("## 2. Failures only the port can have (D9), by trigger\n")
    texts = defaultdict(list)
    for r in port_rep:
        if r["scenario"] in port_only and r.get("side") == "port":
            for i, o in enumerate(r.get("observations", [])):
                err = o.get("stderr", "")
                for line in str(err).split("\n"):
                    m = re.search(r"Error: .*", line)
                    if m:
                        texts[scrub(m.group(0), r["scenario"])].append(r["scenario"])
    for t in sorted(texts):
        scs = sorted(set(texts[t]))
        out.append("- `%s`\n  - triggered by: %s" % (text(t, 300), ", ".join("`%s`" % s for s in scs[:8])
                                                     + (" and %d more" % (len(scs) - 8) if len(scs) > 8 else "")))
    out.append("")
    out.append("## 3. Entries from rulings\n")
    out.append("- D1 (ruling (d) of the cp-baseline review): the baseline's `Warning: could not schedule clipboard "
               "clear: …` when it cannot create its temporary file in `$TMPDIR` has no counterpart in the port, which "
               "stages nothing; the warning text stays for CL6. The read-only world's baseline control "
               "(`e7-world-control-baseline-timeout`) shows the baseline's side.")
    d18 = [o["startup_outcomes"] for r in port_rep if r["scenario"] == "lt-signal-at-start-sigint"
           for o in r.get("observations", [])[:1] if "startup_outcomes" in o]
    counts = ("in this run of `lt-signal-at-start-sigint`: %d runs ended by SIGINT with no output (1.1.0's outcome), "
              "%d with D18's" % (d18[0]["signal"], d18[0]["runtime-252"])) if d18 else "the witness was not in this run"
    out.append("- D18 (Operator #45, Lead #47): a SIGINT that arrives while the runtime is still starting (the first "
               "few milliseconds, before the command has read a file or started a program) ends the command with "
               "status 252 and the line `himitsu-bako: interrupted` on stderr instead of by the signal; 1.1.0 ends by "
               "SIGINT with no output. SIGTERM and SIGHUP end it by the signal at every instant. Both outcomes, "
               + counts + ".")
    doc = "\n".join(out)
    leaks = re.findall(r"/(?:home|Users)/[^/\s'\"]+", doc)
    if leaks:
        print("ledger: machine paths remain: %s" % sorted(set(leaks))[:5], file=sys.stderr)
        return 1
    print(doc)
    return 0


if __name__ == "__main__":
    sys.exit(main())
