"""Comparison of two observations of the same scenario (E3). Random parts
(file tokens, process ids, timings, the bytes of fresh ciphertexts and keys)
are normalized away; everything else must be equal unless an allowance names
the field."""

from __future__ import annotations

import re

TOKEN_RE = re.compile(rb"secret\.[A-Za-z0-9]{8}\.age")
CLEAR_RE = re.compile(rb"himitsu-bako-clear-[0-9]+")
FIXTURE_TOKEN = re.compile(rb"secret\.(Fixt|Bad0|Left|Link|Real|Fifo)[A-Za-z0-9]{4}\.age")


def _norm_bytes(data: bytes, tokens: dict) -> bytes:
    def tok(m):
        t = m.group(0)
        if FIXTURE_TOKEN.fullmatch(t):
            return t
        return tokens.setdefault(t, b"secret.<new%d>.age" % (len(tokens) + 1))

    data = TOKEN_RE.sub(tok, data)
    return CLEAR_RE.sub(b"himitsu-bako-clear-<n>", data)


def _norm_path(p, tokens):
    pb = p if isinstance(p, bytes) else p.encode()
    return _norm_bytes(pb, tokens).decode("utf-8", "backslashreplace")


def normalize(obs: dict) -> dict:
    tokens: dict = {}
    # Order new tokens by the name the independent reader recovered, so that
    # two runs that created the same records map them alike.
    named = sorted((bytes.fromhex(v.get("name_hex", "")), p) for p, v in obs["recovered"].items())
    for _, p in named:
        _norm_path(p, tokens)
    rec = {}
    for p, v in obs["recovered"].items():
        rec[_norm_path(p, tokens)] = {k: v[k] for k in v if k != "binary_header"} | {"binary_header": v.get("binary_header")}
    fresh = set()  # files whose bytes are random by construction
    for p in obs["diff"]["added"] + obs["diff"]["changed"]:
        if p.endswith(b".age") or p.endswith(b"identity.txt") or p.endswith(b"recipient.txt") or b"/elsewhere/" in p:
            fresh.add(p)
    tree = {}
    for p, f in obs["tree"].items():
        f = dict(f)
        # Ciphertext bytes are random per encryption; records are compared through the reader.
        if (p in fresh or p.endswith(b".age")) and "sha256" in f:
            f.pop("sha256")
            f.pop("size", None)
        tree[_norm_path(p, tokens)] = f
    children = []
    for c in obs["children"]:
        c = dict(c)
        children.append(c)
    return {
        "status": obs["status"],
        "stdout": _norm_bytes(obs["stdout"], tokens),
        "stderr": _norm_bytes(obs["stderr"], tokens),
        "clipboard": obs["clipboard"],
        "clipboard_writes": obs["clipboard_writes"],
        "diff": {k: sorted(_norm_path(p, tokens) for p in v) for k, v in obs["diff"].items()},
        "tree": tree,
        "recovered": rec,
        "children": [c for c in children if c["tool"] not in ("age", "age-keygen")],
        "pending": len(obs["pending"]),
        "leftovers": len(obs["leftovers"]),
        "secret_hits": sorted(_norm_bytes(h.encode(), tokens).decode() for h in obs["secret_hits"]),
        "pipes_held": obs["pipes_held"],
    }


def compare(a: dict, b: dict, allow: set[str] = frozenset()) -> list[tuple[str, object, object]]:
    """Differences between two observations, field by field."""
    na, nb = normalize(a), normalize(b)
    diffs = []
    for key in sorted(set(na) | set(nb)):
        if key in allow:
            continue
        if key not in na or key not in nb:
            diffs.append((key, na.get(key, "<missing>"), nb.get(key, "<missing>")))
            continue
        if key == "tree":
            for p in sorted(set(na[key]) | set(nb[key])):
                if na[key].get(p) != nb[key].get(p):
                    diffs.append(("tree:" + p, na[key].get(p), nb[key].get(p)))
        elif na[key] != nb[key]:
            diffs.append((key, na[key], nb[key]))
    return diffs
