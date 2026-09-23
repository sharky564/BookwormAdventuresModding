"""Disassembler for PopCap 0x56 Lua bytecode (Bookworm Adventures Deluxe).

Instruction encoding (recovered from the engine's luaV_execute):
  opcode = ins & 0x3F                       (low 6 bits; 49 opcodes, 0..48)
  A      = (ins >> 24) & 0xFF               (iABC A field)
  B      = (ins >> 15) & 0x1FF              (stock B's role, RK-encoded)
  C      = (ins >> 6)  & 0x1FF              (stock C's role, RK-encoded)
  Bx     = (ins >> 6)  & 0x3FFFF            (iABx)
  sBx    = Bx - 131071
  RK(x): x >= 250 -> constant K[x-250];  else register R[x]   (threshold 250)

Opcodes 0..30 follow stock Lua 5.1's order; 31..48 are PopCap's own
(OPNAMES below). The global-table-constructor store is op 38-40.

Proto layout (PopCap-reordered):
  header(23) + source string
  proto: linedefined(i32) lastlined(i32) nups(u8) nparams(u8) vararg(u8)
         maxstack(u8)
         sizelineinfo(u32) + lineinfo(i32*)
         sizelocvars(u32) + locvars         (debug-first ordering)
         sizeupvalues(u32) + upvalue-names
         sizek(u32) + constants  (type 0 nil,1 bool,3 f64,4 i32,5 string)
         sizep(u32) + nested protos (recursive)
         sizecode(u32) + code (u32 instructions)
"""

import struct

RK_THRESHOLD = 250

# PopCap 0x56 opcode map, recovered from luaV_execute's 49-entry dispatch table
# (VA 0x4619a4) by disassembling EVERY handler and reading its actual work
# (FPU ops for arithmetic, helper-call fingerprints, string refs, jump/loop
# patterns), corroborated with opcode frequency across 621 scripts and the
# fully-decoded Consts.luc. The opcode numbering is REORDERED from stock 5.1.
#
# Confidence:
#   CONFIRMED  - identified from decisive handler evidence (FPU op, referenced
#                string like "next", or validated decode).
#   '~' suffix - a variant that shares/branches into another op's handler and
#                differs only in minor return/dispatch handling (e.g. several
#                CALL forms); semantics for disassembly reading are equivalent.
# opcode map deduplicated: single source of truth is luc_transcode.POPCAP_OPS
from bwakit.bytecode.luc_transcode import POPCAP_OPS

# POPCAP_OPS is the community map the transcoder keys on. What each op does, per the
# transcoder's special cases and the corpus: 31 is the generic-for step and 32 its entry
# jump (all 814 op 32s target an op 31), 33/34 are SETLIST (fixed count / to the top),
# 36/43 are SELF, 37 SETGLOBAL, 17 MOD, 46 FLOOR. 16 and 47 never occur.
OPNAMES = {
    **POPCAP_OPS,
    16: "OP16",
    17: "MOD",
    31: "TFORLOOP",
    32: "TFORPREP",
    33: "SETLIST",
    34: "SETLIST_TOP",
    36: "SELF~",
    37: "SETGLOBAL~",
    43: "SELF~",
    46: "FLOOR",
    47: "OP47",
}


def opname(op):
    return OPNAMES.get(op, f"OP{op}")


def decode_insn(ins):
    # b and c take stock 5.1's roles: PopCap stores B at >>15 and C at >>6. So
    # SETTABLE R(A)[RK(b)]:=RK(c), GETTABLE R(A):=R(b)[RK(c)], CALL b-1 args, c-1 results.
    op = ins & 0x3F
    a = (ins >> 24) & 0xFF
    b = (ins >> 15) & 0x1FF
    c = (ins >> 6) & 0x1FF
    bx = (ins >> 6) & 0x3FFFF
    sbx = bx - 131071
    return op, a, b, c, bx, sbx


def rk(field, consts):
    if field >= RK_THRESHOLD:
        idx = field - RK_THRESHOLD
        v = consts[idx] if 0 <= idx < len(consts) else f"K?{idx}"
        return f"K[{idx}]={v!r}"
    return f"R{field}"


class Proto:
    def __init__(self):
        self.linedefined = self.lastlined = 0
        self.nups = self.nparams = self.vararg = self.maxstack = 0
        self.consts = []
        self.code = []
        self.protos = []
        self.source = ""


def _read_string(data, off):
    n = struct.unpack_from("<I", data, off)[0]
    off += 4
    if n == 0:
        return "", off
    s = data[off : off + n].rstrip(b"\x00").decode("latin-1")
    return s, off + n


def _read_constants(data, off):
    sizek = struct.unpack_from("<I", data, off)[0]
    off += 4
    ks = []
    for _ in range(sizek):
        t = data[off]
        off += 1
        if t == 0:
            ks.append(None)
        elif t == 1:
            ks.append(bool(data[off]))
            off += 1
        elif t == 3:
            ks.append(struct.unpack_from("<d", data, off)[0])
            off += 8
        elif t == 4:
            ks.append(struct.unpack_from("<i", data, off)[0])
            off += 4
        elif t == 5:
            s, off = _read_string(data, off)
            ks.append(s)
        else:
            raise ValueError(f"bad const type {t} at {off - 1}")
    return ks, off


def _read_proto(data, off):
    p = Proto()
    # Every proto (top-level and nested) begins with a source string
    # (empty for nested protos).
    p.source, off = _read_string(data, off)
    p.linedefined, p.lastlined = struct.unpack_from("<ii", data, off)
    off += 8
    p.nups, p.nparams, p.vararg, p.maxstack = data[off : off + 4]
    off += 4
    # debug-first: lineinfo, locvars, upvalues
    sizelineinfo = struct.unpack_from("<I", data, off)[0]
    off += 4
    off += 4 * sizelineinfo
    sizelocvars = struct.unpack_from("<I", data, off)[0]
    off += 4
    for _ in range(sizelocvars):
        _, off = _read_string(data, off)  # varname
        off += 8  # startpc, endpc
    sizeupval = struct.unpack_from("<I", data, off)[0]
    off += 4
    for _ in range(sizeupval):
        _, off = _read_string(data, off)
    # constants
    p.consts, off = _read_constants(data, off)
    # nested protos
    sizep = struct.unpack_from("<I", data, off)[0]
    off += 4
    for _ in range(sizep):
        child, off = _read_proto(data, off)
        p.protos.append(child)
    # code
    sizecode = struct.unpack_from("<I", data, off)[0]
    off += 4
    p.code = [struct.unpack_from("<I", data, off + 4 * i)[0] for i in range(sizecode)]
    off += 4 * sizecode
    return p, off


def parse(path):
    data = open(path, "rb").read()
    assert data[:4] == b"\x1bLua" and data[4] == 0x56, "not a PopCap 0x56 .luc"
    off = 23
    proto, off = _read_proto(data, off)
    return proto


def disasm_proto(p, consts=None, indent=0):
    consts = p.consts
    pad = "  " * indent
    out = [
        f"{pad}; proto params={p.nparams} stack={p.maxstack} "
        f"consts={len(p.consts)} code={len(p.code)}"
    ]
    for i, ins in enumerate(p.code):
        op, a, b, c, bx, sbx = decode_insn(ins)
        nm = opname(op)
        base = nm.rstrip("~")
        if base == "SETTABLE_G":  # a global store when the key field is 0 and C a string
            is_global = b == 0 and c < min(250, len(consts)) and isinstance(consts[c], str)
            base = "SETGLOBAL" if is_global else "SETTABLE"
        if base == "LOADK":
            s = (
                f"R{a} := K[{bx}]={consts[bx]!r}"
                if bx < len(consts)
                else f"R{a} := K?{bx}"
            )
        elif base in ("GETGLOBAL", "SETGLOBAL"):
            g = consts[bx] if bx < len(consts) else f"K?{bx}"
            s = f"R{a} := _G[{g!r}]" if base == "GETGLOBAL" else f"_G[{g!r}] := R{a}"
        elif base == "SETTABLE":
            s = f"R{a}[{rk(b, consts)}] := {rk(c, consts)}"
        elif base == "GETTABLE":
            s = f"R{a} := R{b}[{rk(c, consts)}]"
        elif base == "NEWTABLE":
            s = f"R{a} := {{}}"
        elif base == "SELF":
            s = f"R{a + 1} := R{b}; R{a} := R{b}[{rk(c, consts)}]"
        elif base == "CALL":
            na = (b - 1) if b else "var"
            nr = (c - 1) if c else "var"
            s = f"call R{a}, args={na}, results={nr}"
        elif base == "RETURN":
            s = f"return R{a}..(+{(b - 1) if b else 'var'})"
        elif base in ("JMP", "TFORPREP"):
            s = f"-> pc{sbx:+d}"
        elif base == "MOVE":
            s = f"R{a} := R{b}"
        elif base == "CLOSURE":
            s = f"R{a} := closure(proto[{bx}])"
        elif base in ("ADD", "SUB", "MUL", "DIV", "MOD"):
            symn = {"ADD": "+", "SUB": "-", "MUL": "*", "DIV": "/", "MOD": "%"}[base]
            s = f"R{a} := {rk(b, consts)} {symn} {rk(c, consts)}"
        elif base in ("UNM", "NOT", "LEN", "FLOOR"):
            s = f"R{a} := {base.lower()} R{b}"
        elif base == "CONCAT":
            s = f"R{a} := concat(R{b}..R{c})"
        elif base in ("EQ", "LT", "LE"):
            s = f"if ({rk(b, consts)} {base} {rk(c, consts)}) != {a}: pc++"
        elif base == "TEST":
            s = f"if bool(R{a}) != {c}: pc++"
        elif base == "FORLOOP":  # Lua 5.0's: R(A) is the counter and the loop variable
            s = f"R{a} += R{a + 2}; loop while within R{a + 1} -> pc{sbx:+d}"
        elif base == "TFORLOOP":  # PopCap's own layout: table in R(A), vars from R(A+2)
            s = f"R{a + 2}, R{a + 3} := next entry of R{a}"
        elif base == "SETLIST":  # c is the running element count - 1
            s = f"R{a}[..] := R{a + 1}..  ({c + 1} elements so far)"
        elif base == "SETLIST_TOP":
            s = f"R{a}[..] := R{a + 1}..top"
        else:
            s = f"A={a} B={b} C={c} Bx={bx} sBx={sbx}"
        out.append(f"{pad}[{i:3}] {nm:12} {s}")
    for child in p.protos:
        out.append(f"{pad}--- nested proto ---")
        out.append(disasm_proto(child, indent=indent + 1))
    return "\n".join(out)


if __name__ == "__main__":
    import sys

    p = parse(sys.argv[1])
    print(disasm_proto(p))


# Operand-role helpers.
# A=(ins>>24)&0xFF. For EVERY iABC op, F15=(ins>>15)&0x1FF plays stock 5.1's B role and
# F6=(ins>>6)&0x1FF its C role (decode_insn returns them as b, c) -- cross-checked
# instruction by instruction against the transcoded stock .luac:
#   SETTABLE R(A)[RK(F15)] := RK(F6)          GETTABLE R(A) := R(F15)[RK(F6)]
#   SELF R(A+1) := R(F15); R(A) := R(F15)[RK(F6)]      CALL nargs+1 = F15, nresults+1 = F6
#   arithmetic and compares: left = F15, right = F6
def tbl_settable(ins):
    """Return (table_reg, key_rk, val_rk) for a SETTABLE instruction."""
    a = (ins >> 24) & 0xFF
    f6 = (ins >> 6) & 0x1FF
    f15 = (ins >> 15) & 0x1FF
    return a, f15, f6


def tbl_gettable(ins):
    """Return (dst_reg, table_rk, key_rk) for a GETTABLE instruction."""
    a = (ins >> 24) & 0xFF
    f6 = (ins >> 6) & 0x1FF
    f15 = (ins >> 15) & 0x1FF
    return a, f15, f6


def self_method(ins):
    """Return (base_reg, obj_rk, method_rk) for a SELF instruction."""
    a = (ins >> 24) & 0xFF
    f6 = (ins >> 6) & 0x1FF
    f15 = (ins >> 15) & 0x1FF
    return a, f15, f6
