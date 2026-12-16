"""Tests of the real age 1.3.1 command-line contract the port relies on (A1-A5).

  python3 -I -B agecontract.py --age-dir A --python P --work DIR [--keep]

Runs only the pinned age and age-keygen, by absolute path, with an empty
environment, in a fresh scratch directory <DIR>/agecontract; for the plugin
question also a recording script written here, run by the pinned python. Keys
and values are generated here. One line per check: `ok`, `FAIL` or `info` (an
observation with no stated expectation), the check's name and what was seen.
Exit status 1 if any check failed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import signal
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from hbh.sandbox import invocation_dir, mark_owned, remove_tree  # noqa: E402

HEADER = b"age-encryption.org/v1\n"
CHUNK = 64 * 1024
TAG = 16
NONCE = 16

RESULTS: list[tuple[str, str, str]] = []


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:16]


def short(data: bytes, n: int = 110) -> str:
    text = data.decode("utf-8", "backslashreplace").strip().replace("\n", " | ")
    return repr(text if len(text) <= n else text[:n] + "...")


def report(verdict: str, name: str, observed: str) -> None:
    RESULTS.append((verdict, name, observed))
    print("%-4s %-34s %s" % (verdict, name, observed), flush=True)


def check(name: str, ok: bool, observed: str) -> bool:
    report("ok" if ok else "FAIL", name, observed)
    return ok


def info(name: str, observed: str) -> None:
    report("info", name, observed)


# ------------------------------------------------------------------ running


class Runner:
    def __init__(self, age_dir: str, scratch: str):
        self.age = os.path.join(age_dir, "age")
        self.keygen = os.path.join(age_dir, "age-keygen")
        self.scratch = scratch

    def run(self, exe: str, args: list, stdin: bytes = b"", env: dict | None = None, cwd: str | None = None,
            timeout: float = 60) -> subprocess.CompletedProcess:
        argv = [exe] + [a if isinstance(a, bytes) else os.fsencode(a) for a in args]
        try:
            return subprocess.run(argv, input=stdin, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  env={} if env is None else env, cwd=cwd or self.scratch, close_fds=True,
                                  timeout=timeout)
        except subprocess.TimeoutExpired as e:  # run() has killed the child
            return subprocess.CompletedProcess(argv, "timeout", e.stdout or b"", e.stderr or b"")

    def age_(self, args, stdin=b"", **kw):
        return self.run(self.age, args, stdin, **kw)

    def keygen_(self, args, stdin=b"", **kw):
        return self.run(self.keygen, args, stdin, **kw)


def st(p: subprocess.CompletedProcess) -> str:
    return "exit=%s" % p.returncode


# ------------------------------------------------------------------ bech32


CHARSET = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"


def _polymod(values) -> int:
    gen = (0x3B6A57B2, 0x26508E6D, 0x1EA119FA, 0x3D4233DD, 0x2A1462B3)
    chk = 1
    for v in values:
        top = chk >> 25
        chk = ((chk & 0x1FFFFFF) << 5) ^ v
        for i in range(5):
            if (top >> i) & 1:
                chk ^= gen[i]
    return chk


def _hrp_expand(hrp: str) -> list[int]:
    return [ord(c) >> 5 for c in hrp] + [0] + [ord(c) & 31 for c in hrp]


def _convertbits(data, frombits: int, tobits: int, pad: bool) -> list[int]:
    acc = bits = 0
    out = []
    maxv = (1 << tobits) - 1
    for value in data:
        acc = (acc << frombits) | value
        bits += frombits
        while bits >= tobits:
            bits -= tobits
            out.append((acc >> bits) & maxv)
    if pad and bits:
        out.append((acc << (tobits - bits)) & maxv)
    elif not pad and (bits >= frombits or ((acc << (tobits - bits)) & maxv)):
        raise ValueError("bad padding")
    return out


def bech32_encode(hrp: str, data: bytes) -> str:
    """Bech32 (not bech32m), lower case, no length limit (as age uses it)."""
    hrp = hrp.lower()
    d5 = _convertbits(data, 8, 5, True)
    pm = _polymod(_hrp_expand(hrp) + d5 + [0] * 6) ^ 1
    checksum = [(pm >> 5 * (5 - i)) & 31 for i in range(6)]
    return hrp + "1" + "".join(CHARSET[x] for x in d5 + checksum)


def bech32_decode(s: str) -> tuple[str, bytes]:
    s = s.lower()
    pos = s.rfind("1")
    hrp, rest = s[:pos], s[pos + 1:]
    d5 = [CHARSET.index(c) for c in rest]
    if _polymod(_hrp_expand(hrp) + d5) != 1:
        raise ValueError("bad checksum")
    return hrp, bytes(_convertbits(d5[:-6], 5, 8, False))


# ------------------------------------------------------------------ helpers


def keygen(r: Runner, args=()) -> tuple[bytes, bytes, bytes, subprocess.CompletedProcess]:
    """(identity line, recipient from the '# public key:' comment, from stderr, process)."""
    p = r.keygen_(list(args))
    if p.returncode != 0:
        raise RuntimeError("age-keygen %s failed: %s %r" % (list(args), p.returncode, p.stderr))
    key = [l for l in p.stdout.splitlines() if l.startswith(b"AGE-")][0]
    comment = [l for l in p.stdout.splitlines() if l.startswith(b"# public key: ")][0][len(b"# public key: "):]
    err = [l for l in p.stderr.splitlines() if l.startswith(b"Public key: ")]
    return key, comment, err[0][len(b"Public key: "):] if err else b"", p


def encrypt(r: Runner, recipient: bytes, payload: bytes) -> bytes:
    p = r.age_([b"-e", b"-r", recipient], payload)
    if p.returncode != 0:
        raise RuntimeError("age -e failed: %s %r" % (p.returncode, p.stderr))
    return p.stdout


def write(path: str, data: bytes, mode=0o600) -> str:
    with open(path, "wb") as f:
        f.write(data)
    os.chmod(path, mode)
    return path


def payload_start(ct: bytes) -> int:
    """Offset of the first payload chunk: after the header's MAC line and the nonce."""
    i = ct.index(b"\n--- ")
    return ct.index(b"\n", i + 1) + 1 + NONCE


# ------------------------------------------------------------------ checks


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--age-dir", required=True)
    ap.add_argument("--python", required=True, help="interpreter of the plugin recording script")
    ap.add_argument("--work", required=True)
    ap.add_argument("--keep", action="store_true")
    a = ap.parse_args()

    os.makedirs(a.work, mode=0o700, exist_ok=True)
    # One work directory per invocation, marked as the harness's own (remove_tree
    # removes nothing else).
    scratch = os.path.join(invocation_dir(a.work, "age"), "agecontract")
    os.makedirs(scratch, mode=0o700)
    mark_owned(scratch)
    S = lambda *p: os.path.join(scratch, *p)  # noqa: E731
    r = Runner(os.path.abspath(a.age_dir), scratch)

    v1 = r.age_([b"--version"])
    v2 = r.keygen_([b"--version"])
    print("machine %s; age %s -> %s; age %s; age-keygen %s; scratch %s" % (
        sys.platform, r.age, os.path.realpath(r.age), v1.stdout.strip().decode(), v2.stdout.strip().decode(), scratch))

    key_a, rcp_a, rcp_a_err, _ = keygen(r)
    key_b, rcp_b, _, _ = keygen(r)

    def dec(path, key=key_a, extra=(), **kw):
        return r.age_([b"-d", b"-i", b"-"] + list(extra) + [b"--", os.fsencode(path)], key + b"\n", **kw)

    # 1. Success and byte identity.
    small = [b"", b"name\nvalue", b"n\nv\n", b"n\n\x00\xff\xfe\r\n\t trailing  \n\n", b"n\n" + os.urandom(1000)]
    for i, pl in enumerate(small):
        ct = encrypt(r, rcp_a, pl)
        f = write(S("small%d.age" % i), ct)
        p = r.age_([b"-d", b"-i", b"-", os.fsencode(f)], key_a + b"\n")
        check("1-roundtrip-small-%d" % i, p.returncode == 0 and p.stdout == pl,
              "%s len=%d identical=%s stderr=%s" % (st(p), len(pl), p.stdout == pl, short(p.stderr)))
    mib = os.urandom(1 << 20)
    pe = r.age_([b"-e", b"-r", rcp_a], mib)
    ct_mib = pe.stdout
    f_mib = write(S("mib.age"), ct_mib)
    pd = r.age_([b"-d", b"-i", b"-", os.fsencode(f_mib)], key_a + b"\n")
    check("1-roundtrip-1MiB-pipes", pe.returncode == 0 and pd.returncode == 0 and pd.stdout == mib,
          "encrypt exit=%s ct_len=%d; decrypt %s out_len=%d identical=%s" % (
              pe.returncode, len(ct_mib), st(pd), len(pd.stdout), pd.stdout == mib))

    ct_small = encrypt(r, rcp_a, b"alpha\nvalue-a")
    f_small = write(S("alpha.age"), ct_small)

    # 2. Failure statuses.
    p = dec(f_small, key_b)
    check("2-wrong-identity", p.returncode == 1, "%s stderr=%s" % (st(p), short(p.stderr)))
    f = write(S("garbage.age"), b"this is not an age file\n" + os.urandom(64))
    p = dec(f)
    check("2-garbage-file", p.returncode == 1, "%s stderr=%s" % (st(p), short(p.stderr)))
    f = write(S("empty.age"), b"")
    p = dec(f)
    check("2-empty-file", p.returncode == 1, "%s stderr=%s" % (st(p), short(p.stderr)))
    p = dec(S("missing.age"))
    check("2-missing-file", p.returncode == 1, "%s stderr=%s" % (st(p), short(p.stderr)))
    os.mkdir(S("adir.age"), 0o700)
    p = dec(S("adir.age"))
    check("2-directory", p.returncode == 1, "%s stdout_len=%d stderr=%s" % (st(p), len(p.stdout), short(p.stderr)))
    p = r.age_([b"-d", b"-i", b"-", b"--", os.fsencode(f_small)], b"")
    check("2-empty-identity-stdin", p.returncode == 1, "%s stderr=%s" % (st(p), short(p.stderr)))
    p = r.age_([b"-d", b"-i", b"-", b"--", os.fsencode(f_small)], b"\n\n# only a comment\n")
    info("2-blank-and-comment-identity-stdin", "%s stderr=%s" % (st(p), short(p.stderr)))
    junk = write(S("id-junk.txt"), key_a + b"\nthis is a junk line\n")
    p = r.age_([b"-d", b"-i", os.fsencode(junk), b"--", os.fsencode(f_small)])
    check("2-identity-file-key-then-junk", p.returncode == 1 and p.stdout == b"",
          "%s stdout_len=%d stderr=%s" % (st(p), len(p.stdout), short(p.stderr)))
    p = r.age_([b"-d", b"-i", b"-", b"--", os.fsencode(f_small)], key_a + b"\nthis is a junk line\n")
    info("2-identity-stdin-key-then-junk", "%s stdout_len=%d stderr=%s" % (st(p), len(p.stdout), short(p.stderr)))
    p = r.age_([b"-d", b"--hb-no-such-flag", b"-i", b"-", b"--", os.fsencode(f_small)], key_a + b"\n")
    check("2-unknown-flag", p.returncode == 2, "%s stderr=%s" % (st(p), short(p.stderr)))

    # 3. The identity comes from standard input.
    p = r.age_([b"-d", b"-i", b"-", os.fsencode(f_small)], key_a + b"\n")
    check("3-identity-from-stdin", p.returncode == 0 and p.stdout == b"alpha\nvalue-a",
          "%s out=%r" % (st(p), p.stdout))
    full = r.keygen_([])  # age-keygen's whole output, comments included, as the identity
    kfull = [l for l in full.stdout.splitlines() if l.startswith(b"AGE-SECRET-KEY-1")][0]
    rfull = r.keygen_([b"-y"], kfull + b"\n").stdout.strip()
    ffull = write(S("full.age"), encrypt(r, rfull, b"n\nv"))
    p = r.age_([b"-d", b"-i", b"-", os.fsencode(ffull)], full.stdout)
    info("3-stdin-keygen-output-with-comments", "%s out=%r" % (st(p), p.stdout))
    p = r.age_([b"-d", b"-i", b"-", os.fsencode(f_small)], key_a)
    info("3-stdin-key-without-newline", "%s out=%r" % (st(p), p.stdout))
    p = r.age_([b"-d", b"-i", b"-", os.fsencode(f_small)], key_a + b"\r\n")
    info("3-stdin-key-crlf", "%s out=%r stderr=%s" % (st(p), p.stdout, short(p.stderr)))
    p = r.age_([b"-d", b"-i", b"-"], key_a + b"\n")
    info("3-stdin-twice-no-file", "%s stderr=%s" % (st(p), short(p.stderr)))

    # 4. age-keygen -y.
    p = r.keygen_([b"-y"], key_a + b"\n")
    check("4-keygen-y-recipient", p.returncode == 0 and p.stdout == rcp_a + b"\n" and rcp_a == rcp_a_err,
          "%s stdout=%r comment=%r stderr_line=%r" % (st(p), p.stdout, rcp_a, rcp_a_err))
    p = r.keygen_([b"-y"], b"AGE-SECRET-KEY-1NOTAKEY\n")
    check("4-keygen-y-malformed", p.returncode == 1, "%s stdout=%r stderr=%s" % (st(p), p.stdout, short(p.stderr)))
    p = r.keygen_([b"-y"], b"")
    check("4-keygen-y-empty", p.returncode == 1, "%s stdout=%r stderr=%s" % (st(p), p.stdout, short(p.stderr)))

    # 5. age-keygen -o refuses an existing file.
    existing = write(S("existing.txt"), b"existing content\n", 0o640)
    before = os.stat(existing)
    p = r.keygen_([b"-o", os.fsencode(existing)])
    with open(existing, "rb") as fh:
        after_bytes = fh.read()
    after = os.stat(existing)
    same = after_bytes == b"existing content\n" and after.st_mode == before.st_mode and after.st_size == before.st_size
    check("5-keygen-o-existing-refused", p.returncode != 0 and same and b"AGE-SECRET-KEY" not in p.stdout,
          "%s unchanged=%s mode=%o stdout_len=%d stderr=%s" % (st(p), same, after.st_mode & 0o7777, len(p.stdout),
                                                              short(p.stderr)))
    p = r.keygen_([b"-o", os.fsencode(S("new-key.txt"))])
    m = os.stat(S("new-key.txt")).st_mode & 0o7777 if os.path.exists(S("new-key.txt")) else None
    info("5-keygen-o-new-file", "%s mode=%s stdout_len=%d" % (st(p), m and "%04o" % m, len(p.stdout)))

    # 6. Binary output with the header.
    check("6-binary-header", ct_small.startswith(HEADER) and not ct_small.startswith(b"-----BEGIN"),
          "first=%r len=%d" % (ct_small[:len(HEADER)], len(ct_small)))

    # 7. Truncation after the first chunk: age has written plaintext before failing.
    pl = os.urandom(200 * 1024)
    ct = encrypt(r, rcp_a, pl)
    cut = payload_start(ct) + CHUNK + TAG
    f = write(S("cut-first-chunk.age"), ct[:cut])
    p = dec(f)
    check("7-truncated-after-first-chunk", p.returncode == 1 and 0 < len(p.stdout) and pl.startswith(p.stdout),
          "%s payload=%d cut_at=%d stdout_bytes=%d prefix=%s stderr=%s" % (
              st(p), len(pl), cut, len(p.stdout), pl.startswith(p.stdout), short(p.stderr)))
    f = write(S("cut-200000.age"), ct_mib[:200000])
    p = dec(f)
    check("7-truncated-at-200000", p.returncode == 1 and len(p.stdout) == 196608 and mib.startswith(p.stdout),
          "%s payload=%d cut_at=200000 stdout_bytes=%d prefix=%s stderr=%s" % (
              st(p), len(mib), len(p.stdout), mib.startswith(p.stdout), short(p.stderr)))
    f = write(S("cut-mid-first.age"), ct[:payload_start(ct) + 1000])
    p = dec(f)
    info("7-truncated-inside-first-chunk", "%s stdout_bytes=%d stderr=%s" % (st(p), len(p.stdout), short(p.stderr)))

    # 8. The end of options.
    p = dec(f_small)
    check("8-double-dash-file", p.returncode == 0 and p.stdout == b"alpha\nvalue-a", "%s out=%r" % (st(p), p.stdout))
    write(S("-hb-dash.age"), ct_small)
    p = r.age_([b"-d", b"-i", b"-", b"--", b"-hb-dash.age"], key_a + b"\n")
    check("8-double-dash-dash-file", p.returncode == 0 and p.stdout == b"alpha\nvalue-a",
          "%s out=%r stderr=%s" % (st(p), p.stdout, short(p.stderr)))
    p = r.age_([b"-d", b"-i", b"-", b"-hb-dash.age"], key_a + b"\n")
    info("8-dash-file-without-double-dash", "%s stdout_len=%d stderr=%s" % (st(p), len(p.stdout), short(p.stderr)))

    # 9. SIGKILL shows as a signal. age waits for the end of the identity on stdin.
    proc = subprocess.Popen([r.age, b"-d", b"-i", b"-", b"--", os.fsencode(f_small)], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, env={}, cwd=scratch, close_fds=True)
    proc.stdin.write(key_a + b"\n")
    proc.stdin.flush()
    time.sleep(0.5)
    alive = proc.poll() is None
    if alive:
        proc.send_signal(signal.SIGKILL)
    try:
        out, err = proc.communicate(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()
        out, err = proc.communicate()
    check("9-sigkill-is-signal", alive and proc.returncode == -signal.SIGKILL,
          "alive_before_kill=%s returncode=%s stdout_len=%d" % (alive, proc.returncode, len(out)))

    # 10. A plugin identity: does age start age-plugin-foo from PATH?
    hrp, data = bech32_decode(key_a.decode())
    roundtrip = bech32_encode(hrp, data).upper().encode() == key_a
    check("10-bech32-selftest", roundtrip and hrp == "age-secret-key-", "hrp=%s data_len=%d reencoded_equal=%s" % (
        hrp, len(data), roundtrip))
    plug_line = bech32_encode("age-plugin-foo-", os.urandom(32)).upper().encode()
    plugdir = S("plugbin")
    os.mkdir(plugdir, 0o700)
    log = S("plugin-calls.log")
    write(os.path.join(plugdir, "age-plugin-foo"),
          ("#!%s -I\n"
           "import json, os, sys\n"
           "with open(%r, 'a') as f:\n"
           "    f.write(json.dumps({'argv': sys.argv, 'env': sorted(os.environ), 'cwd': os.getcwd()}) + '\\n')\n"
           "sys.exit(1)\n" % (os.path.realpath(a.python), log)).encode(), 0o700)

    def plugin_calls() -> list[dict]:
        if not os.path.exists(log):
            return []
        with open(log) as fh:
            calls = [json.loads(line) for line in fh if line.strip()]
        os.remove(log)
        return calls

    def brief(calls):
        return [(c["argv"][1:], "env=" + ",".join(c["env"]), "cwd=" + c["cwd"]) for c in calls]

    p = r.run(os.path.join(plugdir, "age-plugin-foo"), [b"--selftest"])
    calls = plugin_calls()
    check("10-recorder-selftest", p.returncode == 1 and len(calls) == 1,
          "%s calls=%s" % (st(p), brief(calls)))
    penv = {b"PATH": os.fsencode(plugdir)}
    info("10-plugin-identity-line", plug_line.decode())
    p = r.age_([b"-d", b"-i", b"-", b"--", os.fsencode(f_small)], plug_line + b"\n", env=penv, timeout=30)
    calls = plugin_calls()
    info("10-age-d-plugin-on-PATH", "%s plugin_ran=%s calls=%s stdout_len=%d stderr=%s" % (
        st(p), bool(calls), brief(calls), len(p.stdout), short(p.stderr, 200)))
    p = r.age_([b"-d", b"-i", b"-", b"--", os.fsencode(f_small)], plug_line + b"\n", timeout=30)
    calls = plugin_calls()
    info("10-age-d-plugin-no-PATH", "%s plugin_ran=%s stdout_len=%d stderr=%s" % (
        st(p), bool(calls), len(p.stdout), short(p.stderr, 200)))
    p = r.age_([b"-d", b"-i", b"-", b"--", os.fsencode(f_small)], key_a + b"\n" + plug_line + b"\n", env=penv,
               timeout=30)
    calls = plugin_calls()
    info("10-age-d-x25519-then-plugin", "%s plugin_ran=%s calls=%s out=%r stderr=%s" % (
        st(p), bool(calls), brief(calls), p.stdout, short(p.stderr, 200)))
    p = r.age_([b"-d", b"-i", b"-", b"--", os.fsencode(f_small)], plug_line + b"\n" + key_a + b"\n", env=penv,
               timeout=30)
    calls = plugin_calls()
    info("10-age-d-plugin-then-x25519", "%s plugin_ran=%s calls=%s out=%r stderr=%s" % (
        st(p), bool(calls), brief(calls), p.stdout, short(p.stderr, 200)))
    p = r.keygen_([b"-y"], plug_line + b"\n", env=penv, timeout=30)
    calls = plugin_calls()
    info("10-keygen-y-plugin-on-PATH", "%s plugin_ran=%s calls=%s stdout=%r stderr=%s" % (
        st(p), bool(calls), brief(calls), p.stdout, short(p.stderr, 200)))
    p = r.keygen_([b"-y"], plug_line + b"\n", timeout=30)
    calls = plugin_calls()
    info("10-keygen-y-plugin-no-PATH", "%s plugin_ran=%s stdout=%r stderr=%s" % (
        st(p), bool(calls), p.stdout, short(p.stderr, 200)))

    # 11. Post-quantum identities.
    try:
        key_pq, rcp_pq, rcp_pq_err, kp = keygen(r, [b"-pq"])
    except Exception as e:  # noqa: BLE001
        info("11-keygen-pq", "failed: %s" % e)
    else:
        info("11-keygen-pq", "exit=%s key=%s...(%d chars) recipient=%s...(%d chars) stderr_matches=%s" % (
            kp.returncode, key_pq[:24].decode(), len(key_pq), rcp_pq[:12].decode(), len(rcp_pq), rcp_pq == rcp_pq_err))
        p = r.keygen_([b"-y"], key_pq + b"\n")
        info("11-keygen-y-pq", "%s equal=%s stdout_len=%d stderr=%s" % (
            st(p), p.stdout == rcp_pq + b"\n", len(p.stdout), short(p.stderr)))
        pe = r.age_([b"-e", b"-r", rcp_pq], b"pq\nvalue")
        fpq = write(S("pq.age"), pe.stdout)
        p = dec(fpq, key_pq)
        info("11-age-d-pq-own-file", "encrypt exit=%s ct_len=%d; decrypt %s out=%r stderr=%s" % (
            pe.returncode, len(pe.stdout), st(p), p.stdout, short(p.stderr)))
        p = dec(f_small, key_pq)
        info("11-age-d-pq-on-x25519-file", "%s stdout_len=%d stderr=%s" % (st(p), len(p.stdout), short(p.stderr)))
        p = dec(fpq, key_a)
        info("11-age-d-x25519-on-pq-file", "%s stdout_len=%d stderr=%s" % (st(p), len(p.stdout), short(p.stderr)))

    failed = [n for v, n, _ in RESULTS if v == "FAIL"]
    print("%d checks, %d failed%s, %d info" % (sum(v != "info" for v, _, _ in RESULTS), len(failed),
                                                (" (" + ", ".join(failed) + ")") if failed else "",
                                                sum(v == "info" for v, _, _ in RESULTS)))
    if not a.keep:
        remove_tree(scratch)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
