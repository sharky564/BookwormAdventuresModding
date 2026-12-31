"""Read and write .luc files (PopCap's 0x56 chunk format; Lua 5.0 layout, debug info first)."""

import struct

HEADER = bytes.fromhex("1b4c75615601010404040608090908b6099368e7f57d41")

# Constants are (kind, value) with kind one of these; strings are bytes without the NUL.
NIL, NUM, INT, STR = "nil", "num", "int", "str"


class Proto:
    __slots__ = (
        "source linedefined ismethod nups numparams is_vararg maxstack "
        "lineinfo locvars upvalues k p code"
    ).split()

    def __init__(self, source=None):
        self.source = source
        self.linedefined = self.ismethod = 0
        self.nups = self.numparams = self.is_vararg = 0
        self.maxstack = 2
        self.lineinfo, self.locvars, self.upvalues = [], [], []
        self.k, self.p, self.code = [], [], []

    def walk(self, path="main"):
        yield path, self
        for i, c in enumerate(self.p):
            yield from c.walk("%s/%d" % (path, i))


class _Reader:
    def __init__(self, data):
        self.d, self.o = data, 0

    def take(self, fmt):
        v = struct.unpack_from(fmt, self.d, self.o)
        self.o += struct.calcsize(fmt)
        return v

    def int(self):
        return self.take("<i")[0]

    def string(self):
        n = self.take("<I")[0]
        if n == 0:
            return None
        s = self.d[self.o : self.o + n]
        if len(s) != n or s[-1:] != b"\0":
            raise ValueError("truncated or unterminated string at offset %d" % self.o)
        self.o += n
        return s[:-1]


def _constant(r):
    t = r.take("<B")[0]
    if t == 0:
        return NIL, None
    if t == 3:
        return NUM, r.take("<d")[0]
    if t == 4:
        return INT, r.int()
    if t == 5:
        return STR, r.string()
    raise ValueError("bad constant type %d at offset %d" % (t, r.o - 1))


def _proto(r):
    p = Proto(r.string())
    p.linedefined, p.ismethod = r.int(), r.int()
    p.nups, p.numparams, p.is_vararg, p.maxstack = r.take("<4B")
    p.lineinfo = list(r.take("<%di" % r.int()))
    p.locvars = [(r.string(), r.int(), r.int()) for _ in range(r.int())]
    p.upvalues = [r.string() for _ in range(r.int())]
    p.k = [_constant(r) for _ in range(r.int())]
    p.p = [_proto(r) for _ in range(r.int())]
    p.code = list(r.take("<%dI" % r.int()))
    return p


def undump(data):
    if data[: len(HEADER)] != HEADER:
        raise ValueError("not a PopCap 0x56 .luc file")
    r = _Reader(data)
    r.o = len(HEADER)
    p = _proto(r)
    if r.o != len(data):
        raise ValueError("%d trailing bytes" % (len(data) - r.o))
    return p


def dump(p):
    out = [HEADER]

    def num(*v):
        out.append(struct.pack("<%di" % len(v), *v))

    def string(s):
        if s is None:
            num(0)
        else:
            num(len(s) + 1)
            out.append(s + b"\0")

    def proto(p):
        string(p.source)
        num(p.linedefined, p.ismethod)
        out.append(bytes((p.nups, p.numparams, p.is_vararg, p.maxstack)))
        num(len(p.lineinfo), *p.lineinfo)
        num(len(p.locvars))
        for name, start, end in p.locvars:
            string(name)
            num(start, end)
        num(len(p.upvalues))
        for name in p.upvalues:
            string(name)
        num(len(p.k))
        for kind, v in p.k:
            if kind == NIL:
                out.append(b"\0")
            elif kind == NUM:
                out.append(b"\3" + struct.pack("<d", v))
            elif kind == INT:
                out.append(b"\4" + struct.pack("<i", v))
            else:
                out.append(b"\5")
                string(v)
        num(len(p.p))
        for c in p.p:
            proto(c)
        num(len(p.code))
        out.append(struct.pack("<%dI" % len(p.code), *p.code))

    proto(p)
    return b"".join(out)
