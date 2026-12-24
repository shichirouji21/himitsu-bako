"""How often a signal to an idle command is without effect (docs/maintainer.md, the runtime's options).

  python3 -I -B idle.py --rec R --python P --age-dir A --binary BIN --work DIR [--minutes 30] [--at-once 30]

Run by hand on macOS, when the pinned GHC changes; no gate runs it. On Intel Macs, which are not supported any more, the
program without the option -I0 left about one signal in 1,000 without effect, and 20,000 signals without a case, half an
hour on a hosted runner, meant something. On Apple silicon it was seen once: a case shows that the fault is back, and
"none" says little however long it runs.

Class S: every command gets an environment built from nothing and a throwaway store, and SAFE-4 is checked before it
starts, so that no clipboard tool but the harness's substitutes can be reached. Commands are started in batches, one
batch waiting at the save prompt, the next with its clipboard writer held. Each command is sent SIGHUP once it has
been idle for the time drawn for it (0.1, 0.6 or 2 s). One that has not ended after 3 s counts as without effect; it is
then stopped and continued, which showed in every case so far that the signal was held and not lost. Prints the
counts by what the command waited for and how long it had been idle. Exit status 1 when any signal was without
effect, 2 when a command did something else or the run was refused.
"""

from __future__ import annotations

import argparse
import os
import select
import signal
import subprocess
import sys
import time
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from hbh import core, fixtures, procs, sandbox  # noqa: E402

PROMPT = b"Secret name: "
HELD = {tool: {"default": {"hold": "held"}} for tool in ("pbcopy", "wl-copy", "xclip", "xsel")}


def make_root(work: str, i: int, tools: sandbox.Tools, ident, binary: str) -> tuple[sandbox.Root, str]:
    root = sandbox.fresh_root(work, "idle-%03d" % i)
    os.makedirs(root.p("store", "secrets"), mode=0o700)
    files = {"identity.txt": ident.file_bytes, "recipient.txt": ident.recipient + b"\n",
             "secrets/secret.Idle0001.age": fixtures.encrypt(tools, ident.recipient, fixtures.payload(b"alpha", b"made-up value"))}
    for name, data in files.items():
        with open(root.p("store", name), "wb") as f:
            f.write(data)
        os.chmod(root.p("store", name), 0o600)
    sandbox.install_substitutes(root, tools)
    sandbox.write_config(root, tools, HELD)
    return root, core.stage_binary(root, binary)


def begin(kind: str, root: sandbox.Root, exe: str, tools: sandbox.Tools) -> subprocess.Popen:
    """Start one command and return when it waits: at its prompt, or for the held clipboard writer."""
    holding = root.p("sub", "holding")
    for d in ("records", "calls", "holding", "release"):
        for n in os.listdir(root.p("sub", d)):
            os.remove(root.p("sub", d, n))
    env, cwd = sandbox.base_env(root, tools), root.p("cwd")
    sandbox.safe4_check(root, tools, env, os.fsencode(cwd))
    argv = [b"himitsu-bako", b"-s"] if kind == "prompt" else [b"himitsu-bako", b"--timeout=0", b"alpha"]
    p = procs.start(argv, executable=exe, env=env, cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE, start_new_session=True)
    said, end = b"", time.monotonic() + 30
    while time.monotonic() < end and p.poll() is None and not (said.endswith(PROMPT) if kind == "prompt" else os.listdir(holding)):
        if select.select([p.stderr], [], [], 0.005)[0]:
            said += os.read(p.stderr.fileno(), 4096)
    return p


def finish(p: subprocess.Popen) -> None:
    """End what is left of one command's session, the held writer included."""
    try:
        os.killpg(p.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):  # macOS answers EPERM for a group of zombies
        pass
    p.wait()
    p.stdin.close()
    p.stderr.close()


def ended(ps: list, until: float) -> bool:
    while any(p.poll() is None for p in ps) and time.monotonic() < until:
        time.sleep(0.005)
    return all(p.poll() is not None for p in ps)


def main() -> int:
    ap = argparse.ArgumentParser()
    for name in ("--rec", "--python", "--age-dir", "--binary", "--work"):
        ap.add_argument(name, required=True)
    ap.add_argument("--minutes", type=float, default=30)
    ap.add_argument("--at-once", type=int, default=30)
    a = ap.parse_args()
    tools = sandbox.Tools(rec=a.rec, python=a.python, age_dir=a.age_dir)
    os.makedirs(a.work, mode=0o700, exist_ok=True)
    work = sandbox.invocation_dir(a.work, "idle")
    ident = fixtures.new_identity(tools)
    roots = [make_root(work, i, tools, ident, a.binary) for i in range(a.at_once)]
    count, other, batch, stop = Counter(), Counter(), 0, time.monotonic() + a.minutes * 60
    while time.monotonic() < stop:
        kind, idle = ("prompt", "tool")[batch % 2], (0.1, 0.6, 2.0)[batch // 2 % 3]
        batch += 1
        waiting, sent = [], []
        try:
            for root, exe in roots:
                p = begin(kind, root, exe, tools)
                waiting.append((p, time.monotonic()))
                sent += send_due(waiting, idle)
            while waiting:
                time.sleep(0.002)
                sent += send_due(waiting, idle)
            ended([p for p, _ in sent], time.monotonic() + 3)
            for p, how_long in sent:
                key = (kind, "under 0.25 s" if how_long < 0.25 else "0.25 s or more")
                count[key + ("sent",)] += 1
                if p.poll() is None:
                    count[key + ("without effect",)] += 1
                    p.send_signal(signal.SIGSTOP)
                    time.sleep(0.05)
                    p.send_signal(signal.SIGCONT)
                    released = ended([p], time.monotonic() + 2) and p.returncode == -signal.SIGHUP
                    count[key + ("released by a stop and continue",)] += released
                elif p.returncode != -signal.SIGHUP:
                    other["%s: status %d" % (kind, p.returncode)] += 1
        finally:
            for p, _ in waiting + sent:
                finish(p)
    for root, _ in roots:
        sandbox.remove_tree(root.path)
    for kind in ("prompt", "tool"):
        for how_long in ("under 0.25 s", "0.25 s or more"):
            print("%-7s idle %-15s sent %6d, without effect %4d, of these released by a stop and continue %4d" % (
                kind, how_long, *(count[(kind, how_long, x)] for x in ("sent", "without effect", "released by a stop and continue"))))
    for what, n in sorted(other.items()):
        print("NOT EXPECTED %s, %d times" % (what, n))
    return 2 if other else 1 if any(n for k, n in count.items() if k[2] == "without effect") else 0


def send_due(waiting: list, idle: float) -> list:
    """Signal every command that has waited long enough; moves it out of `waiting`, with the time it was idle."""
    due = [(p, since) for p, since in waiting if time.monotonic() - since >= idle]
    out = []
    for p, since in due:
        waiting.remove((p, since))
        out.append((p, time.monotonic() - since))
        if p.poll() is None:
            p.send_signal(signal.SIGHUP)
    return out


if __name__ == "__main__":
    try:
        sys.exit(main())
    except sandbox.Refusal as e:
        print("refused, nothing was measured: %s" % e)
        sys.exit(2)
