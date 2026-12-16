"""E2: a mechanical check of Haskell sources against the plan's structural
rules (section 5.4: R1 files, R2 processes, R3 signals, R4 locations) and the
purity rules for core modules.

  python3 -I -B check.py PROFILE.json FILE...

The profile names, per module (by its `module` line), what it may do:
  core: true              -> may import only `core_imports`, export no IO, use no unsafe escape
  files: true             -> the one module of R1 (file and directory effects)
  spawn: "Module.func"    -> the one function of R2 (process starts)
  signals: ["Module.func"]-> where R3 signal sending is allowed
  platform: true          -> may contain platform-conditional code
  secret_types: [...]     -> type names that must have no Show instance and appear in no exception type

The check is lexical: comments are removed, string literals are kept apart
from code, and each top-level binding is attributed to the name that starts
it at column 0. It is meant to catch honest mistakes (plan decision 8), not
code written to evade it.
"""

from __future__ import annotations

import json
import re
import sys

PROCESS_OPS = {"createProcess", "createProcess_", "spawnProcess", "spawnCommand", "readProcess",
               "readProcessWithExitCode", "readCreateProcess", "readCreateProcessWithExitCode",
               "callProcess", "callCommand", "system", "rawSystem", "runCommand", "runProcess",
               "runInteractiveProcess", "runInteractiveCommand", "executeFile", "forkProcess",
               "withCreateProcess", "posix_spawn", "posixSpawn"}
SHELL_OPS = {"shell", "spawnCommand", "callCommand", "runCommand", "runInteractiveCommand", "system"}
FILE_OPS = {"writeFile", "appendFile", "openFile", "withFile", "openBinaryFile", "withBinaryFile",
            "createDirectory", "createDirectoryIfMissing", "removeFile", "removeDirectory",
            "removeDirectoryRecursive", "removePathForcibly", "renameFile", "renamePath", "renameDirectory",
            "copyFile", "copyFileWithMetadata", "setPermissions", "setFileMode", "setOwnerAndGroup",
            "createLink", "createSymbolicLink", "createFileLink", "createDirectoryLink", "removeLink", "rename",
            "openFd", "createFile", "openFileWithMode", "fdToHandle", "openTempFile", "openBinaryTempFile",
            "writeBinaryFile", "createNamedPipe", "createDevice", "touchFile", "setFileTimes",
            "setModificationTime", "setAccessTime", "unlink", "mkdir", "BS.writeFile", "B.writeFile",
            "BS.appendFile", "B.appendFile", "openFdAt", "renameat2"}
SIGNAL_OPS = {"signalProcess", "signalProcessGroup", "raiseSignal", "terminateProcess", "interruptProcessGroupOf",
              "killProcess"}
GROUP_SIGNAL_OPS = {"signalProcessGroup", "interruptProcessGroupOf"}
UNSAFE = {"unsafePerformIO", "unsafeInterleaveIO", "unsafeDupablePerformIO", "unsafeCoerce", "trace", "traceShow",
          "traceM", "traceShowM", "traceIO", "accursedUnutterablePerformIO", "inlinePerformIO"}
HOME_TMP_OPS = {"getHomeDirectory", "getTemporaryDirectory", "getXdgDirectory", "getAppUserDataDirectory",
                "getUserDocumentsDirectory", "getXdgDirectoryList", "getLoginName", "getUserEntryForID",
                "getUserEntryForName", "getEffectiveUserName", "homeDirectory"}
PLATFORM_MARKS = re.compile(r"^\s*#\s*(if|ifdef|ifndef|elif)\b|\bSystem\.Info\b|\bos\s*==|\bdarwin_HOST_OS\b|\blinux_HOST_OS\b|\bmingw32_HOST_OS\b", re.M)
ABS_TOOL_PATH = re.compile(r'"(/(usr|bin|sbin|opt|nix/store|run/current-system|etc/profiles|Applications)[^"]*)"')
FIXED_TMP = re.compile(r'"(/tmp|/var/tmp|/private/tmp|/var/folders)[^"]*"')
NULL_DEVICE = '"/dev/null"'


def strip(src: str) -> tuple[str, list[tuple[int, str]]]:
    """Remove comments; replace string literals by "" in the code and return
    them separately as (line, text)."""
    out, strings = [], []
    i, n, line = 0, len(src), 1
    depth = 0
    while i < n:
        c = src[i]
        if depth:
            if src.startswith("-}", i):
                depth -= 1
                i += 2
                continue
            if src.startswith("{-", i):
                depth += 1
                i += 2
                continue
            if c == "\n":
                out.append("\n")
                line += 1
            i += 1
            continue
        if src.startswith("{-", i):
            depth = 1
            i += 2
            continue
        if src.startswith("--", i) and (i + 2 >= n or src[i + 2] in "- \t\n" or src[i + 2].isalnum()):
            # a line comment (an operator like --> is rare here; treated as comment)
            j = src.find("\n", i)
            i = n if j < 0 else j
            continue
        if c == '"':
            j = i + 1
            buf = []
            while j < n and src[j] != '"':
                if src[j] == "\\":
                    buf.append(src[j:j + 2])
                    j += 2
                    continue
                if src[j] == "\n":
                    line += 1
                buf.append(src[j])
                j += 1
            strings.append((line, '"' + "".join(buf) + '"'))
            out.append('""')
            i = j + 1
            continue
        if c == "'" and i + 2 < n and (src[i + 2] == "'" or (src[i + 1] == "\\" and "'" in src[i + 2:i + 6])):
            j = src.find("'", i + 2 if src[i + 1] != "\\" else i + 3)
            out.append("' '")
            i = j + 1
            continue
        if c == "\n":
            line += 1
        out.append(c)
        i += 1
    return "".join(out), strings


IDENT = re.compile(r"(?<![\w'.])((?:[A-Z][\w']*\.)*[a-z_][\w']*)")


def bindings(code: str):
    """Yield (line number, top-level binding name, line text)."""
    current = None
    for no, text in enumerate(code.split("\n"), 1):
        if text and not text[0].isspace():
            m = re.match(r"([a-z_][\w']*)\s*(::|[^=]*=|\s*\||$)", text)
            if m and m.group(1) not in ("import", "module", "data", "newtype", "type", "class", "instance",
                                         "deriving", "infixl", "infixr", "infix", "foreign", "where", "default"):
                current = m.group(1)
            elif re.match(r"(data|newtype|type|class|instance|import|module|deriving)\b", text):
                current = None
        yield no, current, text


def check_file(path: str, profile: dict) -> list[str]:
    src = open(path, encoding="utf-8").read()
    code, strings = strip(src)
    m = re.search(r"^module\s+([\w.]+)", code, re.M)
    mod = m.group(1) if m else "Main"
    rules = profile.get("modules", {}).get(mod, {})
    errs = []

    def err(no, msg):
        errs.append("%s:%d: [%s] %s" % (path, no, mod, msg))

    spawn = profile.get("spawn")  # "Module.func"
    signals = set(profile.get("signals", []))
    in_import = False
    for no, binding, text in bindings(code):
        qual = "%s.%s" % (mod, binding)
        # Import lists name operations without using them.
        if text.startswith("import "):
            in_import = True
            continue
        if in_import and text[:1].isspace():
            continue
        in_import = False
        for ident in IDENT.findall(text):
            base = ident.rsplit(".", 1)[-1]
            if ident in UNSAFE or base in ("unsafePerformIO", "unsafeDupablePerformIO", "unsafeInterleaveIO", "unsafeCoerce"):
                err(no, "unsafe escape %s" % ident)
            if base in PROCESS_OPS and qual != spawn:
                err(no, "R2: process start %s outside %s" % (ident, spawn))
            if base in SHELL_OPS and base != "system" or ident == "shell":
                err(no, "R2: shell %s" % ident)
            if base == "system" and ("System.Process" in code or "system" in text.split()):
                err(no, "R2: shell system")
            if base in FILE_OPS and not rules.get("files") and not (qual == spawn and base in ("openFile", "openFd", "withFile", "openBinaryFile")):
                err(no, "R1: file operation %s outside the files module" % ident)
            if base in SIGNAL_OPS and qual not in signals:
                err(no, "R3: signal %s outside %s" % (ident, sorted(signals)))
            if base in GROUP_SIGNAL_OPS:
                err(no, "R3: signal to a process group %s" % ident)
            if base in HOME_TMP_OPS:
                err(no, "R4: home or temporary directory lookup %s" % ident)
        if re.search(r"\bforeign\s+import\b", text):
            err(no, "foreign call")
        if re.search(r"\bsignalProcess\s+\w+\s+(0|\(-1\)|-1)\b", text):
            err(no, "R3: signal to 0 or -1")
    for no, s in strings:
        if ABS_TOOL_PATH.search(s):
            err(no, "R4: absolute tool path %s" % s)
        if FIXED_TMP.search(s):
            err(no, "R4: fixed temporary location %s" % s)
        if s == NULL_DEVICE:
            # the one write-open of the null device belongs to R2's function
            pass
    if PLATFORM_MARKS.search(code) and not rules.get("platform"):
        n = code[:PLATFORM_MARKS.search(code).start()].count("\n") + 1
        err(n, "platform-conditional code outside a module named in the profile")
    if rules.get("core"):
        allowed = set(profile.get("core_imports", []))
        for im in re.findall(r"^import\s+(?:qualified\s+)?([\w.]+)", code, re.M):
            if im not in allowed:
                err(1, "core module imports %s" % im)
        if re.search(r"::[^\n]*\bIO\b", code):
            err(1, "core module mentions IO in a type")
    for t in profile.get("secret_types", []):
        if re.search(r"\bderiving\b[^\n]*\bShow\b", _decl_of(code, t)) or re.search(r"instance\s+Show\s+\(?%s\b" % t, code):
            err(1, "secret type %s has a Show instance" % t)
        if re.search(r"instance\s+Exception\s+\(?\w+", code) and re.search(r"\b%s\b" % t, _exception_decls(code)):
            err(1, "secret type %s appears in an exception type" % t)
    return errs


def _decl_of(code, t):
    m = re.search(r"^(data|newtype)\s+%s\b.*?(?=^\S)" % t, code + "\nx", re.M | re.S)
    return m.group(0) if m else ""


def _exception_decls(code):
    names = re.findall(r"instance\s+Exception\s+\(?(\w+)", code)
    return "".join(_decl_of(code, n) for n in names)


def main(argv):
    profile = json.load(open(argv[1]))
    errs = []
    for f in argv[2:]:
        errs.extend(check_file(f, profile))
    for e in errs:
        print(e)
    print("E2: %d file(s), %d violation(s)" % (len(argv) - 2, len(errs)))
    return 1 if errs else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
