"""Comparison of two observations of the same scenario (E3). Random parts
(file tokens, process ids, timings, the bytes of fresh ciphertexts and keys)
are normalized away; everything else must be equal unless an allowance names
the field."""

from __future__ import annotations

import os
import re

TOKEN_RE = re.compile(rb"secret\.[A-Za-z0-9]{8}\.age")
CLEAR_RE = re.compile(rb"himitsu-bako-clear-[0-9]+")
FIXTURE_TOKEN = re.compile(rb"secret\.(Fixt|Bad0|Left|Link|Real|Fifo)[A-Za-z0-9]{4}\.age")


PORT_TMP_RE = re.compile(rb"\.hb-(new|identity)-[A-Za-z0-9]{16}")


def _norm_bytes(data: bytes, tokens: dict) -> bytes:
    def tok(m):
        t = m.group(0)
        if FIXTURE_TOKEN.fullmatch(t):
            return t
        return tokens.setdefault(t, b"secret.<new%d>.age" % (len(tokens) + 1))

    data = TOKEN_RE.sub(tok, data)
    data = PORT_TMP_RE.sub(lambda m: b".hb-" + m.group(1) + b"-<tmp>", data)
    return CLEAR_RE.sub(b"himitsu-bako-clear-<n>", data)


def _norm_path(p, tokens):
    pb = p if isinstance(p, bytes) else os.fsencode(p)
    return _norm_bytes(pb, tokens).decode("utf-8", "backslashreplace")


def fresh_paths(obs: dict) -> set:
    """Files whose bytes are random by construction: written by the binary
    (ciphertexts, a new identity and its recipient, a key written through a
    link). They stay random in every later call of the scenario."""
    fresh = set()
    for p in obs["diff"]["added"] + obs["diff"]["changed"]:
        if p.endswith(b".age") or p.endswith(b"identity.txt") or p.endswith(b"recipient.txt") or b"/elsewhere/" in p:
            fresh.add(p)
    return fresh


def normalize(obs: dict, carried: set = frozenset()) -> dict:
    tokens: dict = {}
    # Order new tokens by the name the independent reader recovered, so that
    # two runs that created the same records map them alike.
    named = sorted((bytes.fromhex(v.get("name_hex", "")), p) for p, v in obs["recovered"].items())
    for _, p in named:
        _norm_path(p, tokens)
    rec = {}
    for p, v in obs["recovered"].items():
        rec[_norm_path(p, tokens)] = {k: v[k] for k in v if k != "binary_header"} | {"binary_header": v.get("binary_header")}
    fresh = fresh_paths(obs) | set(carried)
    tree = {}
    for p, f in obs["tree"].items():
        f = dict(f)
        # Ciphertext bytes are random per encryption; records are compared through the reader.
        if (p in fresh or p.endswith(b".age")) and "sha256" in f:
            f.pop("sha256")
            f.pop("size", None)
        tree[_norm_path(p, tokens)] = f
    return {
        "status": obs["status"],
        "stdout": _norm_bytes(obs["stdout"], tokens),
        "stderr": _norm_bytes(obs["stderr"], tokens),
        "clipboard": obs["clipboard"],
        "clipboard_writes": obs["clipboard_writes"],
        "diff": {k: sorted(_norm_path(p, tokens) for p in v) for k, v in obs["diff"].items()},
        "tree": tree,
        "recovered": rec,
        # age and age-keygen: library calls in the baseline, children in the port (A1-A9).
        "children": [dict(c) for c in obs["children"] if c["tool"] not in ("age", "age-keygen")],
        "pending": len(obs["pending"]),
        "leftovers": len(obs["leftovers"]),
        "secret_hits": sorted(_norm_bytes(h.encode(), tokens).decode() for h in obs["secret_hits"]),
        "pipes_held": obs["pipes_held"],
    }


# --------------------------------------------------------------- allowances
#
# Allowed differences are data (allowances.json). Every entry names its D-row
# and the scenarios it covers (regex), and is one of:
#   rewrite: {field, from, to} or {field, regex, to}: the baseline's value is
#            rewritten, then the two values must be equal (a narrow allowance);
#   child:   {tool, key, baseline, port}: that key of the baseline's child of
#            that tool must have the baseline value and becomes the port's;
#   fields:  regex over field names: those fields may differ outright; the
#            scenario's own port expectation decides what the port must do.
# An entry that is never used in a full run is stale and fails the run.

def load_allowances(path: str, machine: str) -> list[dict]:
    """The entries that apply on this machine ("machines" absent: everywhere)."""
    import json
    with open(path) as f:
        entries = [e for e in json.load(f) if machine in e.get("machines", [machine])]
    for e in entries:
        kinds = [k for k in ("rewrite", "child", "fields") if k in e]
        if not re.fullmatch(r"D[0-9]+", e.get("row", "")) or not e.get("scenario") or len(kinds) != 1 or not e.get("why"):
            raise ValueError("malformed allowance (needs row, scenario, why and one kind): %r" % e)
    return entries


def applicable(entries: list[dict], scenario: str, call: int) -> list[tuple[int, dict]]:
    return [(k, e) for k, e in enumerate(entries)
            if re.search(e["scenario"], scenario) and e.get("call", call) == call]


def _rewrite(na: dict, e: dict) -> bool:
    r = e["rewrite"]
    old = na[r["field"]]
    if "regex" in r:
        new = re.sub(r["regex"].encode(), r["to"].encode(), old)
    else:
        new = old.replace(r["from"].encode(), r["to"].encode())
    na[r["field"]] = new
    return new != old


def _child(na: dict, e: dict) -> bool:
    c, hit = e["child"], False
    where = c.get("where", {})  # e.g. {"parent_is_binary": true}: only the command's own child, not the cleaner's
    for ch in na["children"]:
        if (ch["tool"] == c["tool"] and ch.get(c["key"]) == c["baseline"]
                and all(ch.get(k) == v for k, v in where.items())):
            ch[c["key"]] = c["port"]
            hit = True
    return hit


def compare(a: dict, b: dict, entries=(), carried: set = frozenset(), rewritten: list | None = None):
    """Differences between the baseline's observation a and the port's b after
    the narrow allowances among entries are applied to a. Returns the
    differences (field, a, b), each with the index of a fields-allowance that
    covers it or None, and the set of allowance indices used."""
    na, nb = normalize(a, carried), normalize(b, carried)
    used = set()
    for k, e in entries:
        field = e["rewrite"]["field"] if "rewrite" in e else "children"
        before = na[field] if field != "children" else [dict(c) for c in na["children"]]
        if ("rewrite" in e and _rewrite(na, e)) or ("child" in e and _child(na, e)):
            used.add(k)
            if rewritten is not None:
                # Both texts of a difference a narrow allowance covered (the ledger).
                rewritten.append((field, before, nb[field], k))
    diffs = []
    for key in sorted(set(na) | set(nb)):
        if key not in na or key not in nb:
            diffs.append((key, na.get(key, "<missing>"), nb.get(key, "<missing>")))
        elif key == "tree":
            for p in sorted(set(na[key]) | set(nb[key])):
                if na[key].get(p) != nb[key].get(p):
                    diffs.append(("tree:" + p, na[key].get(p), nb[key].get(p)))
        elif na[key] != nb[key]:
            diffs.append((key, na[key], nb[key]))
    out = []
    for field, va, vb in diffs:
        cover = next((k for k, e in entries if "fields" in e and re.fullmatch(e["fields"], field)), None)
        if cover is not None:
            used.add(cover)
        out.append((field, va, vb, cover))
    return out, used


def short(v, n=300):
    t = repr(v)
    return t if len(t) <= n else t[:n] + "..."
