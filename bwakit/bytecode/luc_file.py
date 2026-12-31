"""Read a PopCap .luc file into editable functions and write it back.

parse_full keeps every instruction word, constant type and piece of debug info as it is, so
parse_full -> emit_popcap gives back the same bytes. PopCap's constants have a real integer
type ("int", tag 4) next to doubles ("num", tag 3); an edit must keep the one it replaces.
"""

import struct

POPCAP_IABX = {
    1,
    5,
    7,
    22,
    30,
    41,
    42,
    46,
    48,
}  # iABx/iAsBx only; SETLIST/TFORLOOP/VARARG are iABC


class FProto:
    __slots__ = (
        "source",
        "linedefined",
        "lastlined",
        "nups",
        "nparams",
        "vararg",
        "maxstack",
        "lineinfo",
        "locvars",
        "upvals",
        "consts",
        "protos",
        "code",
    )

    def __init__(self):
        self.source = ""
        self.linedefined = 0
        self.lastlined = 0
        self.nups = 0
        self.nparams = 0
        self.vararg = 0
        self.maxstack = 0
        self.lineinfo = []
        self.locvars = []
        self.upvals = []
        self.consts = []
        self.protos = []
        self.code = []


def _rd_str(data, off):
    n = struct.unpack_from("<I", data, off)[0]
    off += 4
    if n == 0:
        return None, off  # stock distinguishes "no string" (size 0)
    raw = data[off : off + n]
    off += n
    return raw, off  # raw bytes INCLUDING trailing NUL


def _rd_constants(data, off):
    sizek = struct.unpack_from("<I", data, off)[0]
    off += 4
    ks = []
    for _ in range(sizek):
        t = data[off]
        off += 1
        if t == 0:
            ks.append(("nil", None))
        elif t == 1:
            ks.append(("bool", bool(data[off])))
            off += 1
        elif t == 3:
            ks.append(("num", struct.unpack_from("<d", data, off)[0]))
            off += 8
        elif t == 4:  # PopCap int32 constant
            ks.append(("int", struct.unpack_from("<i", data, off)[0]))
            off += 4
        elif t == 5:
            raw, off = _rd_str(data, off)
            ks.append(("str", raw if raw is not None else b""))
        else:
            raise ValueError(f"bad const type {t} @ {off - 1}")
    return ks, off


def _rd_proto(data, off):
    p = FProto()
    p.source, off = _rd_str(data, off)
    p.linedefined, p.lastlined = struct.unpack_from("<ii", data, off)
    off += 8
    p.nups, p.nparams, p.vararg, p.maxstack = data[off : off + 4]
    off += 4
    # debug-first ordering in PopCap
    n = struct.unpack_from("<I", data, off)[0]
    off += 4
    p.lineinfo = list(struct.unpack_from("<%di" % n, data, off))
    off += 4 * n
    n = struct.unpack_from("<I", data, off)[0]
    off += 4
    for _ in range(n):
        nm, off = _rd_str(data, off)
        s, e = struct.unpack_from("<ii", data, off)
        off += 8
        p.locvars.append((nm, s, e))
    n = struct.unpack_from("<I", data, off)[0]
    off += 4
    for _ in range(n):
        nm, off = _rd_str(data, off)
        p.upvals.append(nm)
    p.consts, off = _rd_constants(data, off)
    n = struct.unpack_from("<I", data, off)[0]
    off += 4
    for _ in range(n):
        child, off = _rd_proto(data, off)
        p.protos.append(child)
    n = struct.unpack_from("<I", data, off)[0]
    off += 4
    p.code = list(struct.unpack_from("<%dI" % n, data, off))
    off += 4 * n
    return p, off


def parse_full(path):
    data = open(path, "rb").read()
    assert data[:4] == b"\x1bLua" and data[4] == 0x56, "not a PopCap 0x56 .luc"
    proto, off = _rd_proto(data, 23)
    return proto


# The 23-byte PopCap header is invariant across the whole corpus:
#   \x1bLua | 0x56 | flags(1,1,4,4,4,6,8,9,9,8) | <d> 31415926.535897933  (pi*1e7 LUAC_NUM)
# parse_full() begins the root proto at offset 23, so we reproduce these 23 bytes verbatim.
POPCAP_HEADER = bytes(
    [0x1B, 0x4C, 0x75, 0x61, 0x56, 1, 1, 4, 4, 4, 6, 8, 9, 9, 8]
) + struct.pack("<d", 31415926.535897933)
assert len(POPCAP_HEADER) == 23


def _wr_str(raw):
    """raw is bytes-including-trailing-NUL, or None for 'no string' (size 0)."""
    if raw is None:
        return struct.pack("<I", 0)
    return struct.pack("<I", len(raw)) + raw


def _wr_constants(ks):
    out = struct.pack("<I", len(ks))
    for t, v in ks:
        if t == "nil":
            out += b"\x00"
        elif t == "bool":
            out += b"\x01" + (b"\x01" if v else b"\x00")
        elif t == "num":
            out += b"\x03" + struct.pack("<d", v)
        elif t == "int":  # PopCap int32 constant -- PRESERVED, not collapsed
            out += b"\x04" + struct.pack("<i", int(v))
        elif t == "str":
            out += b"\x05" + _wr_str(v)
        else:
            raise ValueError(f"bad const tag {t!r}")
    return out


def _wr_proto(p):
    out = _wr_str(p.source)
    out += struct.pack("<ii", p.linedefined, p.lastlined)
    out += bytes((p.nups, p.nparams, p.vararg, p.maxstack))
    # PopCap order is DEBUG-FIRST: lineinfo, locvars, upvals, consts, protos, code.
    out += struct.pack("<I", len(p.lineinfo)) + b"".join(
        struct.pack("<i", x) for x in p.lineinfo
    )
    out += struct.pack("<I", len(p.locvars))
    for nm, s, e in p.locvars:
        out += _wr_str(nm) + struct.pack("<ii", s, e)
    out += struct.pack("<I", len(p.upvals))
    for nm in p.upvals:
        out += _wr_str(nm)
    out += _wr_constants(p.consts)
    out += struct.pack("<I", len(p.protos))
    for c in p.protos:
        out += _wr_proto(c)
    out += struct.pack("<I", len(p.code)) + b"".join(
        struct.pack("<I", c & 0xFFFFFFFF) for c in p.code
    )
    return out


def emit_popcap(chunk):
    """Serialize an FProto (root proto) to a complete PopCap .luc byte string. Exact inverse
    of parse_full: code words and constant tags pass through verbatim."""
    return POPCAP_HEADER + _wr_proto(chunk)
