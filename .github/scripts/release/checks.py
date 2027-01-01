"""Structural checks of an unpacked himitsu-bako release archive (or a mise installation of one).

  python3 checks.py --root DIR --os macos|linux --arch arm64|x64 --version X.Y.Z [--forbid TEXT ...]

Checked, each reported on its own line, any failure making the exit status 1:
- the layout: the launcher alone in bin/, the program and exactly the expected tools in libexec/,
  the notices, licence texts and sources in licenses/; only regular files and directories (no symbolic
  links, devices or pipes); no set-id or group/world-writable modes; the executable bit on the
  executables only;
- every executable is built for the target: Mach-O or ELF, 64-bit, the target's CPU, a single
  architecture;
- the native part: a source that has one is linked with macOS's LocalAuthentication, on Linux with nothing of it, and
  no program holds the stand-in of the test builds;
- linkage: on macOS only libraries of the operating system (/usr/lib, /System/Library), no
  run-path entries, a minimum macOS no later than the one the archives promise, and a valid
  signature where Apple silicon requires one; on Linux fully static executables (no interpreter,
  no shared library needed);
- components: everything inside an executable has its notice and, where needed, its source, and
  nothing else has a notice (components.py);
- no /nix/store path and no --forbid text (build directories) in any file outside licenses/sources;
- versions: the program, through the launcher and directly, and each bundled tool;
- relocation: the tree copied to a path with spaces runs, through the launcher, a chain of
  symbolic links to it and a relative path, with an empty environment; an installation directory
  with ':' is refused rather than resolved to tools elsewhere.
"""

import argparse
import os
import re
import shutil
import stat
import struct
import subprocess
import sys
import tarfile
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.dont_write_bytecode = True
import components  # noqa: E402
import readers  # noqa: E402

TOOLS = {
    "macos": ["age", "age-keygen", "fzf"],
    "linux": ["age", "age-keygen", "fzf", "wl-copy", "wl-paste", "xclip"],
}
# How each tool prints its version, and the component whose notice names it.
VERSION_OPTION = {
    "age": ("--version", "age"),
    "age-keygen": ("--version", "age"),
    "fzf": ("--version", "fzf"),
    "wl-copy": ("--version", "wl-clipboard"),
    "wl-paste": ("--version", "wl-clipboard"),
    "xclip": ("-version", "xclip"),
}
MACOS_MINIMUM = (12, 0)

failures = []


def check(ok, what, detail=""):
    print("%-4s %s%s" % ("ok" if ok else "FAIL", what, (": " + detail) if detail else ""))
    if not ok:
        failures.append(what)
    return ok


def run(argv, env=None, cwd=None, timeout=60):
    p = subprocess.run(argv, env=env if env is not None else {}, cwd=cwd, stdin=subprocess.DEVNULL,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
    return p.returncode, p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")


# ---------------------------------------------------------------- binary headers

def macho_info(path):
    with open(path, "rb") as f:
        head = f.read(32)
    if len(head) < 32:
        return None
    magic = struct.unpack("<I", head[:4])[0]
    if magic in (0xCAFEBABE, 0xBEBAFECA):
        return ("fat", None)
    if magic != 0xFEEDFACF:
        return None
    cputype = struct.unpack("<i", head[4:8])[0]
    return ("macho", {0x0100000C: "arm64", 0x01000007: "x64"}.get(cputype, hex(cputype)))


def elf_info(path):
    """(arch, interp, needed) of a 64-bit little-endian ELF executable, or None."""
    with open(path, "rb") as f:
        data = f.read()
    if data[:4] != b"\x7fELF" or data[4] != 2 or data[5] != 1:
        return None
    machine = struct.unpack_from("<H", data, 18)[0]
    arch = {0xB7: "arm64", 0x3E: "x64"}.get(machine, hex(machine))
    phoff = struct.unpack_from("<Q", data, 32)[0]
    phentsize, phnum = struct.unpack_from("<HH", data, 54)
    interp, dynamic = None, None
    for i in range(phnum):
        p_type, _, p_offset, p_vaddr, _, p_filesz = struct.unpack_from("<IIQQQQ", data, phoff + i * phentsize)
        if p_type == 3:
            interp = data[p_offset:p_offset + p_filesz].rstrip(b"\0").decode()
        elif p_type == 2:
            dynamic = (p_offset, p_filesz)
    needed = 0
    if dynamic:
        off, size = dynamic
        for j in range(0, size, 16):
            tag = struct.unpack_from("<q", data, off + j)[0]
            if tag == 0:
                break
            if tag == 1:
                needed += 1
    return arch, interp, needed


def macos_linkage(path):
    rc, out, err = run(["/usr/bin/otool", "-L", path], env=dict(os.environ))
    libs = [ln.strip().split(" (")[0] for ln in out.splitlines()[1:] if ln.strip()]
    rc2, load, _ = run(["/usr/bin/otool", "-l", path], env=dict(os.environ))
    rpaths, minos, cmd = [], None, None
    lines = load.splitlines()
    for i, ln in enumerate(lines):
        s = ln.strip()
        if s.startswith("cmd "):
            cmd = s.split()[1]
        elif cmd == "LC_RPATH" and s.startswith("path "):
            rpaths.append(s.split()[1])
        elif cmd == "LC_BUILD_VERSION" and s.startswith("minos "):
            minos = tuple(int(x) for x in s.split()[1].split("."))
        elif cmd == "LC_VERSION_MIN_MACOSX" and s.startswith("version "):
            minos = tuple(int(x) for x in s.split()[1].split("."))
    return rc == 0 and rc2 == 0, libs, rpaths, minos


# ---------------------------------------------------------------- checks

def check_layout(root, target_os, ignore_dotfiles=False):
    tools = TOOLS[target_os]
    bin_entries = sorted(os.listdir(os.path.join(root, "bin")))
    check(bin_entries == ["himitsu-bako"], "bin/ holds the launcher only", " ".join(bin_entries))
    libexec = os.path.join(root, "libexec", "himitsu-bako")
    check(sorted(os.listdir(libexec)) == ["himitsu-bako", "tools"], "libexec/himitsu-bako holds the program and tools/",
          " ".join(sorted(os.listdir(libexec))))
    have = sorted(os.listdir(os.path.join(libexec, "tools")))
    check(have == sorted(tools), "bundled tools are exactly %s" % " ".join(tools), " ".join(have))
    top = sorted(n for n in os.listdir(root) if not (ignore_dotfiles and n.startswith(".")))
    check(top == ["bin", "libexec", "licenses"], "top level is bin/, libexec/, licenses/", " ".join(top))

    executables = {os.path.join("bin", "himitsu-bako"), os.path.join("libexec", "himitsu-bako", "himitsu-bako")}
    executables |= {os.path.join("libexec", "himitsu-bako", "tools", t) for t in tools}
    odd, modes = [], []
    for dirpath, dirnames, filenames in os.walk(root):
        if ignore_dotfiles and dirpath == root:
            dirnames[:] = [d for d in dirnames if not d.startswith(".")]
            filenames = [f for f in filenames if not f.startswith(".")]
        for name in dirnames + filenames:
            full = os.path.join(dirpath, name)
            rel = os.path.relpath(full, root)
            st = os.lstat(full)
            if stat.S_ISLNK(st.st_mode) or not (stat.S_ISREG(st.st_mode) or stat.S_ISDIR(st.st_mode)):
                odd.append(rel)
                continue
            mode = stat.S_IMODE(st.st_mode)
            if mode & (stat.S_ISUID | stat.S_ISGID | stat.S_ISVTX | stat.S_IWGRP | stat.S_IWOTH):
                modes.append("%s %o" % (rel, mode))
            if stat.S_ISREG(st.st_mode):
                is_x = bool(mode & stat.S_IXUSR)
                if is_x != (rel in executables):
                    modes.append("%s %o (executable bit %s)" % (rel, mode, "set" if is_x else "missing"))
    check(not odd, "only regular files and directories (no links, devices, pipes)", " ".join(odd))
    check(not modes, "plain modes, executable bit on the executables only", "; ".join(modes))
    return sorted(executables - {os.path.join("bin", "himitsu-bako")})


def check_components(root, platform):
    """Every component inside an executable has its notice and, where needed, its source; no other
    has. Returns the version of each component noticed."""
    try:
        found, number = components.check(root, platform)
        inside, notices = components.read_archive(root)[:2]
    except (OSError, ValueError) as e:
        check(False, "the notices are readable", str(e))
        return {}
    # What an upstream executable says about itself is read again here, from the archive's own copy.
    tools = os.path.join(root, "libexec", "himitsu-bako", "tools")
    for exe in ("age", "age-keygen", "fzf"):
        listed = {(c, v) for e, c, v in inside if e == exe}
        try:
            with open(os.path.join(tools, exe), "rb") as f:
                unlisted = set(readers.embedded_modules(f.read())) - listed
        except (OSError, ValueError) as e:
            found.append("%s: %s" % (exe, e))
            continue
        if unlisted:
            found.append("%s has %s inside, which OBSERVED.tsv does not list" % (exe, sorted(unlisted)))
    check(not found, "%d components, each with its notice and the source it needs" % number, "; ".join(found))
    for name in ("NOTICE.md", "BUILD-INFO.txt"):
        check(components.holds_text(os.path.join(root, "licenses", name)), "licenses/%s present" % name)
    return {n[0]: n[1] for n in notices}


def check_binaries(root, target_os, target_arch, executables):
    for rel in executables:
        path = os.path.join(root, rel)
        if target_os == "macos":
            info = macho_info(path)
            check(info == ("macho", target_arch), "%s: Mach-O 64-bit %s, one architecture" % (rel, target_arch), str(info))
            ok, libs, rpaths, minos = macos_linkage(path)
            foreign = [x for x in libs if not (x.startswith("/usr/lib/") or x.startswith("/System/Library/"))]
            check(ok and not foreign, "%s: links system libraries only" % rel, " ".join(foreign or libs))
            check(not rpaths, "%s: no run-path entries" % rel, " ".join(rpaths))
            check(minos is not None and minos <= MACOS_MINIMUM,
                  "%s: minimum macOS %s, at most %s" % (rel, ".".join(map(str, minos or ())),
                                                       ".".join(map(str, MACOS_MINIMUM))))
            rc, out, err = run(["/usr/bin/codesign", "--verify", "--strict", path], env=dict(os.environ))
            if target_arch == "arm64":
                check(rc == 0, "%s: valid code signature (required on Apple silicon)" % rel, err.strip())
            else:
                print("info %s: code signature: %s" % (rel, "valid" if rc == 0 else err.strip() or "none"))
        else:
            info = elf_info(path)
            check(info is not None and info[0] == target_arch, "%s: ELF 64-bit %s" % (rel, target_arch), str(info))
            check(info is not None and info[1] is None and info[2] == 0,
                  "%s: static (no interpreter, no shared library)" % rel,
                  "" if info is None else "interpreter %s, %d needed" % (info[1], info[2]))


# What the stand-in for the Secure Enclave in test builds carries (test/substitute/Enclave.hs).
STAND_IN = b"HB-SUBSTITUTE-ENCLAVE"


def native_part(target_os, program, source_names):
    """What is wrong with the program's native part, as a list of sentences. program: the executable's bytes;
    source_names: the files of the program's source that the archive carries."""
    found = ["the stand-in of a test build is inside"] if STAND_IN in program else []
    linked = b"/LocalAuthentication.framework/" in program
    expected = target_os == "macos" and any(n.endswith("/cbits/enclave.m") for n in source_names)
    if linked != expected:
        found.append("LocalAuthentication is %slinked" % ("" if linked else "not "))
    if target_os != "macos" and b"hb_enclave" in program:
        found.append("a function of the native part is inside")
    return found


def check_native_part(root, target_os, version):
    source = os.path.join(root, "licenses", "sources", "himitsu-bako", "himitsu-bako-%s.tar.gz" % version)
    try:
        with tarfile.open(source) as t:
            names = t.getnames()
        with open(os.path.join(root, "libexec", "himitsu-bako", "himitsu-bako"), "rb") as f:
            found = native_part(target_os, f.read(), names)
    except (OSError, tarfile.TarError) as e:
        found = [str(e)]
    check(not found, "the native part is the one that the source has", "; ".join(found))


def check_strings(root, forbid):
    """The sources the archive carries are others' texts and the packaging scripts; they are not run."""
    sources = os.path.join(root, "licenses", "sources")
    needles = [b"/nix/store/"] + [t.encode() for t in forbid if t]
    hits = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if os.path.join(dirpath, d) != sources]
        for name in filenames:
            full = os.path.join(dirpath, name)
            with open(full, "rb") as f:
                data = f.read()
            for n in needles:
                if n in data:
                    hits.append("%s contains %r" % (os.path.relpath(full, root), n.decode()))
    check(not hits, "no /nix/store or build directory path in any file", "; ".join(hits[:20]))


def check_versions(root, target_os, version, noticed):
    want = "himitsu-bako %s" % version
    exe = os.path.join(root, "libexec", "himitsu-bako", "himitsu-bako")
    rc, out, err = run([exe, "--version"])
    check(rc == 0 and out.strip() == want, "program --version: %s" % want, repr((rc, out.strip(), err.strip())))
    launcher = os.path.join(root, "bin", "himitsu-bako")
    rc, out, err = run([launcher, "--version"])
    check(rc == 0 and out.strip() == want, "launcher --version, empty environment", repr((rc, out.strip(), err.strip())))
    rc, out, err = run([launcher, "--help"], env={"PATH": "/usr/bin:/bin"})
    check(rc == 0 and err.startswith("Usage: himitsu-bako "), "launcher --help", repr((rc, err[:80])))
    tools = os.path.join(root, "libexec", "himitsu-bako", "tools")
    for t in TOOLS[target_os]:
        option, component = VERSION_OPTION[t]
        expect = noticed.get(component)
        rc, out, err = run([os.path.join(tools, t), option], env={"PATH": "/usr/bin:/bin"})
        text = (out + err).strip()
        check(rc == 0 and expect is not None and re.search(r"(?<![\d.])" + re.escape(expect) + r"(?![\d.])", text),
              "%s %s reports the version of its notice, %s" % (t, option, expect), text[:120])


def check_relocation(root, version):
    want = "himitsu-bako %s" % version
    tmp = tempfile.mkdtemp(prefix="hb-relocate.")
    try:
        moved = os.path.join(tmp, "moved copy", "himitsu bako")
        shutil.copytree(root, moved, symlinks=True)
        launcher = os.path.join(moved, "bin", "himitsu-bako")
        rc, out, err = run([launcher, "--version"])
        check(rc == 0 and out.strip() == want, "relocated to a path with spaces", repr((rc, out.strip(), err.strip())))
        rc, out, err = run(["./bin/himitsu-bako", "--version"], cwd=moved)
        check(rc == 0 and out.strip() == want, "started through a relative path", repr((rc, out.strip(), err.strip())))
        links = os.path.join(tmp, "links")
        os.makedirs(os.path.join(links, "a"))
        os.symlink(launcher, os.path.join(links, "a", "hb-abs"))
        os.symlink(os.path.join("a", "hb-abs"), os.path.join(links, "hb-rel"))
        rc, out, err = run([os.path.join(links, "hb-rel"), "--version"])
        check(rc == 0 and out.strip() == want, "started through a chain of symbolic links",
              repr((rc, out.strip(), err.strip())))
        bad = os.path.join(tmp, "with:colon")
        shutil.copytree(root, bad, symlinks=True)
        rc, out, err = run([os.path.join(bad, "bin", "himitsu-bako"), "--version"])
        check(rc == 127 and "must not contain ':'" in err, "installation directory with ':' refused",
              repr((rc, out.strip(), err.strip())))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True)
    ap.add_argument("--os", required=True, choices=("macos", "linux"))
    ap.add_argument("--arch", required=True, choices=("arm64", "x64"))
    ap.add_argument("--version", required=True)
    ap.add_argument("--forbid", action="append", default=[])
    ap.add_argument("--ignore-top-dotfiles", action="store_true",
                    help="an installation: the installer's own dot files at the top are not the archive's")
    a = ap.parse_args()
    root = os.path.abspath(a.root)
    print("== layout")
    executables = check_layout(root, a.os, a.ignore_top_dotfiles)
    print("== components")
    noticed = check_components(root, "%s_%s" % (a.os, a.arch))
    print("== binaries")
    check_binaries(root, a.os, a.arch, executables)
    check_native_part(root, a.os, a.version)
    print("== strings")
    check_strings(root, a.forbid)
    print("== versions")
    check_versions(root, a.os, a.version, noticed)
    print("== relocation")
    check_relocation(root, a.version)
    print("checks: %d failed" % len(failures))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
