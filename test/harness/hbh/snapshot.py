"""Snapshots of a run root: every path with its type, mode, size and content
hash, without following links and without opening anything but regular files.
"""

from __future__ import annotations

import hashlib
import os
import stat

EXCLUDE_TOP = {b"sub"}  # the harness's own bookkeeping and the substitute clipboard


def _kind(mode: int) -> str:
    if stat.S_ISREG(mode):
        return "file"
    if stat.S_ISDIR(mode):
        return "dir"
    if stat.S_ISLNK(mode):
        return "link"
    if stat.S_ISFIFO(mode):
        return "fifo"
    if stat.S_ISSOCK(mode):
        return "sock"
    return "other"


def tree(root: bytes) -> dict[bytes, dict]:
    """Relative path -> facts. A directory that cannot be listed or a file that
    cannot be read is recorded as such, never skipped silently."""
    out: dict[bytes, dict] = {}

    def visit(rel: bytes):
        full = os.path.join(root, rel) if rel else root
        try:
            st = os.lstat(full)
        except OSError as e:
            out[rel] = {"kind": "error", "error": e.strerror}
            return
        kind = _kind(st.st_mode)
        facts = {"kind": kind, "mode": "%04o" % stat.S_IMODE(st.st_mode)}
        if kind == "file":
            facts["size"] = st.st_size
            try:
                h = hashlib.sha256()
                with open(full, "rb") as f:
                    for chunk in iter(lambda: f.read(1 << 20), b""):
                        h.update(chunk)
                facts["sha256"] = h.hexdigest()
            except OSError as e:
                facts["sha256"] = "unreadable: " + (e.strerror or "")
        elif kind == "link":
            facts["target"] = os.readlink(full)
        if rel:
            out[rel] = facts
        if kind == "dir":
            try:
                names = sorted(os.listdir(full))
            except OSError as e:
                facts["list_error"] = e.strerror
                if rel:
                    out[rel] = facts
                return
            for name in names:
                child = os.path.join(rel, name) if rel else name
                if not rel and name in EXCLUDE_TOP:
                    continue
                visit(child)

    visit(b"")
    return out


def diff(before: dict[bytes, dict], after: dict[bytes, dict]) -> dict:
    added = sorted(k for k in after if k not in before)
    removed = sorted(k for k in before if k not in after)
    changed = sorted(k for k in after if k in before and after[k] != before[k])
    return {"added": added, "removed": removed, "changed": changed}


def files_under(root: bytes) -> list[bytes]:
    found = []
    for dirpath, dirnames, filenames in os.walk(root):
        for name in filenames:
            found.append(os.path.join(dirpath, name))
    return found
