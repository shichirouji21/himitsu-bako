"""Synthetic identities and secrets, made with the real pinned age tools and
independent of either binary under test. The harness starts age with an empty
environment and by absolute path.
"""

from __future__ import annotations

import hashlib
import os
import stat
import subprocess
from concurrent.futures import ThreadPoolExecutor

from . import snapshot
from .sandbox import Tools

HEADER = b"age-encryption.org/v1\n"


def _age(tools: Tools, tool: str, args: list[bytes], stdin: bytes) -> subprocess.CompletedProcess:
    exe = tools.real_age() if tool == "age" else tools.real_age_keygen()
    return subprocess.run([exe] + args, input=stdin, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          env={}, cwd="/", close_fds=True, timeout=60)


class Identity:
    def __init__(self, key_line: bytes, recipient: bytes):
        self.key_line = key_line  # AGE-SECRET-KEY-1...
        self.recipient = recipient  # age1...

    @property
    def file_bytes(self) -> bytes:
        """identity.txt exactly as the baseline writes it."""
        return self.key_line + b"\n"


def new_identity(tools: Tools) -> Identity:
    p = _age(tools, "age-keygen", [], b"")
    if p.returncode != 0:
        raise RuntimeError("age-keygen failed: %r" % p.stderr)
    key = [l for l in p.stdout.splitlines() if l.startswith(b"AGE-SECRET-KEY-1")][0]
    r = _age(tools, "age-keygen", [b"-y"], key + b"\n")
    if r.returncode != 0:
        raise RuntimeError("age-keygen -y failed: %r" % r.stderr)
    return Identity(key, r.stdout.strip())


def encrypt(tools: Tools, recipient: bytes, payload: bytes, armor=False) -> bytes:
    args = [b"-e", b"-r", recipient] + ([b"-a"] if armor else [])
    p = _age(tools, "age", args, payload)
    if p.returncode != 0:
        raise RuntimeError("age -e failed: %r" % p.stderr)
    return p.stdout


def first_key_line(identity_file: bytes) -> bytes | None:
    """C11: the first non-empty, non-# line, trimmed."""
    for line in identity_file.split(b"\n"):
        line = line.strip()
        if not line or line.startswith(b"#"):
            continue
        return line
    return None


def decrypt(tools: Tools, key_line: bytes, path: str) -> tuple[bool, bytes]:
    p = _age(tools, "age", [b"-d", b"-i", b"-", b"--", os.fsencode(path)], key_line + b"\n")
    return p.returncode == 0, p.stdout if p.returncode == 0 else p.stderr


def payload(name: bytes, value: bytes) -> bytes:
    return name + b"\n" + value


def split_payload(data: bytes) -> tuple[bytes, bytes] | None:
    if b"\n" not in data:
        return None
    name, value = data.split(b"\n", 1)
    if not name:
        return None
    return name, value


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def recover_all(tools: Tools, key_line: bytes | None, paths: list[str]) -> dict[str, dict]:
    """The independent reader: name and value digest of every given file."""

    def one(path):
        if key_line is None:
            return path, {"unreadable": "no identity"}
        try:
            st = os.stat(path)  # follows links, as both binaries do
        except OSError as e:
            return path, {"unreadable": "stat: %s" % e.strerror}
        if not stat.S_ISREG(st.st_mode):
            # Never open a FIFO or device: the harness must not block on what it inspects.
            return path, {"unreadable": "not a regular file"}
        real = os.path.realpath(path)
        # Look through a mode the scenario took away (B3), then restore it.
        with snapshot.readable(real):
            with open(real, "rb") as f:
                head = f.read(len(HEADER))
            ok, data = decrypt(tools, key_line, real)
        if not ok:
            return path, {"unreadable": "age", "binary_header": head == HEADER}
        split = split_payload(data)
        if split is None:
            return path, {"unreadable": "payload", "binary_header": head == HEADER}
        name, value = split
        return path, {"name_hex": name.hex(), "value_sha256": digest(value), "value_len": len(value),
                      "binary_header": head == HEADER}

    with ThreadPoolExecutor(8) as pool:
        return dict(pool.map(one, paths))
