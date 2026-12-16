"""Snapshots of a run root: every path with its type, mode, size and content
hash, without following links and without opening anything but regular files.

"Could not observe" is never "nothing there" (B3): a directory or file of the
harness's own tree that the scenario made unreadable is looked at with its
owner's read (and search) permission restored for the look, and its exact
mode put back afterwards; anything that still cannot be observed raises
Unobservable, which fails the scenario.
"""

from __future__ import annotations

import contextlib
import hashlib
import os
import stat

EXCLUDE_TOP = {b"sub"}  # the harness's own bookkeeping and the substitute clipboard


class Unobservable(Exception):
    pass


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


@contextlib.contextmanager
def readable(path, st: os.stat_result | None = None):
    """Owner read (and, for a directory, search) permission for the duration;
    the exact mode is restored afterwards. Links are never changed."""
    st = st or os.lstat(path)
    if stat.S_ISLNK(st.st_mode):
        yield
        return
    want = 0o500 if stat.S_ISDIR(st.st_mode) else 0o400
    mode = stat.S_IMODE(st.st_mode)
    if mode & want == want:
        yield
        return
    if st.st_uid != os.geteuid():
        raise Unobservable("%r is not readable and not ours to open up" % path)
    os.chmod(path, mode | want)
    try:
        yield
    finally:
        os.chmod(path, mode)


def tree(root: bytes) -> dict[bytes, dict]:
    """Relative path -> facts (the mode as found, before any look)."""
    out: dict[bytes, dict] = {}

    def visit(rel: bytes):
        full = os.path.join(root, rel) if rel else root
        st = os.lstat(full)
        kind = _kind(st.st_mode)
        facts = {"kind": kind, "mode": "%04o" % stat.S_IMODE(st.st_mode)}
        if rel:
            out[rel] = facts
        if kind == "file":
            facts["size"] = st.st_size
            with readable(full, st):
                h = hashlib.sha256()
                with open(full, "rb") as f:
                    for chunk in iter(lambda: f.read(1 << 20), b""):
                        h.update(chunk)
            facts["sha256"] = h.hexdigest()
        elif kind == "link":
            facts["target"] = os.readlink(full)
        elif kind == "dir":
            with readable(full, st):
                names = sorted(os.listdir(full))
                for name in names:
                    if not rel and name in EXCLUDE_TOP:
                        continue
                    visit(os.path.join(rel, name) if rel else name)

    visit(b"")
    return out


def regular_files(root: bytes, exclude: set[bytes] = frozenset()):
    """Yield (path, bytes) of every regular file under root, looking through
    restricted permissions as tree() does."""

    def walk(path: bytes):
        st = os.lstat(path)
        if stat.S_ISDIR(st.st_mode):
            with readable(path, st):
                for name in sorted(os.listdir(path)):
                    yield from walk(os.path.join(path, name))
        elif stat.S_ISREG(st.st_mode) and path not in exclude:
            with readable(path, st):
                with open(path, "rb") as f:
                    data = f.read()
            yield path, data

    yield from walk(root)


def diff(before: dict[bytes, dict], after: dict[bytes, dict]) -> dict:
    added = sorted(k for k in after if k not in before)
    removed = sorted(k for k in before if k not in after)
    changed = sorted(k for k in after if k in before and after[k] != before[k])
    return {"added": added, "removed": removed, "changed": changed}


@contextlib.contextmanager
def reach(root: bytes, target: bytes):
    """Every directory from root down to target's parent searchable and
    readable for the duration (B3), modes restored afterwards."""
    rel = os.path.relpath(target, root)
    parts = [] if rel in (b".", ".") else rel.split(os.sep.encode())[:-1]
    with contextlib.ExitStack() as stack:
        cur = root
        stack.enter_context(readable(cur))
        for p in parts:
            cur = os.path.join(cur, p)
            try:
                st = os.lstat(cur)
            except FileNotFoundError:
                break
            if not stat.S_ISDIR(st.st_mode):
                break
            stack.enter_context(readable(cur, st))
        yield
