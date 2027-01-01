"""E2: a mechanical check of the Haskell sources against the structural rules
of docs/contract.md (R1 files, R2 processes, R3 signals, R4 locations), the
purity of the core, and that secret types cannot be shown.

  python3 -I -B check.py PROFILE.json [--cabal FILE.cabal] [--native DIR] FILE.hs...

It decides mainly by what a module may import, which a lexical check cannot
see around:

* every module belongs to a class (profile "modules": by module-name
  "pattern", or by "path" pattern for files whose module is Main, such as
  the test suite; paths as given, relative to the repository root);
* a class lists the external modules it may import (a name, or a pattern
  such as `Test.QuickCheck.*`); anything else is a violation, so another
  library offering the same operation is caught;
* an external module that carries capabilities (CAPS below) must be
  imported with an explicit import list (no bare, no `hiding`, qualified or
  not), and the names in the list are checked against what the class may use;
  a capability name used qualified through an import without a list
  (`Prelude.writeFile`, `P.print`) is checked the same way;
* product modules may import only the product modules their class allows;
* no product module re-exports an external module or a capability name;
* lexically, on top: the one process-starting function (R2), where signals
  may be sent and never to a group, 0 or -1 (R3), unsafe escapes and foreign
  declarations and Foreign modules (admitted are the declarations of the
  profile's "foreign_exceptions", each by its exact text, once, in its one
  module and, where a path is given, its one file, with exactly the Foreign
  names they need, each used in one function only), Prelude IO names in core
  modules, `IO` in core modules, absolute tool paths and fixed temporary
  locations (R4), platform-conditional code outside the named modules (CPP,
  System.Info), refusal of the user's question outside its module, functions
  outside the files that the profile's "only_in" names for them, platform
  modules that mention a secret type, and types that hold secret bytes
  (directly or inside another type) having Show or appearing in an exception
  type;
* the Cabal file (--cabal): the profile's "cabal_conditional" is its only
  conditional, word for word, so native code, frameworks and source
  directories are named there and nowhere else; no flag, no other foreign
  source, library, entry point or option for the C compiler or the linker;
* the native source (--native): the directory holds the profile's one file,
  whose words, strings and included headers are exactly those of the profile
  and which has no preprocessor conditional. So a call that is not on the
  list (a log, a file, the environment) is a violation, whatever it is;
* the profile itself: every secret seed is declared in a scanned module, and
  each function the profile names (spawn, signals, write_open_in) is defined
  by its module when that module is scanned. No module at all is a failure.

It is a check against honest mistakes in ordinary Haskell, not against code
written to evade it. Each rule has a plant in plants/, run
by test_plants.py, which asserts the rule's id in the output.
"""

from __future__ import annotations

import fnmatch
import json
import os
import re
import sys

# --------------------------------------------------------------- capabilities
# External module -> capability names (by kind). An import of one of these
# modules needs an explicit list, checked against the importing class.

FILE_WRITE = "file-write"
FILE_READ = "file-read"
PROC = "process"
SIGNAL = "signal"
ENV = "environment"
STD_IO = "std-io"  # handles and the standard streams
HOME_TMP = "home-tmp"
PATH_SEARCH = "path-search"
CWD = "cwd"
IO_TYPE = "io-type"  # the type alone; whoever has std-io has it too

_BS_IO = {"readFile": FILE_READ, "writeFile": FILE_WRITE, "appendFile": FILE_WRITE, "interact": STD_IO,
          "getLine": STD_IO, "getContents": STD_IO, "putStr": STD_IO, "putStrLn": STD_IO, "hGetLine": STD_IO,
          "hGetContents": STD_IO, "hGet": STD_IO, "hGetSome": STD_IO, "hGetNonBlocking": STD_IO, "hPut": STD_IO,
          "hPutStr": STD_IO, "hPutStrLn": STD_IO, "hPutNonBlocking": STD_IO, "fromFilePath": FILE_READ,
          "toFilePath": FILE_READ}

CAPS: dict[str, dict[str, str]] = {
    "Prelude": {"writeFile": FILE_WRITE, "appendFile": FILE_WRITE, "readFile": FILE_READ, "interact": STD_IO,
                "getLine": STD_IO, "getContents": STD_IO, "getChar": STD_IO, "putStr": STD_IO, "putStrLn": STD_IO,
                "putChar": STD_IO, "print": STD_IO, "readIO": STD_IO, "readLn": STD_IO, "ioError": STD_IO,
                "userError": STD_IO, "IO": IO_TYPE},
    "Data.ByteString": dict(_BS_IO),
    "Data.ByteString.Char8": dict(_BS_IO),
    "Data.ByteString.Lazy": dict(_BS_IO),
    "Data.ByteString.Lazy.Char8": dict(_BS_IO),
    "System.IO": {"openFile": FILE_WRITE, "withFile": FILE_WRITE, "openBinaryFile": FILE_WRITE,
                  "withBinaryFile": FILE_WRITE, "writeFile": FILE_WRITE, "appendFile": FILE_WRITE,
                  "readFile": FILE_READ, "readFile'": FILE_READ, "openTempFile": FILE_WRITE,
                  "openBinaryTempFile": FILE_WRITE, "openTempFileWithDefaultPermissions": FILE_WRITE,
                  "openBinaryTempFileWithDefaultPermissions": FILE_WRITE, "hSetFileSize": FILE_WRITE,
                  "stdin": STD_IO, "stdout": STD_IO, "stderr": STD_IO, "hPutStr": STD_IO, "hPutStrLn": STD_IO,
                  "hGetLine": STD_IO, "hGetContents": STD_IO, "hClose": STD_IO, "hFlush": STD_IO,
                  "hSetBinaryMode": STD_IO, "hSetBuffering": STD_IO, "hIsEOF": STD_IO, "hGetChar": STD_IO,
                  "IOMode": STD_IO, "Handle": STD_IO, "BufferMode": STD_IO, "hSetEcho": STD_IO,
                  "putStr": STD_IO, "putStrLn": STD_IO, "getLine": STD_IO, "getContents": STD_IO, "print": STD_IO,
                  "interact": STD_IO},
    "System.Directory": {n: FILE_WRITE for n in (
        "createDirectory", "createDirectoryIfMissing", "removeFile", "removeDirectory", "removeDirectoryRecursive",
        "removePathForcibly", "renameFile", "renameDirectory", "renamePath", "copyFile", "copyFileWithMetadata",
        "copyPermissions", "setPermissions", "setModificationTime", "setAccessTime", "createFileLink",
        "createDirectoryLink", "removeDirectoryLink", "setOwnerReadable")} | {n: HOME_TMP for n in (
        "getHomeDirectory", "getTemporaryDirectory", "getXdgDirectory", "getAppUserDataDirectory",
        "getUserDocumentsDirectory", "getXdgDirectoryList")} | {n: PATH_SEARCH for n in (
        "findExecutable", "findExecutables", "findExecutablesInDirectories", "findFile", "findFiles",
        "findFileWith", "findFilesWith")} | {"setCurrentDirectory": CWD, "withCurrentDirectory": CWD,
                                             "listDirectory": FILE_READ, "getDirectoryContents": FILE_READ,
                                             "doesFileExist": FILE_READ, "doesDirectoryExist": FILE_READ,
                                             "getPermissions": FILE_READ, "doesPathExist": FILE_READ},
    "System.Posix.Files": {n: FILE_WRITE for n in (
        "setFileMode", "setFdMode", "createLink", "removeLink", "rename", "createSymbolicLink", "createNamedPipe",
        "createDevice", "setOwnerAndGroup", "setFdOwnerAndGroup", "setSymbolicLinkOwnerAndGroup", "setFileSize",
        "setFdSize", "touchFile", "touchFd", "touchSymbolicLink", "setFileTimes", "setFdTimesHiRes",
        "setFileTimesHiRes", "setSymbolicLinkTimesHiRes", "setFileCreationMask")},
    "System.Posix.IO": {n: FILE_WRITE for n in (
        "openFd", "openFdAt", "createFile", "createFileAt", "fdWrite", "fdWriteBuf", "fdToHandle", "dup", "dupTo",
        "handleToFd")},
    "System.Posix.Directory": {"createDirectory": FILE_WRITE, "removeDirectory": FILE_WRITE,
                               "changeWorkingDirectory": CWD, "changeWorkingDirectoryFd": CWD},
    "System.Process": {"*": PROC},
    "System.Process.Internals": {"*": PROC},
    # exitImmediately ends this process; it starts none (the lifecycle's last resort).
    "System.Posix.Process": {"*": PROC, "exitImmediately": "exit"},
    "System.Posix.Signals": {"signalProcess": SIGNAL, "signalProcessGroup": SIGNAL, "raiseSignal": SIGNAL,
                             "installHandler": SIGNAL, "blockSignals": SIGNAL, "unblockSignals": SIGNAL,
                             "setSignalMask": SIGNAL, "scheduleAlarm": SIGNAL},
    "System.Environment": {"*": ENV},
    # R4: the home directory comes from HOME alone, never from the user database.
    "System.Posix.User": {n: HOME_TMP for n in (
        "getUserEntryForID", "getUserEntryForName", "getAllUserEntries", "getLoginName", "getEffectiveUserName",
        "homeDirectory", "UserEntry")},
    "Data.ByteString.Builder": {"hPutBuilder": STD_IO, "writeFile": FILE_WRITE},
    "System.Posix.Env": {"*": ENV},
    "System.Posix.Env.ByteString": {"*": ENV},
}
for _base in ("System.Posix.Files", "System.Posix.IO", "System.Posix.Directory", "System.Posix.Process"):
    CAPS[_base + ".ByteString"] = CAPS[_base]

PROCESS_START = {"createProcess", "createProcess_", "spawnProcess", "spawnCommand", "readProcess",
                 "readProcessWithExitCode", "readCreateProcess", "readCreateProcessWithExitCode", "callProcess",
                 "callCommand", "system", "rawSystem", "runCommand", "runProcess", "runInteractiveProcess",
                 "runInteractiveCommand", "executeFile", "forkProcess", "withCreateProcess", "shell"}
SHELL_FORMS = {"shell", "ShellCommand", "callCommand", "spawnCommand", "runCommand", "runInteractiveCommand",
               "system"}
SIGNAL_SEND = {"signalProcess", "signalProcessGroup", "raiseSignal", "terminateProcess", "interruptProcessGroupOf"}
GROUP_SIGNAL = {"signalProcessGroup", "interruptProcessGroupOf"}
UNSAFE = {"unsafePerformIO", "unsafeInterleaveIO", "unsafeDupablePerformIO", "unsafeCoerce",
          "accursedUnutterablePerformIO", "inlinePerformIO", "unsafeDupableInterleaveIO"}
FORBIDDEN_MODULES = ("System.IO.Unsafe", "Unsafe.", "Debug.Trace", "GHC.", "Foreign", "System.Posix.Temp",
                     "System.Mem")

ABS_TOOL_PATH = re.compile(r'"(/(usr|bin|sbin|opt|nix/store|run/current-system|etc/profiles|Applications|System)/[^"]*)"')
FIXED_TMP = re.compile(r'"(/tmp|/var/tmp|/private/tmp|/var/folders|/dev/shm)(/[^"]*)?"')
PLATFORM_CPP = re.compile(r"^\s*#\s*(if|ifdef|ifndef|elif)\b", re.M)


# --------------------------------------------------------------- lexing


def strip(src: str):
    """Comments removed; string literals replaced by "" in the code and
    returned separately as (line, text)."""
    out, strings = [], []
    i, n, line, depth = 0, len(src), 1, 0
    while i < n:
        c = src[i]
        if depth:
            if src.startswith("-}", i):
                depth -= 1
                i += 2
            elif src.startswith("{-", i):
                depth += 1
                i += 2
            else:
                if c == "\n":
                    out.append("\n")
                    line += 1
                i += 1
            continue
        if src.startswith("{-#", i):  # pragmas are kept (they matter: CPP)
            j = src.find("#-}", i)
            out.append(src[i:j + 3])
            i = j + 3
            continue
        if src.startswith("{-", i):
            depth = 1
            i += 2
            continue
        if src.startswith("--", i):
            j = i
            while j < n and src[j] == "-":
                j += 1
            if j >= n or not (src[j] in "!#$%&*+./<=>?@\\^|~:"):
                k = src.find("\n", i)
                i = n if k < 0 else k
                continue
        if c == '"':
            j, buf = i + 1, []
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
        if c == "'" and i + 2 < n and (i == 0 or not (src[i - 1].isalnum() or src[i - 1] in "_'")):
            m = re.match(r"'(\\[^']+|[^'\\])'", src[i:])
            if m:
                out.append("' '")
                i += m.end()
                continue
        if c == "\n":
            line += 1
        out.append(c)
        i += 1
    return "".join(out), strings


def logical_items(code: str):
    """Top-level items: (start line, text including indented continuation lines)."""
    items, cur, start = [], [], 0
    for no, text in enumerate(code.split("\n"), 1):
        if text and not text[0].isspace():
            if cur:
                items.append((start, "\n".join(cur)))
            cur, start = [text], no
        else:
            cur.append(text)
    if cur:
        items.append((start, "\n".join(cur)))
    return items


IMPORT_RE = re.compile(
    r"^import\s+(?:\{-#\s*SOURCE\s*#-\}\s*)?(?P<q1>qualified\s+)?(?:\"[^\"]*\"\s+)?(?P<mod>[A-Z][\w.]*)"
    r"\s*(?P<q2>qualified\s*)?(?:as\s+(?P<alias>[A-Z][\w.]*))?\s*(?P<hiding>hiding\s*)?(?P<list>\(.*\))?\s*$",
    re.S)


def parse_list(text: str) -> list[str]:
    """Names of an import or export list: `(a, B(..), (<>), type C)`."""
    inner = text.strip()[1:-1]
    names, depth, cur = [], 0, ""
    for ch in inner:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == "," and depth == 0:
            names.append(cur)
            cur = ""
        else:
            cur += ch
    if cur.strip():
        names.append(cur)
    out = []
    for nm in names:
        nm = nm.strip()
        nm = re.sub(r"^(type|pattern)\s+", "", nm)
        head = re.match(r"(\([^)]*\)|[\w'.]+)", nm)
        if head:
            out.append(head.group(1).strip("()").strip())
        sub = re.search(r"\((.*)\)\s*$", nm)
        if sub and not nm.startswith("("):
            for s in sub.group(1).split(","):
                s = s.strip()
                if s and s != "..":
                    out.append(s)
            if ".." in sub.group(1):
                out.append(head.group(1) + "(..)")
    return out


class Module:
    def __init__(self, path: str):
        self.path = path
        self.src = open(path, encoding="utf-8").read()
        self.code, self.strings = strip(self.src)
        self.items = logical_items(self.code)
        m = re.search(r"^module\s+([\w.]+)\s*(\(.*?\))?\s*where\b", self.code, re.M | re.S)
        self.name = m.group(1) if m else "Main"
        self.exports = parse_list(m.group(2)) if m and m.group(2) else None
        self.export_text = m.group(2) if m else None
        self.imports = []  # (line, module, qualified, alias, hiding, names or None)
        for no, text in self.items:
            if text.startswith("import"):
                flat = " ".join(text.split())
                mm = IMPORT_RE.match(flat)
                if not mm:
                    self.imports.append((no, "?", False, None, False, None, flat))
                    continue
                names = parse_list(mm.group("list")) if mm.group("list") else None
                self.imports.append((no, mm.group("mod"), bool(mm.group("q1") or mm.group("q2")), mm.group("alias"),
                                     bool(mm.group("hiding")), names, flat))
        self.import_lines = set()
        for no, text in self.items:
            if text.startswith("import"):
                self.import_lines.update(range(no, no + text.count("\n") + 1))
        self.implicit_prelude = not re.search(r"\bNoImplicitPrelude\b", self.code) and \
            not any(i[1] == "Prelude" for i in self.imports)

    def bindings(self):
        """(line, top-level binding name or None, text) for each code line."""
        current = None
        for no, text in enumerate(self.code.split("\n"), 1):
            if text and not text[0].isspace():
                m = re.match(r"([a-z_][\w']*)\b", text)
                if m and m.group(1) not in ("import", "module", "data", "newtype", "type", "class", "instance",
                                            "deriving", "infixl", "infixr", "infix", "foreign", "where", "default"):
                    current = m.group(1)
                else:
                    current = None
            yield no, current, text


IDENT = re.compile(r"(?<![\w'])((?:[A-Z][\w']*\.)*[a-zA-Z_][\w']*)")
QUAL = r"(?:[A-Z][\w']*\.)*"  # an optional module qualifier, `P.` or `Data.List.`
CORE_IO = re.compile(r"(?<![\w'])" + QUAL + r"IO(?![\w']|\.[\w'])")  # `IO`, `Prelude.IO`, not `IO.hPutStr`


def match_class(profile, m):
    path = os.path.normpath(m.path).replace(os.sep, "/")
    for entry in profile["modules"]:
        if "path" in entry:
            hit = fnmatch.fnmatchcase(path, entry["path"])
        else:
            hit = fnmatch.fnmatchcase(m.name, entry["pattern"])
        if hit:
            return entry["class"], profile["classes"][entry["class"]]
    return None, None


def grant_for(external: dict, mod: str):
    """What a class's external list grants for a module: by name, else by the
    first pattern that matches; None when the module is not on the list."""
    if mod in external:
        return external[mod]
    for pattern, grant in external.items():
        if any(c in pattern for c in "*?[") and fnmatch.fnmatchcase(mod, pattern):
            return grant
    return None


def check(profile: dict, modules: list[Module], cabal: str | None, profile_path: str = "profile") -> list[str]:
    errs = []
    prefix = profile.get("product_prefix", "")
    seeds = profile.get("secret_types", [])
    secret = secret_closure(seeds, modules)
    declared = declared_types(modules)
    for t in seeds:
        if t not in declared:
            errs.append("%s:1: [profile] secret-seed: secret type %s is declared (data, newtype, type) in no "
                        "scanned module" % (profile_path, t))
    named = [("spawn", profile.get("spawn"))] + [("signals", s) for s in profile.get("signals", [])] + \
        [("write_open_in", "%s.%s" % kv) for kv in profile.get("write_open_in", {}).items()]

    for m in modules:
        def err(no, rule, msg, m=m):
            errs.append("%s:%d: [%s] %s: %s" % (m.path, no, m.name, rule, msg))

        # A function the profile names for a scanned module must exist there (no stale entry).
        for field, q in named:
            if q and q.rsplit(".", 1)[0] == m.name and not defines(m, q.rsplit(".", 1)[1]):
                err(1, "profile-name", "the profile's %s names %s, which this module does not define" % (field, q))
        cls, rules = match_class(profile, m)
        if cls is None:
            err(1, "class", "module %s (%s) matches no class of the profile" % (m.name, m.path))
            continue
        external = rules.get("external", {})
        fx = foreign_exception(profile, m)
        fx_used_in = {foreign_name(d): "%s.%s" % (m.name, f) for d, f in fx["declarations"].items()} if fx else {}
        if m.exports is None and m.name != "Main":
            err(1, "exports", "no explicit export list")
        if m.export_text and re.search(r"\bmodule\s+[A-Z]", m.export_text):
            err(1, "re-export", "export list re-exports a module")
        cap_imported = set()
        for (no, mod, qual, alias, hiding, lst, flat) in m.imports:
            if mod == "?":
                err(no, "import", "unparsed import: %s" % flat)
                continue
            if mod.startswith(prefix + ".") or mod == prefix:
                allowed = rules.get("product", [])
                if not any(fnmatch.fnmatchcase(mod, p) for p in allowed):
                    err(no, "product-import", "%s may not import %s" % (cls, mod))
                continue
            if fx and mod in fx["imports"]:
                need = set(fx["imports"][mod])
                if lst is None or hiding or not {re.sub(r"\s+", "", nm) for nm in lst} <= need:
                    err(no, "forbidden-module", "%s: only %s, by an explicit list, for the foreign declarations"
                        % (mod, sorted(need)))
                continue
            if any(mod == f.rstrip(".") or mod.startswith(f) for f in FORBIDDEN_MODULES) and mod not in external:
                err(no, "forbidden-module", "%s is forbidden" % mod)
                continue
            grant = grant_for(external, mod)  # "*" or list of capability kinds granted
            if grant is None:
                err(no, "external-import", "%s may not import %s (not on its list)" % (cls, mod))
                continue
            caps = CAPS.get(mod)
            if caps is None:
                continue
            if lst is None or hiding:
                if grant != "*":
                    err(no, "import-list", "%s carries capabilities: import it with an explicit list" % mod)
                continue
            for nm in lst:
                base = nm.split("(")[0]
                kind = caps.get(base) or caps.get("*")
                if kind is None:
                    continue
                cap_imported.add(base)
                if grant != "*" and kind not in grant and not (kind == IO_TYPE and STD_IO in grant):
                    err(no, "capability", "%s may not import %s.%s (%s)" % (cls, mod, base, kind))
        # Capability names used through an import without a list: unqualified
        # through the implicit Prelude, qualified (`Prelude.writeFile`, `P.print`
        # with P an alias) through it or through a bare or `hiding` import.
        scope: dict[str, list] = {}  # qualifier -> [(module, hidden names or None)]
        for (no, mod, qual, alias, hiding, lst, flat) in m.imports:
            if mod in CAPS and (lst is None or hiding):
                scope.setdefault(alias or mod, []).append((mod, lst if hiding else None))
        if m.implicit_prelude:
            scope.setdefault("Prelude", []).append(("Prelude", None))
        for no, binding, text in m.bindings():
            if no in m.import_lines:
                continue
            for ident in IDENT.findall(text):
                if "." not in ident:
                    if m.implicit_prelude:
                        kind = CAPS["Prelude"].get(ident)
                        grant = grant_for(external, "Prelude") or []
                        if kind == IO_TYPE and STD_IO in grant:
                            continue
                        if kind and grant != "*" and kind not in grant and not defines(m, ident):
                            err(no, "prelude-capability", "%s uses Prelude.%s (%s)" % (cls, ident, kind))
                    continue
                qualifier, base = ident.rsplit(".", 1)
                for mod, hidden in scope.get(qualifier, []):
                    kind = CAPS[mod].get(base) or CAPS[mod].get("*")
                    if kind is None or (hidden and base in [h.split("(")[0] for h in hidden]):
                        continue
                    grant = grant_for(external, mod)
                    if grant is None and mod == "Prelude":
                        grant = []
                    if grant is None or grant == "*" or kind in grant or kind == IO_TYPE and STD_IO in grant:
                        continue  # not on the list at all: already an external-import violation
                    err(no, "prelude-capability" if mod == "Prelude" else "capability",
                        "%s uses %s (%s.%s, %s)" % (cls, ident, mod, base, kind))
        if m.exports:
            for e in m.exports:
                base = e.split("(")[0].split(".")[-1]
                if base in cap_imported or base in PROCESS_START or base in SIGNAL_SEND:
                    err(1, "re-export", "exports the capability %s" % base)
        # Function-level rules.
        spawn = profile.get("spawn")
        sig_allowed = set(profile.get("signals", []))
        foreign_seen = set()
        silent = profile.get("silent_question", {})
        for no, binding, text in m.bindings():
            qual = "%s.%s" % (m.name, binding)
            if no in m.import_lines:
                continue
            for ident in IDENT.findall(text):
                base = ident.rsplit(".", 1)[-1]
                if base in UNSAFE:
                    err(no, "unsafe", ident)
                if base in PROCESS_START and qual != spawn and not own_use(m, ident):
                    err(no, "R2", "process start %s outside %s" % (ident, spawn))
                if base in SIGNAL_SEND and qual not in sig_allowed and not own_use(m, ident):
                    err(no, "R3", "signal %s outside %s" % (ident, sorted(sig_allowed)))
                if base in GROUP_SIGNAL:
                    err(no, "R3-group", "signal to a process group: %s" % ident)
            if re.search(r"\bforeign\s+(import|export)\b", text):
                raw = m.src.split("\n")[no - 1].strip()
                if fx and raw in fx["declarations"] and raw not in foreign_seen:
                    foreign_seen.add(raw)
                else:
                    err(no, "foreign", "foreign call (admitted in this file: %s)" % (sorted(fx["declarations"]) if fx else "none"))
            else:
                for name in [n for n in IDENT.findall(text) if n in fx_used_in and qual != fx_used_in[n]]:
                    err(no, "foreign", "%s used outside %s" % (name, fx_used_in[name]))
            if silent and m.name != silent["module"] and silent["name"] in [i.rsplit(".", 1)[-1] for i in IDENT.findall(text)]:
                err(no, "question", "%s outside %s: the product always lets macOS ask" % (silent["name"], silent["module"]))
            if re.search(r"\bsignalProcess\s+\S+\s+\(?\s*(-\s*1|0)\s*\)?(?![\w.])", text):
                err(no, "R3-target", "signal to 0 or -1")
            if cls in profile.get("pure_classes", []) and CORE_IO.search(text):
                err(no, "core-io", "IO in a core module")
        # Functions that only the files named for them may use, or so much as import.
        path = os.path.normpath(m.path).replace(os.sep, "/")
        for name, rule in profile.get("only_in", {}).items():
            if not any(fnmatch.fnmatchcase(path, p) for p in rule["paths"]):
                for no, text in enumerate(m.code.split("\n"), 1):
                    if name in [i.rsplit(".", 1)[-1] for i in IDENT.findall(text)]:
                        err(no, "only-in", "%s outside %s: %s" % (name, rule["paths"], rule["why"]))
        # R1: the one write-open outside the files module (the null device) belongs to R2's function,
        # and there it names the null device literally, so it cannot be pointed at another file.
        only_in = profile.get("write_open_in", {}).get(m.name)
        if only_in:
            write_names = {n for mod in CAPS for n, k in CAPS[mod].items() if k == FILE_WRITE}
            for no, binding, text in m.bindings():
                if no in m.import_lines:
                    continue
                for ident in IDENT.findall(text):
                    if ident.rsplit(".", 1)[-1] in write_names and binding != only_in:
                        err(no, "R1-open", "%s outside %s.%s" % (ident, m.name, only_in))
                if binding == only_in:
                    # Literals are blanked to "" in the code; the n-th one on a line is the n-th of m.strings there.
                    lits = [t for ln, t in m.strings if ln == no]
                    for mo in re.finditer(r"(?<![\w.'])((?:[A-Z][\w']*\.)*([a-z_][\w']*))", text):
                        name = mo.group(2)
                        if name not in write_names or not re.search(r"open|create|file", name, re.I):
                            continue
                        k = text[:mo.end()].count('""')
                        literal = re.match(r'\s+""', text[mo.end():]) and k < len(lits) and lits[k] == '"/dev/null"'
                        if not literal:
                            err(no, "R1-null", "%s in %s.%s does not name \"/dev/null\" literally"
                                % (mo.group(1), m.name, only_in))
        # R2: no shell anywhere, the process-starting function included.
        for no, binding, text in m.bindings():
            if no in m.import_lines:
                continue
            for ident in IDENT.findall(text):
                if ident.rsplit(".", 1)[-1] in SHELL_FORMS:
                    err(no, "R2-shell", "a shell form %s" % ident)
        for no, s in m.strings:
            if ABS_TOOL_PATH.search(s):
                err(no, "R4-path", "absolute tool path %s" % s)
            if FIXED_TMP.search(s):
                err(no, "R4-tmp", "fixed temporary location %s" % s)
        if m.name not in profile.get("platform_modules", []):
            if PLATFORM_CPP.search(m.code) or re.search(r"\bLANGUAGE\b[^#]*\bCPP\b", m.code):
                err(1, "platform", "preprocessor conditional outside the platform modules")
            if any(i[1] == "System.Info" for i in m.imports):
                err(1, "platform", "System.Info outside the platform modules")
        else:
            # Platform-conditional code only where no secret type is mentioned (imports included).
            for no, text in enumerate(m.code.split("\n"), 1):
                for ident in IDENT.findall(text):
                    if ident.rsplit(".", 1)[-1] in secret:
                        err(no, "platform-secret", "platform module mentions the secret type %s" % ident)
        # Secret-bearing types: no Show, never in an exception type, however the
        # instance comes (deriving clause on any line and with any strategy,
        # standalone deriving, instance declaration).
        for no, text in m.items:
            dm = re.match(r"(?:data|newtype)\s+([A-Z][\w']*)", text)
            if dm and dm.group(1) in secret:
                derived = deriving_classes(text)
                if "Show" in derived:
                    err(no, "secret-show", "%s holds secret bytes and derives Show" % dm.group(1))
                if "Exception" in derived:
                    err(no, "secret-exception", "%s holds secret bytes and derives Exception" % dm.group(1))
            head = instance_head(text)
            hit = sorted(head[1] & secret) if head else []
            if hit and head[0] == "Show":
                err(no, "secret-show", "%s holds secret bytes and has a%s Show instance"
                    % (hit[0], " derived" if text.startswith("deriving") else ""))
            if hit and head[0] == "Exception":
                err(no, "secret-exception", "%s holds secret bytes and is an exception type" % hit[0])
    if cabal:
        errs += check_cabal(profile, cabal)
    return errs


def foreign_exception(profile: dict, m: Module):
    """The profile's entry that admits foreign declarations in this module, or None."""
    path = os.path.normpath(m.path).replace(os.sep, "/")
    return next((fx for fx in profile.get("foreign_exceptions", [])
                 if fx["module"] == m.name and ("path" not in fx or fx["path"] == path)), None)


def foreign_name(declaration: str) -> str:
    return re.match(r"\s*(\w+)\s*::", declaration.split('"')[-1]).group(1)


CABAL_NATIVE = re.compile(
    r"(((c|cxx|asm|cmm|js)-sources|frameworks|extra-[\w-]*(libraries|dirs)[\w-]*|include-dirs|(install-|autogen-)?includes"
    r"|pkgconfig-depends|(c|cxx|cpp|ld|asm|cmm|hsc2hs|cc)-options)\s*:|foreign-library\b"
    r"|.*\s-(no-hs-main|opt[a-z]|pgm|framework|[ldi]\S))", re.I)


def check_cabal(profile: dict, cabal: str) -> list[str]:
    """The one conditional by its exact words; outside it nothing native and no other condition."""
    errs, block = [], [" ".join(x.split()) for x in profile.get("cabal_conditional", [])]
    with open(cabal) as f:
        lines = [(no, " ".join(x.split())) for no, x in enumerate(f.read().split("\n"), 1)]
    lines = [(no, x) for no, x in lines if x and not x.startswith("--")]
    texts = [x for _, x in lines]
    at = [i for i in range(len(texts)) if block and texts[i:i + len(block)] == block]
    inside = set(range(at[0], at[0] + len(block))) if at else set()
    for i, (no, x) in enumerate(lines):
        if i in inside:
            continue
        if re.match(r"(if|elif|else)\b", x):
            errs.append("%s:%d: [cabal] platform: conditional section %r (the one admitted is the profile's, word for word)" % (cabal, no, x))
        if re.match(r"flag\b", x, re.I):
            errs.append("%s:%d: [cabal] flag: %r: the product has one form" % (cabal, no, x))
        if CABAL_NATIVE.match(x):
            errs.append("%s:%d: [cabal] foreign: native code, library or entry point %r" % (cabal, no, x))
    return errs


WORD = re.compile(r"[A-Za-z_]\w*")
C_LANGUAGE = set("""break case char const continue default do else enum extern for goto if int int64_t long return short
signed size_t sizeof static struct switch typedef uint8_t union unsigned void while NULL BOOL YES NO nil id""".split())


def check_native(profile: dict, directory: str) -> list[str]:
    """The native source against the profile's exact words, strings and headers."""
    want = profile["native"]
    path = os.path.join(directory, want["file"])
    found = sorted(os.path.relpath(os.path.join(d, n), directory) for d, _, names in os.walk(directory) for n in names)
    errs = ["%s:1: [native] file: the one native file is %s" % (os.path.join(directory, n), want["file"]) for n in found if n != want["file"]]
    if want["file"] not in found:
        return errs + ["%s:1: [native] file: it is missing" % path]
    with open(path, encoding="utf-8") as f:
        src = f.read()
    # Comments away, then strings (kept apart), then the lines of the preprocessor.
    token = re.compile(r'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\'', re.S)
    strings, headers, seen, times = [], [], set(), {}

    def blank(mo):
        if mo.group(0)[0] in "\"'":
            strings.append(mo.group(0))
        return "\n" * mo.group(0).count("\n") + " "
    for no, line in enumerate(token.sub(blank, src).split("\n"), 1):
        directive = re.match(r"\s*#\s*(\w+)\s*(.*)", line)
        if directive:
            header = re.fullmatch(r"<([\w/.]+)>\s*", directive.group(2))
            if directive.group(1) in ("include", "import") and header:
                headers.append(header.group(1))
            else:
                errs.append("%s:%d: [native] directive: %r" % (path, no, line.strip()))
            continue
        for word in WORD.findall(line):
            seen.add(word)
            times[word] = times.get(word, 0) + 1
            if word not in C_LANGUAGE and word not in want["system"] and word not in want["own"]:
                errs.append("%s:%d: [native] word: %s is not on the profile's list" % (path, no, word))
    for what, have, listed in (("strings", strings, want["strings"]), ("headers", headers, want["headers"])):
        if sorted(have) != sorted(listed):
            errs.append("%s:1: [native] %s: %s, and the profile has %s" % (path, what, sorted(have), sorted(listed)))
    for word in want.get("once", []):
        if times.get(word, 0) != 1:
            errs.append("%s:1: [native] once: %s is there %d times, and is admitted once" % (path, word, times.get(word, 0)))
    for word in sorted((set(want["system"]) | set(want["own"])) - seen):
        errs.append("%s:1: [native] word: the profile lists %s, which the source does not have" % (path, word))
    return errs


def defines(m: Module, name: str) -> bool:
    """A top-level signature or definition of exactly this name (not of `printable` for `print`)."""
    return any(re.match(r"%s(?![\w'])\s*(::|[^=]*=)" % re.escape(name), text) for _, text in m.items)


def own_use(m: Module, ident: str) -> bool:
    """A use of the module's own function of that name: unqualified only (a
    qualified use, `P.createProcess`, is the library's)."""
    return "." not in ident and defines(m, ident)


def deriving_classes(text: str) -> set[str]:
    """Class names in a declaration's deriving clauses, wherever their lines fall
    (`deriving` alone on a line, a list split over lines, a strategy, several clauses)."""
    dm = re.search(r"\bderiving\b(.*)", text, re.S)
    return set(re.findall(r"(?<![\w'.])" + QUAL + r"([A-Z][\w']*)", dm.group(1))) if dm else set()


def instance_head(text: str):
    """(class, type names) of an `instance` or standalone `deriving ... instance`
    item, whatever its context or pragma; None for other items."""
    im = re.match(r"(?:deriving\b.*?)?\binstance\b(.*)", text, re.S)
    if not im:
        return None
    head = re.split(r"\bwhere\b", im.group(1), maxsplit=1)[0]
    head = re.sub(r"\{-#.*?#-\}", " ", head, flags=re.S).split("=>")[-1]
    names = re.findall(r"(?<![\w'.])" + QUAL + r"([A-Z][\w']*)", head)
    return (names[0], set(names[1:])) if names else None


def declared_types(modules: list[Module]) -> set[str]:
    """Every type a scanned module declares with data, newtype or type."""
    return {dm.group(1) for m in modules for _, text in m.items
            for dm in [re.match(r"(?:data|newtype|type)\s+([A-Z][\w']*)", text)] if dm}


def secret_closure(seeds: list[str], modules: list[Module]) -> set[str]:
    """The secret types and every type that holds one in a field (record,
    constructor, GADT signature) or names one in a type synonym."""
    fields: dict[str, set[str]] = {}
    for m in modules:
        for _, text in m.items:
            dm = re.match(r"(?:data|newtype|type)\s+([A-Z][\w']*)(.*)", text, re.S)
            if dm:
                body = re.sub(r"\bderiving\b.*", "", dm.group(2), flags=re.S)
                fields.setdefault(dm.group(1), set()).update(re.findall(r"\b([A-Z][\w']*)\b", body))
    closure = set(seeds)
    changed = True
    while changed:
        changed = False
        for t, fs in fields.items():
            if t not in closure and fs & closure:
                closure.add(t)
                changed = True
    return closure


def main(argv):
    args = argv[1:]
    if not args:
        print("usage: check.py PROFILE.json [--cabal FILE.cabal] [--native DIR] FILE.hs...")
        return 2
    profile_path = args.pop(0)
    profile = json.load(open(profile_path))
    cabal = None
    if args and args[0] == "--cabal":
        args.pop(0)
        cabal = args.pop(0)
    native = None
    if args and args[0] == "--native":
        args.pop(0)
        native = args.pop(0)
    if not args:
        print("E2: no module given: nothing was checked")
        return 2
    modules = [Module(p) for p in args]
    errs = check(profile, modules, cabal, profile_path)
    if native:
        errs += check_native(profile, native)
    for e in errs:
        print(e)
    for fx in profile.get("foreign_exceptions", []):
        for d, f in fx["declarations"].items():
            present = sum(1 for m in modules if foreign_exception(profile, m) is fx for line in m.src.split("\n") if line.strip() == d)
            print("E2: admitted foreign declaration: %s, used in %s only: %s (present %d time(s))" % (fx.get("path", fx["module"]), f, foreign_name(d), present))
    print("E2: %d module(s), %d violation(s)" % (len(modules), len(errs)))
    return 1 if errs else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
