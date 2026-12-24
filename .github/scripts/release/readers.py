"""Reads what the tools of a build wrote: linkers' maps, and what a compiler wrote into an executable.

Calculations on text and bytes only; nothing is run. The packaging and the check of the notices share these readers, so a
fault here would be shared: selftest.py tests them on made-up input, and provenance.py begins by reading things of known
content in the real files of the job."""

import os
import re
import struct


# ---------------------------------------------------------------- linkers' maps

def linked_members(text, executable, removed=True):
    """(file, member) for everything that the linker map of an executable names (GNU ld's or Apple's):
    each archive with the members taken from it, and each other file with the member "" (a thin archive's
    members are such files). Paths are as in the map, relative ones too. Apple's linker can load an object
    and then remove all of it as unused; it counts unless removed is false. Raises ValueError when the text
    is not such a map, is the map of something else (Apple's says of what) or names nothing."""
    found = set()
    if text.startswith("# Path:"):
        if os.path.basename(text.partition("\n")[0]) != executable:
            raise ValueError("not the linker map of %s: %s" % (executable, text.partition("\n")[0]))
        objects = text.partition("# Object files:")[2].partition("# Sections:")[0]
        symbols = text.partition("# Symbols:")[2].partition("# Dead Stripped Symbols:")[0]
        kept = set(re.findall(r"^0x[0-9A-F]+\s+0x[0-9A-F]+\s+\[\s*(\d+)\]", symbols, re.M))
        for line in objects.splitlines():
            m = re.match(r"\[\s*(\d+)\]\s+(\S.*)$", line)
            # Not the system's shared libraries: they are not in the executable.
            if m and m.group(2) != "linker synthesized" and not m.group(2).endswith((".tbd", ".dylib")) \
                    and (removed or m.group(1) in kept):
                a = re.match(r"(.*?\.a)(?:\[\d+\])?\((.*)\)$", m.group(2))
                found.add(a.groups() if a else (m.group(2), ""))
    else:
        head, sep, rest = text.partition("Linker script and memory map")
        if not sep:
            raise ValueError("not a linker map")
        # One entry for each member that was taken, up to an empty line; what follows on the line, or on the
        # next one, indented, is what asked for it. The members of a thin archive are files of their own
        # and named as such. Whatever else is named here counts too.
        members = head.partition("Archive member included")[2].partition("\n")[2].lstrip("\n").partition("\n\n")[0]
        for entry in re.findall(r"^(\S.*?\.a\([^()]*\)|\S+)", members, re.M):
            a = re.match(r"(.*\.a)\((.*)\)$", entry)
            found.add(a.groups() if a else (entry, ""))
        # An archive is loaded before it is known whether a member is taken from it.
        found.update((f, "") for f in re.findall(r"^LOAD (\S.*)$", rest, re.M) if not f.endswith(".a") and f != "linker stubs")
    if not found:
        raise ValueError("the linker map names no file")
    return found


def object_name(member):
    """The name of the source file that an archive's member was made from, as far as the member's name says it:
    without the endings that compilers and build systems add, and without libtool's prefix."""
    return re.sub(r"(\.c)?\.(l|thr_)?o$", "", member).rpartition("_la-")[2]


def linked_symbols(text):
    """The part of a linker map that names symbols of what is linked: in GNU ld's the one for which each member
    was taken, in Apple's all that are left."""
    if text.startswith("# Path:"):
        return text.partition("# Symbols:")[2].partition("# Dead Stripped Symbols:")[0]
    return text.partition("Archive member included")[2].partition("\nMemory Configuration")[0]


def library_name(path):
    """The name of an archive without its version and what follows: libHSbase of libHSbase-4.20.2.0-ab12.a."""
    return re.sub(r"(-\d[^/]*)?\.a$", "", os.path.basename(path))


def code_size(text, library, name):
    """How many bytes of code GNU ld's map gives an object, or None when it names none. A long name wraps the line."""
    sizes = [int(size, 16) for size, path, member in re.findall(
        r"^ \.text\S*\s+0x[0-9a-f]+\s+0x([0-9a-f]+) (\S+\.a)\((\S+)\)$", text.partition("Linker script and memory map")[2], re.M)
        if library_name(path) == library and object_name(member) == name]
    return sum(sizes) if sizes else None


# ---------------------------------------------------------------- upstream executables

def uvarint(data, at):
    value = shift = 0
    while True:
        byte = data[at]
        at += 1
        value |= (byte & 0x7F) << shift
        shift += 7
        if byte < 0x80:
            return value, at


def record_of(data):
    """What the compiler recorded in an executable: {"toolchain": version, "project": (path, version), "modules":
    [(path, version, hash)], "settings": {name: value}}. Raises ValueError when there is no readable record."""
    magic = bytes.fromhex("ff20476f206275696c64696e663a")  # what marks the record in the file format
    at = data.find(magic)
    while at >= 0 and not (at % 16 == 0 and data[at + 15] & 2):
        at = data.find(magic, at + 1)
    if at < 0:
        raise ValueError("no embedded build information")
    size, at = uvarint(data, at + 32)
    toolchain = data[at:at + size].decode()
    size, at = uvarint(data, at + size)
    lines = [line.split("\t") for line in data[at + 16:at + size - 16].decode().splitlines()]
    if any(f[0] == "=>" for f in lines):
        raise ValueError("a replaced module")
    modules = [tuple(f[1:4]) for f in lines if f[0] == "dep"]
    if not modules or not re.fullmatch(r"[a-z]+\d+(\.\d+)+", toolchain):
        raise ValueError("unreadable build information (toolchain %r, %d modules)" % (toolchain, len(modules)))
    names = [bare(m[0]) for m in modules] + ["runtime"]
    if "" in names or len(set(names)) != len(names):
        raise ValueError("module names that are not distinct without their hosts: %s" % ", ".join(sorted(names)))
    return {"toolchain": toolchain.lstrip("abcdefghijklmnopqrstuvwxyz"),
            "project": next((tuple(f[1:3]) for f in lines if f[0] == "mod"), ("", "")),
            "modules": modules,
            "settings": dict(f[1].split("=", 1) for f in lines if f[0] == "build" and "=" in f[1])}


def bare(path):
    """The path of a module, a package or a file without the host in front and without a version."""
    path = re.sub(r"@[^/]*", "", path)
    first, slash, rest = path.partition("/")
    return rest if slash and "." in first else path


def embedded_modules(data):
    """The (component, version) pairs an upstream executable was built from: its modules, named without their
    host, and the toolchain as "runtime"."""
    return embedded_modules_of(record_of(data))


def embedded_modules_of(record):
    return sorted((bare(p), v) for p, v, _ in record["modules"]) + [("runtime", record["toolchain"])]


def function_table(data):
    """(packages, files) that the function table of an upstream executable names, without hosts: every package that a
    function comes from, and every source file. The table survives stripping. Read is the form of 1.20 and later, 64 bit, little
    endian: a mark, the size of an instruction and of a pointer, then the number of functions and of files, a start address, and
    where the names, the units, the files, the program counters and the functions lie."""
    at = -1
    while True:
        at = data.find(b"\xf1\xff\xff\xff\0\0", at + 1)
        if at < 0:
            raise ValueError("no function table")
        if data[at + 6] in (1, 4) and data[at + 7] == 8:
            functions, files, _, names, units, paths, counters, table = struct.unpack_from("<8Q", data, at + 8)
            if 0 < functions < 1 << 20 and 0 < files < 1 << 20 and 0 < names < units < paths < counters < table < len(data):
                break
    strings = lambda a, b: [s.decode("utf-8", "replace") for s in data[at + a:at + b].split(b"\0") if s]  # noqa: E731
    packages = set()
    for name in strings(names, units):
        name = re.sub(r"\[.*", "", name)
        head, slash, tail = name.rpartition("/")
        package, dot, _ = tail.partition(".")
        if dot and not name.startswith(("type:", "go:")):
            packages.add(bare((head + slash + package).replace("%2e", ".")))
    return packages, {bare(p) for p in strings(paths, counters)} - {"<autogenerated>", "??"}
