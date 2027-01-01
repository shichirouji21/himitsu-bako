"""Synthetic identities and secrets, made with the real pinned age tools and
independent of either binary under test. The harness starts age with an empty
environment and by absolute path.
"""

from __future__ import annotations

import fcntl
import hashlib
import os
import select
import stat
import subprocess
import termios
import threading
from concurrent.futures import ThreadPoolExecutor

from . import procs, snapshot
from .sandbox import Tools

HEADER = b"age-encryption.org/v1\n"


def _age(tools: Tools, tool: str, args: list[bytes], stdin: bytes) -> subprocess.CompletedProcess:
    exe = tools.real_age() if tool == "age" else tools.real_age_keygen()
    p = procs.start([exe] + args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    env={}, cwd="/", close_fds=True)
    try:
        out, err = p.communicate(stdin, timeout=60)
    except BaseException:
        p.kill()
        p.communicate()
        raise
    return subprocess.CompletedProcess(p.args, p.returncode, out, err)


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


# E3 compares two binaries on the same inputs, but age's output is random per
# call. While MEMO is a dict (compare mode), each distinct request is made once
# and both sides of every scenario get the same bytes.
MEMO: dict | None = None
_MEMO_LOCK = threading.Lock()


def memo(key, make):
    if MEMO is None:
        return make()
    with _MEMO_LOCK:
        if key in MEMO:
            return MEMO[key]
    value = make()
    with _MEMO_LOCK:
        return MEMO.setdefault(key, value)


def encrypt(tools: Tools, recipient: bytes, payload: bytes, armor=False) -> bytes:
    def make():
        args = [b"-e", b"-r", recipient] + ([b"-a"] if armor else [])
        p = _age(tools, "age", args, payload)
        if p.returncode != 0:
            raise RuntimeError("age -e failed: %r" % p.stderr)
        return p.stdout
    return memo(("encrypt", recipient, payload, armor), make)


def pq_key_line(tools: Tools) -> bytes:
    """A post-quantum (plugin) secret key line, made by the pinned age-keygen."""
    def make():
        p = _age(tools, "age-keygen", [b"-pq"], b"")
        if p.returncode != 0:
            raise RuntimeError("age-keygen -pq failed: %r" % p.stderr)
        return [l for l in p.stdout.splitlines() if l.startswith(b"AGE-SECRET-KEY-")][0]
    return memo(("age-keygen-pq",), make)


# Go's unicode.IsSpace runes, UTF-8 encoded (strings.TrimSpace).
GO_SPACES = [bytes([w]) for w in (9, 10, 11, 12, 13, 32)] + [
    b"\xc2\x85", b"\xc2\xa0", b"\xe1\x9a\x80", b"\xe2\x80\xa8", b"\xe2\x80\xa9", b"\xe2\x80\xaf",
    b"\xe2\x81\x9f", b"\xe3\x80\x80"] + [b"\xe2\x80" + bytes([w]) for w in range(0x80, 0x8b)]


def go_trim_space(b: bytes) -> bytes:
    """Go's strings.TrimSpace: Unicode white space by rune at both ends; a
    byte that does not begin a valid rune is not white space."""
    changed = True
    while changed:
        changed = False
        for sp in GO_SPACES:
            if b.startswith(sp):
                b, changed = b[len(sp):], True
            if b.endswith(sp) and b:
                b, changed = b[:-len(sp)], True
    return b


def first_key_line(identity_file: bytes) -> bytes | None:
    """C11: the first non-empty, non-# line, trimmed as Go's TrimSpace trims."""
    for line in identity_file.split(b"\n"):
        line = go_trim_space(line)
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


# ---------------------------------------------------------------- the stand-in for the Secure Enclave

STAND_IN = b"HB-SUBSTITUTE-ENCLAVE"
PROTECTED_TITLE = b"himitsu-bako protected identity 1\n"


def seal_stand_in(line: bytes, machine: bytes = b"here", tag: bytes = b"0.0") -> bytes:
    """An identity.enclave as test/substitute/Enclave.hs and the format make it, written here by hand."""
    key = STAND_IN + b":" + machine + b":" + tag
    data = bytes(c ^ 0x5A for c in line) + bytes([sum(line) & 255])
    return PROTECTED_TITLE + len(key).to_bytes(2, "big") + len(data).to_bytes(2, "big") + key + data


def unseal_stand_in(file: bytes) -> bytes | None:
    """The key line inside such a file, or None."""
    if not file.startswith(PROTECTED_TITLE + b"\x00") or STAND_IN not in file:
        return None
    body = file[len(PROTECTED_TITLE):]
    n = int.from_bytes(body[:2], "big")
    return bytes(c ^ 0x5A for c in body[4 + n:-1])


def passphrase_file(tools: Tools, line: bytes, passphrase: bytes) -> bytes:
    """A backup made with the pinned age alone, on a pseudo-terminal."""
    return memo(("passphrase", line, passphrase), lambda: _on_terminal(tools, [b"-p"], line, [passphrase] * 2)[1])


def open_passphrase_file(tools: Tools, path: str, passphrase: bytes) -> tuple[int, bytes]:
    """age -d in an environment of its own: (exit status, content)."""
    return _on_terminal(tools, [b"-d", os.fsencode(path)], b"", [passphrase])


def _on_terminal(tools: Tools, args: list[bytes], stdin: bytes, answers: list[bytes]) -> tuple[int, bytes]:
    master, slave = os.openpty()
    p = procs.start([tools.real_age()] + args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                         env={}, start_new_session=True, preexec_fn=lambda: fcntl.ioctl(slave, termios.TIOCSCTTY, 0))
    try:
        if stdin:
            p.stdin.write(stdin)
        p.stdin.close()
        seen, out, left = b"", b"", list(answers)
        while True:
            ready = select.select([master, p.stdout], [], [], 30)[0]
            if not ready:
                raise RuntimeError("age said %r and waits" % seen)
            if master in ready:
                try:
                    seen += os.read(master, 4096)
                except OSError:
                    pass
                if seen.rstrip(b" ").endswith(b":") and left:
                    os.write(master, left.pop(0) + b"\n")
                    seen = b""
            if p.stdout in ready:
                chunk = os.read(p.stdout.fileno(), 65536)
                if not chunk:
                    return p.wait(), out
                out += chunk
    finally:
        if p.poll() is None:
            p.kill()
            p.wait()
        # Open until here: a terminal that nobody holds open is gone on macOS, for age too.
        os.close(slave)
        os.close(master)
        p.stdout.close()
