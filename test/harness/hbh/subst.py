"""Behaviour of every harness substitute (run by hb-rec, never imported by the harness).

Invocation: python -I -B subst.py <record path> <script path> <args...>

The substitute's directory layout is <sub>/bin/<tool>; its configuration is
<sub>/config.json; the substitute clipboard is <sub>/clipboard. A substitute
that receives a secret or a key records a digest and a length, never the bytes;
only the substitute clipboard holds a value. Outcomes go to <record>.out.
"""

import hashlib
import json
import os
import signal
import subprocess
import sys
import time


def sha(data):
    return hashlib.sha256(data).hexdigest()


T_START = time.time()


def main():
    record, script, args = sys.argv[1], sys.argv[2], [os.fsencode(a) for a in sys.argv[3:]]
    sub = os.path.dirname(os.path.dirname(script))
    tool = os.path.basename(script)
    out = {"tool": tool}

    inherited = read_record(record)
    # Python changed SIGINT and SIGPIPE at start-up: give them back what was inherited,
    # so that the substitute dies of these signals the way a real tool would.
    for signum in (signal.SIGINT, signal.SIGPIPE):
        signal.signal(signum, signal.SIG_IGN if inherited["sig"].get(int(signum)) == "ign" else signal.SIG_DFL)

    config = load_json(os.path.join(sub, "config.json"), {})
    call = claim_call(sub, tool)
    out["call"] = call
    step = age_step(tool, args)
    if step:
        out["step"] = step
    action = pick_action(config, tool, call, step)
    out["action"] = action

    def finish(code, **extra):
        out.update(extra)
        out["exit"] = code
        out["t_start"] = T_START
        out["t_end"] = time.time()
        write_out(record, out)
        sys.stdout.flush()
        os._exit(code)

    term_exit = action.get("term_exit")
    if term_exit is not None:
        # A tool that, asked to stop, waits a moment and then reports success (t0 of a cleaner's start).
        def on_term(signum, frame):
            time.sleep(term_exit.get("after_ms", 0) / 1000.0)
            out.update(exit=term_exit.get("code", 0), term_exit=True, t_end=time.time())
            write_out(record, out)
            os._exit(term_exit.get("code", 0))
        signal.signal(signal.SIGTERM, on_term)
    hold = action.get("hold")
    if hold:
        do_hold(sub, hold, call, out, record)
    if action.get("delay_ms"):
        # A slow tool (the cleaner's bound, CL4): wait, then behave as configured.
        time.sleep(action["delay_ms"] / 1000.0)

    kind = action.get("do", "normal")
    if kind == "signal":
        write_out(record, dict(out, signal=action["sig"]))
        os.kill(os.getpid(), action["sig"])
        time.sleep(5)
        os._exit(99)
    if kind in ("hang", "hang_ignore_term"):
        if kind == "hang_ignore_term":
            for s in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
                signal.signal(s, signal.SIG_IGN)
        write_out(record, dict(out, hanging=True))
        while True:
            time.sleep(3600)

    if tool.startswith("age-plugin-"):
        finish(1)
    if tool == "hb-stub":
        finish(0)
    if tool in ("age", "age-keygen"):
        run_age(config, tool, args, action, inherited, finish)
    if tool == "fzf":
        run_fzf(action, finish)
    role = clipboard_role(tool, args)
    if role is None:
        finish(127, error="unknown substitute")
    clip = os.path.join(sub, "clipboard")
    if role == "read":
        if kind == "exit":
            finish(action["code"])
        if kind == "output_hex":
            data = bytes.fromhex(action["hex"])
        else:
            data = read_file(clip)
        sys.stdout.buffer.write(data)
        # "output_exit": the content is printed, but the tool reports failure.
        finish(action.get("code", 1) if kind == "output_exit" else 0, role="read", out_len=len(data),
               out_sha256=sha(data))
    # writer
    if kind == "exit_unread":
        finish(action.get("code", 0), role="write", unread=True)
    data = sys.stdin.buffer.read()
    out.update(role="write", in_len=len(data), in_sha256=sha(data))
    if kind == "exit":
        finish(action["code"])
    tmp = clip + ".new.%d" % os.getpid()
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, clip)
    with open(os.path.join(sub, "clipboard.log"), "ab") as f:
        f.write(json.dumps({"t": time.time(), "pid": os.getpid(), "len": len(data), "sha256": sha(data)}).encode() + b"\n")
    if kind == "fork_clean_env":
        # A background process that keeps the binary's session and process group
        # but carries none of the run's environment markers (SAFE-7 control).
        pid = os.fork()
        if pid == 0:
            os.execve(sys.executable, [sys.executable, "-I", "-c", "import time; time.sleep(%d)" % action.get("seconds", 30)], {})
        out["background_pid"] = pid
    if kind == "fork_keep":
        # Like wl-copy and xclip: a background process that keeps the inherited
        # descriptors while the foreground process exits at once.
        pid = os.fork()
        if pid == 0:
            os.setsid() if action.get("setsid") else None
            time.sleep(action.get("seconds", 2))
            os._exit(0)
        out["background_pid"] = pid
    finish(action.get("code", 0))


def clipboard_role(tool, args):
    if tool in ("pbpaste", "wl-paste"):
        return "read"
    if tool in ("pbcopy", "wl-copy"):
        return "write"
    if tool == "xclip":
        return "read" if (b"-out" in args or b"-o" in args) else "write"
    if tool == "xsel":
        return "read" if (b"--output" in args or b"-o" in args) else "write"
    return None


def run_fzf(action, finish):
    if action.get("do") == "raw_unread":
        # Answer without reading the list (C7): output first, then exit.
        sys.stdout.buffer.write(bytes.fromhex(action["hex"]))
        finish(action.get("code", 0), unread=True)
    data = sys.stdin.buffer.read()
    lines = data.split(b"\n")
    if lines and lines[-1] == b"":
        lines.pop()
    info = {"in_len": len(data), "in_sha256": sha(data), "lines_hex": [l.hex() for l in lines]}
    kind = action.get("do", "select_index")
    if kind == "exit":
        finish(action["code"], **info)
    if kind == "raw":
        sys.stdout.buffer.write(bytes.fromhex(action["hex"]))
        finish(action.get("code", 0), **info)
    chosen = None
    if kind == "select_index":
        idx = action.get("index", 0)
        chosen = lines[idx] if idx < len(lines) else None
    elif kind == "select_name":
        want = bytes.fromhex(action["name_hex"])
        for line in lines:
            if line.split(b"\t", 1)[0] == want:
                chosen = line
                break
    if chosen is None:
        finish(1, **info)
    sys.stdout.buffer.write(chosen + b"\n")
    finish(0, chosen_hex=chosen.hex(), **info)


def run_age(config, tool, args, action, inherited, finish):
    real = config.get("real_" + tool.replace("-", "_"))
    data = sys.stdin.buffer.read()
    info = {"in_len": len(data), "in_sha256": sha(data)}
    kind = action.get("do", "pass")
    if kind == "exit":
        finish(action["code"], **info)
    if kind == "exit0_garbage":
        sys.stdout.buffer.write(b"garbage that is not an age file\n")
        finish(0, **info)
    if kind == "delay_pass":
        time.sleep(action["ms"] / 1000.0)
    if kind == "exit0_other_payload" and b"-e" in args and data:
        data = data[:-1]
        info["altered"] = True
    if not real:
        finish(127, error="no real tool configured", **info)
    env = dict(item.split(b"=", 1) for item in inherited["env"] if b"=" in item)
    proc = subprocess.run([real] + args, input=data, stdout=subprocess.PIPE, env=env)
    sys.stdout.buffer.write(proc.stdout)
    sys.stdout.flush()
    if proc.returncode < 0:
        write_out(record_path_of(), dict(info, passthrough_signal=-proc.returncode))
        signal.signal(-proc.returncode, signal.SIG_DFL)
        os.kill(os.getpid(), -proc.returncode)
    finish(proc.returncode, out_len=len(proc.stdout), out_sha256=sha(proc.stdout), **info)


def record_path_of():
    return sys.argv[1]


def do_hold(sub, label, call, out, record):
    holding = os.path.join(sub, "holding", "%s.%d" % (label, os.getpid()))
    release = os.path.join(sub, "release", label)
    write_out(record, dict(out, holding=label))
    with open(holding, "wb"):
        pass
    deadline = time.monotonic() + 120
    while not os.path.exists(release):
        if time.monotonic() > deadline:
            os._exit(98)
        time.sleep(0.01)


def claim_call(sub, tool):
    calls = os.path.join(sub, "calls")
    n = 1
    while True:
        try:
            fd = os.open(os.path.join(calls, "%s.%d" % (tool, n)), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            os.close(fd)
            return n
        except FileExistsError:
            n += 1


def age_step(tool, args):
    """Which step of the port an age call is: encrypt, verify (a decrypt of
    the port's temporary file, P1), decrypt; for age-keygen generate or
    recipient. None for other tools."""
    if tool == "age":
        if b"-e" in args:
            return "encrypt"
        if args and os.path.basename(args[-1]).startswith(b".hb-new-"):
            return "verify"
        return "decrypt"
    if tool == "age-keygen":
        return "recipient" if b"-y" in args else "generate"
    return None


def pick_action(config, tool, call, step=None):
    """The action for this call: by step if the tool's spec names the step
    (each step numbers its own calls), else by the tool's call number."""
    tools = config.get("tools", {})
    spec = tools.get(tool)
    if spec is None and tool.startswith("age-plugin-"):
        spec = tools.get("age-plugin-*")
    if spec is None:
        return {}
    if step and step in spec.get("steps", {}):
        spec = spec["steps"][step]
        call = step_call(tool, step)
    return spec.get("calls", {}).get(str(call), spec.get("default", {}))


def step_call(tool, step):
    sub = os.path.dirname(os.path.dirname(sys.argv[2]))
    return claim_call(sub, "%s.%s" % (tool, step))


def read_record(path):
    rec = {"env": [], "sig": {}}
    with open(path, "rb") as f:
        for line in f:
            parts = line.split()
            if not parts:
                continue
            if parts[0] == b"env":
                rec["env"].append(bytes.fromhex(parts[1].decode()) if len(parts) > 1 else b"")
            elif parts[0] == b"sig":
                rec["sig"][int(parts[1])] = parts[2].decode()
    return rec


def read_file(path):
    try:
        with open(path, "rb") as f:
            return f.read()
    except FileNotFoundError:
        return b""


def load_json(path, default):
    try:
        with open(path, "rb") as f:
            return json.load(f)
    except FileNotFoundError:
        return default


def write_out(record, data):
    tmp = record + ".out.tmp"
    with open(tmp, "w") as f:
        json.dump(data, f)
    os.replace(tmp, record + ".out")


if __name__ == "__main__":
    main()
