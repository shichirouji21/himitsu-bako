"""Which strings a program's own code refers to, read from the executable file without any other tool.

A few given bytes can come about anywhere in an executable: in a table, in a symbol, inside a longer constant. A
string that the program uses is one whose address an instruction holds or computes. Read are 64-bit Mach-O and ELF
files for ARM64 and x86-64, stripped or not, in the forms that the compilers of this package and of its release
archives write: adrp with add, lea relative to the instruction, and a fixed address stored into memory. Anything
else finds nothing, so a check that asks for a string fails with a compiler that writes another form."""

import re
import struct

MACH_O, ELF = b"\xcf\xfa\xed\xfe", b"\x7fELF\x02\x01"
# x86-64, the whole instruction up to the address: movq $address, memory (a displacement of 8 or 32 bits, or none).
STORES = re.compile(rb"(?s)[\x48\x49]\xc7(?:\x04\x24|\x44\x24.|\x84\x24.{4}|[\x40-\x43\x45-\x47].|[\x80-\x83\x85-\x87].{4})\Z")


def sections(data):
    """([(offset in the file, size, address, holds code)], machine)"""
    found = []
    if data[:4] == MACH_O:
        machine = {0x0100000C: "arm64", 0x01000007: "x86-64"}[struct.unpack_from("<I", data, 4)[0]]
        at = 32
        for _ in range(struct.unpack_from("<I", data, 16)[0]):
            command, size = struct.unpack_from("<2I", data, at)
            if command == 0x19:  # LC_SEGMENT_64
                for i in range(struct.unpack_from("<I", data, at + 64)[0]):
                    address, length, offset, _, _, _, flags = struct.unpack_from("<2Q5I", data, at + 72 + 80 * i + 32)
                    if flags & 0xFF not in (1, 12, 18):  # the kinds that take no room in the file
                        found.append((offset, length, address, bool(flags & 0x80000000)))
            at += size
        return found, machine
    if data[:6] == ELF:
        machine = {183: "arm64", 62: "x86-64"}[struct.unpack_from("<H", data, 18)[0]]
        table, (size, count) = struct.unpack_from("<Q", data, 40)[0], struct.unpack_from("<2H", data, 58)
        for i in range(count):
            _, kind, flags, address, offset, length = struct.unpack_from("<2I4Q", data, table + size * i)
            if kind == 1 and flags & 2:  # PROGBITS, loaded
                found.append((offset, length, address, bool(flags & 4)))
        return found, machine
    raise ValueError("neither a 64-bit Mach-O nor a 64-bit ELF file")


def _arm64(code, start, wanted):
    words = struct.unpack("<%dI" % (len(code) // 4), code[:len(code) // 4 * 4])
    for i, w in enumerate(words):
        if w & 0x9F000000 != 0x90000000:  # adrp
            continue
        pages = (w >> 5 & 0x7FFFF) << 2 | w >> 29 & 3
        page = (start + 4 * i & ~0xFFF) + ((pages ^ 0x100000) - 0x100000 << 12)
        if page != wanted & ~0xFFF:
            continue
        for add in words[i + 1:i + 12]:
            if add & 0xFFC00000 == 0x91000000 and add >> 5 & 31 == w & 31 and add >> 10 & 0xFFF == wanted & 0xFFF:
                return True
    return False


def _x86_64(code, start, wanted):
    for m in re.finditer(rb"(?s)[\x48\x4c]\x8d[\x05\x0d\x15\x1d\x25\x2d\x35\x3d](?=(.{4}))", code):
        if start + m.start() + 7 + struct.unpack("<i", m.group(1))[0] == wanted:
            return True
    if wanted < 1 << 31:
        fixed, at = struct.pack("<I", wanted), -1
        while (at := code.find(fixed, at + 1)) >= 0:
            if STORES.search(code[max(0, at - 8):at]):
                return True
    return False


def referred(data, text):
    """The offsets at which `text` stands as a whole string that an instruction of the program refers to."""
    places, machine = sections(data)
    refers = {"arm64": _arm64, "x86-64": _x86_64}[machine]
    found = []
    for m in re.finditer(rb"(?<=\0)" + re.escape(text) + rb"(?=\0)", data):
        for offset, length, address, _ in places:
            if offset <= m.start() < offset + length:
                wanted = address + m.start() - offset
                if any(refers(data[o:o + n], a, wanted) for o, n, a, code in places if code):
                    found.append(m.start())
    return found
