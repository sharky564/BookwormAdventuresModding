"""modkit.transform - composable bytecode-transform primitives.

Rules that let N mods stack safely on this 2000s-era PopCap VM (learned the hard way):
  1. Leave existing method bodies alone: only append a proto, append constants, splice a
     block into a body, or add a binding in main, so untouched bodies stay byte-for-byte
     identical and mods stack. New code is compiled by bwakit.poplua.
  2. Target protos by CONTENT, never by index: `function` names the method
     ("Book:HasPanCompleteDialog", resolved from the main chunk's bindings) and
     `markers` lists constants the proto must hold. Either must match exactly one proto.
  3. Compute indices dynamically (a new proto's index is len(protos) at append time),
     so two mods can each append without colliding.
  4. Spliced code loads globals with op 5, never op 42. Op 42 looks the name up on R0 (self)
     first, so in a plain function such as Tutorial.Chap4ScrambleUpdate, where R0 is nil,
     it raises "attempt to index a nil value" and stops the game.
  5. Every edit checks what it expects to find (`expect`, `expect_count`, a roster
     slot's old name) and fails the build instead of silently editing the wrong thing.

PopCap instruction layout (confirmed against the shipped game):
  iABC: op[0:6] | C[6:15] | B[15:24] | A[24:32]
  iABx: op[0:6] | Bx[6:24] | A[24:32]      constant in a B/C field = 250 + index (RK)
"""

import os
import re
import tempfile

from bwakit.bytecode import luc_file as T
from bwakit.bytecode.luc_disasm import opname
from bwakit.bytecode.edit import append_const, rk
from bwakit.game.encounters import repoint_path as _repoint_path, _s


def _iABC(op, A, B, C):
    assert 0 <= A <= 0xFF and 0 <= B <= 0x1FF and 0 <= C <= 0x1FF, (op, A, B, C)
    return op | (C << 6) | (B << 15) | (A << 24)


def _iABx(op, A, Bx):
    assert 0 <= A <= 0xFF and 0 <= Bx <= 0x3FFFF, (op, A, Bx)
    return op | (Bx << 6) | (A << 24)


# PopCap opcodes actually used by these transforms (verified in-engine)
OP_MOVE, OP_LOADK, OP_LOADBOOL = 0, 1, 2
OP_GETGLOBAL = 5  # plain global load: right in every function (`:name` in a method)
OP_GETTABLE, OP_SETTABLE, OP_SELF = 6, 9, 11
OP_JMP, OP_CALL, OP_RETURN = 22, 27, 29
OP_FORLOOP, OP_GETSCOPED, OP_CLOSURE = 30, 42, 48  # 42: bare name in a method, self first
OP_TFORPREP = 32
_PC_REL_JUMPS = (OP_JMP, OP_FORLOOP, OP_TFORPREP)  # sBx jumps needing fixup on splice
# EQ/LT/LE/TEST and TFORLOOP skip the next instruction; LOADBOOL does when C != 0.
_SKIPS_NEXT = (23, 24, 25, 26, 31)
_BIAS = 131071
# ops that leave R(A) alone (stores, jumps, tests, returns, loop steps, SETLIST)
_KEEPS_A = {7, 8, 9, 22, 23, 24, 25, 26, 29, 30, 31, 32, 33, 34, 37, 38, 39, 40, 41}
_SETTABLES = (9, 38, 39, 40)
SPLICING_OPS = {
    "append_bound_method",
    "append_script",
    "inject_self_call",
    "inject_global_call",
    "inject_self_global_calls",
    "force_return_false",
}


def _const_strs(proto):
    return [v.rstrip(b"\x00") for t, v in proto.consts if t == "str"]


def _const_index(proto, value):
    """Append (dedup) a string or number constant, return its index."""
    if isinstance(value, bool):
        raise ValueError("bool is not a constant; use LOADBOOL")
    if isinstance(value, str):
        return append_const(proto, ("str", value.encode() + b"\x00"))
    if isinstance(value, (int, float)):
        return append_const(proto, ("num", float(value)))
    raise TypeError("unsupported constant %r" % (value,))


def _rk(proto, value):
    """RK operand (250 + index) for a constant, appended if needed."""
    return rk(_const_index(proto, value))


def find_proto(chunk, markers):
    """Index of the UNIQUE proto whose string constants contain every marker.

    Raises if zero or multiple match, forcing the author to pick a specific-enough
    marker set. This is what replaces fragile hardcoded proto indices.
    """
    want = [m.encode() if isinstance(m, str) else m for m in markers]
    hits = [
        i for i, p in enumerate(chunk.protos) if all(m in _const_strs(p) for m in want)
    ]
    if len(hits) != 1:
        raise ValueError(
            "markers %r matched %d protos (need exactly 1)" % (markers, len(hits))
        )
    return hits[0]


def function_names(chunk):
    """{"Class:method" or "name": proto index} for every function the main chunk binds.

    A binding is CLOSURE R(c) followed (after its upvalue pseudo-ops) by a store of R(c):
    `Class.method = f` (SETTABLE-family, key a constant, table loaded by GETGLOBAL) or
    `name = f` (SETGLOBAL, or SETTABLE_G's global form). A later binding wins, as in
    the game, so a method a mod rebinds resolves to the new one."""
    code, K = chunk.code, chunk.consts

    def kname(i):
        return _s(K[i][1]) if 0 <= i < len(K) and K[i][0] == "str" else None

    owner, out = {}, {}
    for pc, w in enumerate(code):
        op, A = w & 0x3F, (w >> 24) & 0xFF
        if op in (OP_GETGLOBAL, OP_GETSCOPED):
            owner[A] = kname((w >> 6) & 0x3FFFF)
            continue
        if op not in _KEEPS_A:
            owner.pop(A, None)
        if op != OP_CLOSURE:
            continue
        n = (w >> 6) & 0x3FFFF
        j = pc + 1 + chunk.protos[n].nups
        if j >= len(code):
            continue
        s = code[j]
        sop, sA = s & 0x3F, (s >> 24) & 0xFF
        f15, f6 = (s >> 15) & 0x1FF, (s >> 6) & 0x1FF
        if sop in _SETTABLES and f6 == A and f15 >= 250 and owner.get(sA):
            out["%s:%s" % (owner[sA], kname(f15 - 250))] = n
        elif sop in (38, 39, 40) and sA == A and f15 == 0 and kname(f6):
            out[kname(f6)] = n
        elif sop == 7 and sA == A:
            out[kname((s >> 6) & 0x3FFFF)] = n
    return out


def function_proto(chunk, name):
    """Index of the proto bound to `name` ("Class:method", "Class.method" or "name")."""
    names = function_names(chunk)
    key = name.replace(".", ":")
    if key not in names:
        near = sorted(k for k in names if k.split(":")[-1] == key.split(":")[-1])
        raise ValueError(
            "no function %r in this script%s"
            % (name, (" (did you mean %s?)" % ", ".join(near)) if near else "")
        )
    return names[key]


def target_proto(chunk, op):
    """The proto an op targets: by `function` name, else by `markers`."""
    if op.get("function"):
        idx = function_proto(chunk, op["function"])
        if op.get("markers") and idx != find_proto(chunk, op["markers"]):
            raise ValueError("function %r doesn't hold markers %r" % (op["function"], op["markers"]))
        return idx
    if op.get("markers"):
        return find_proto(chunk, op["markers"])
    raise ValueError("op %r needs a 'function' or 'markers' target" % op["op"])


def _splice(code, lineinfo, at_pc, block):
    """Insert `block` (raw PopCap words) before `at_pc`.

    Fixes pc-relative jumps that straddle the insertion point and extends lineinfo
    to keep it the same length as code. A jump that targets `at_pc` keeps landing on
    the original instruction, so the block runs on fall-through only (a loop whose
    back-edge targets pc 0 doesn't re-run a prepended call). Inserting at pc 0 never
    straddles, so a prepended call leaves the original body byte-for-byte identical.
    """
    if not 0 <= at_pc <= len(code):
        raise ValueError("at_pc %d is outside the function (0..%d)" % (at_pc, len(code)))
    if at_pc > 0:
        prev = code[at_pc - 1]
        pop = prev & 0x3F
        if pop in _SKIPS_NEXT or (pop == OP_LOADBOOL and (prev >> 6) & 0x1FF):
            raise ValueError(
                "at_pc %d would split %s from the instruction it skips; pick another pc"
                % (at_pc, opname(pop))
            )
    n = len(block)
    fixed = list(code)
    for pc, ins in enumerate(fixed):
        if (ins & 0x3F) in _PC_REL_JUMPS:
            sbx = ((ins >> 6) & 0x3FFFF) - _BIAS
            tgt = pc + 1 + sbx
            delta = 0
            if pc < at_pc <= tgt:
                delta = n
            elif tgt < at_pc <= pc:
                delta = -n
            if delta:
                sbx += delta
                fixed[pc] = (ins & ~(0x3FFFF << 6)) | (((sbx + _BIAS) & 0x3FFFF) << 6)
    src_line = (
        lineinfo[at_pc] if at_pc < len(lineinfo) else (lineinfo[-1] if lineinfo else 0)
    )
    new_code = fixed[:at_pc] + list(block) + fixed[at_pc:]
    new_line = lineinfo[:at_pc] + [src_line] * n + lineinfo[at_pc:]
    return new_code, new_line


def _at(proto, op, ctx):
    """Current pc for an op's `at_pc` (given in vanilla coordinates): shifted past blocks
    other ops already spliced at or before it, then checked against `expect` (opnames
    of the instructions that must start there)."""
    at = op.get("at_pc", 0)
    pc = at + sum(n for p0, n in ctx.get(id(proto), []) if p0 <= at)
    want = op.get("expect")
    if want:
        want = [want] if isinstance(want, str) else want
        got = [opname(w & 0x3F) for w in proto.code[pc : pc + len(want)]]
        if got != want:
            raise ValueError(
                "%s: expected %s at pc %d, found %s (another game version, or the code moved)"
                % (op.get("function") or op.get("markers"), want, at, got)
            )
    return at, pc


def compile_popcap_script(lua_path, names=None):
    """Compile a file written in PopCap's own Lua dialect with bwakit.poplua;
    return its main FProto. `names` replaces each $KEY in the source first, so one
    file can serve several classes."""
    from bwakit.poplua import compile_source

    with open(lua_path, encoding="latin-1") as f:
        src = f.read()
    for k, v in (names or {}).items():
        src = src.replace("$" + k, v)
    left = re.search(r"\$[A-Z]+", src)
    if left:
        raise ValueError("%s: no value for %s" % (os.path.basename(lua_path), left.group()))
    data = compile_source(src, os.path.basename(lua_path))
    fd, tmp = tempfile.mkstemp(suffix=".luc")
    os.close(fd)
    try:
        with open(tmp, "wb") as f:
            f.write(data)
        return T.parse_full(tmp)
    finally:
        os.remove(tmp)


def compile_popcap_method(lua_path):
    """The one `function CLASS:M(...) { ... }` a PopCap-dialect file defines, as an FProto."""
    protos = compile_popcap_script(lua_path).protos
    if len(protos) != 1:
        raise ValueError("%s must define exactly one method" % os.path.basename(lua_path))
    return protos[0]


def append_bound_method(chunk, class_name, method_name, method_proto):
    """Append `method_proto` and bind `CLASS.METHOD = closure(N)` in main, just
    before main's final RETURN. Returns the new proto index N.

    Binding (verified): GETGLOBAL R0,K[class] ; CLOSURE R1,N ; SETTABLE R0,K[method],R1
    """
    if chunk.protos:
        method_proto.source = chunk.protos[0].source  # inherit the file's source tag
    N = len(chunk.protos)
    chunk.protos = list(chunk.protos) + [method_proto]
    idx_class = _const_index(chunk, class_name)
    binding = [
        _iABx(OP_GETGLOBAL, 0, idx_class),
        _iABx(OP_CLOSURE, 1, N),
        _iABC(OP_SETTABLE, 0, _rk(chunk, method_name), 1),
    ]
    ret_pc = max(i for i, w in enumerate(chunk.code) if (w & 0x3F) == OP_RETURN)
    chunk.code, chunk.lineinfo = _splice(chunk.code, chunk.lineinfo, ret_pc, binding)
    chunk.maxstack = max(chunk.maxstack, 2)
    return N


def append_script(chunk, script):
    """Run a whole compiled script (its main FProto) at the end of this script's main chunk:
    CLOSURE R0,N ; CALL R0. The game's functions exist by then, so the script can keep one
    under a new name and put a wrapper in its place without copying its body."""
    if chunk.protos:
        script.source = chunk.protos[0].source  # as append_bound_method does
    N = len(chunk.protos)
    chunk.protos = list(chunk.protos) + [script]
    ret_pc = max(i for i, w in enumerate(chunk.code) if (w & 0x3F) == OP_RETURN)
    block = [_iABx(OP_CLOSURE, 0, N), _iABC(OP_CALL, 0, 1, 1)]
    chunk.code, chunk.lineinfo = _splice(chunk.code, chunk.lineinfo, ret_pc, block)
    chunk.maxstack = max(chunk.maxstack, 2)
    return N


def _load_args(proto, args, base):
    """LOADK/LOADBOOL each {"str"|"num"|"bool": v} arg into R[base], R[base+1], ..."""
    block = []
    for j, a in enumerate(args):
        reg = base + j
        if "str" in a:
            block.append(_iABx(OP_LOADK, reg, _const_index(proto, a["str"])))
        elif "bool" in a:
            block.append(_iABC(OP_LOADBOOL, reg, 1 if a["bool"] else 0, 0))
        elif "num" in a:
            block.append(_iABx(OP_LOADK, reg, _const_index(proto, a["num"])))
        else:
            raise ValueError("bad arg %r (use {'str'|'num'|'bool': value})" % (a,))
    return block


def inject_self_call(proto, method_name, arg_regs, ret_reg, at_pc=0):
    """Splice `R[ret_reg] = self:method(R[arg_regs...])` at `at_pc`.

    Registers are by index; at pc 0 they are the method's parameters
    (R0 = self, R1 = first param, ...). Uses scratch registers above maxstack.
    SELF op 11, CALL op 27 (verified). The author must ensure the referenced
    registers hold the intended values at `at_pc`. Refuses a plain function: it has no self.
    """
    if not proto.lastlined:  # PopCap stores its is-a-method flag in this slot
        raise ValueError("inject_self_call needs a method (this function has no self)")
    M = proto.maxstack
    block = [_iABC(OP_SELF, M, 0, _rk(proto, method_name))]  # R[M]=self.method ; R[M+1]=self
    for j, a in enumerate(arg_regs):
        block.append(_iABC(OP_MOVE, M + 2 + j, a, 0))  # arg -> R[M+2+j]
    block.append(_iABC(OP_CALL, M, len(arg_regs) + 2, 2))  # B=self+nargs+1 ; C=1 result+1
    block.append(_iABC(OP_MOVE, ret_reg, M, 0))  # result -> R[ret_reg]
    proto.code, proto.lineinfo = _splice(proto.code, proto.lineinfo, at_pc, block)
    proto.maxstack = max(proto.maxstack, M + 2 + len(arg_regs))
    return len(block)


def inject_global_call(proto, global_name, method_name, args, at_pc=0):
    """Splice `GLOBAL.method(args...)` at `at_pc` (return value discarded).

    Each arg is {"str": s}, {"bool": b}, or {"num": n}. GETGLOBAL op 5, GETTABLE op 6,
    LOADK op 1, LOADBOOL op 2, CALL op 27.
    """
    M = proto.maxstack
    block = [
        _iABx(OP_GETGLOBAL, M, _const_index(proto, global_name)),
        _iABC(OP_GETTABLE, M, M, _rk(proto, method_name)),
    ]
    block += _load_args(proto, args, M + 1)
    block.append(_iABC(OP_CALL, M, len(args) + 1, 1))  # C=1 -> 0 results
    proto.code, proto.lineinfo = _splice(proto.code, proto.lineinfo, at_pc, block)
    proto.maxstack = max(proto.maxstack, M + 1 + len(args))
    return len(block)


def inject_self_global_calls(proto, calls, at_pc=0, then_return=False):
    """Splice one or more `GLOBAL:method(args...)` COLON calls (self = the global object) at
    `at_pc`, optionally followed by a bare `return`. Each call: GETGLOBAL -> SELF -> load
    args -> CALL with 0 results. Calls run sequentially so they reuse the same scratch
    registers. Used to make Tutorial.Chap4ScrambleUpdate immediately tear down its interrupt
    (RestoreState / RemoveOverlayCallback / IntroDialogComplete) instead of running the
    now-redundant scramble lesson, which conflicts with scramble being pre-enabled."""
    M = proto.maxstack
    block, need = [], M
    for c in calls:
        block.append(_iABx(OP_GETGLOBAL, M, _const_index(proto, c["global"])))
        block.append(_iABC(OP_SELF, M, M, _rk(proto, c["method"])))
        args = c.get("args", [])
        block += _load_args(proto, args, M + 2)
        block.append(_iABC(OP_CALL, M, len(args) + 2, 1))  # self + nargs ; 0 results
        need = max(need, M + 2 + len(args))
    if then_return:
        block.append(_iABC(OP_RETURN, 0, 1, 0))  # return (no values)
    proto.code, proto.lineinfo = _splice(proto.code, proto.lineinfo, at_pc, block)
    proto.maxstack = max(proto.maxstack, need + 1)
    return len(block)


def inject_return_false(proto, at_pc=0):
    """Prepend `return false` (LOADBOOL R0=false ; RETURN R0) at `at_pc`, short-circuiting a
    boolean predicate to false. Valid only for functions whose callers consume a single
    boolean result -- e.g. Book:HasPanCompleteDialog / HasVictoryCompleteDialog, where a
    false return makes the engine skip the conversation-panel cutscene and proceed."""
    block = [
        _iABC(OP_LOADBOOL, 0, 0, 0),  # R0 = false
        _iABC(OP_RETURN, 0, 2, 0),  # return R0 (one value)
    ]
    proto.code, proto.lineinfo = _splice(proto.code, proto.lineinfo, at_pc, block)
    return len(block)


# ---- creature stats, found by content --------------------------------------------------


def _walk(p):
    yield p
    for s in p.protos:
        yield from _walk(s)


def _kname(p, field):
    i = field - 250
    return _s(p.consts[i][1]) if 0 <= i < len(p.consts) else None


def _call_loadks(p, method):
    """pcs of the constant arguments of every `x:method(...)` call in proto p."""
    pcs = []
    for pc, w in enumerate(p.code):
        if (w & 0x3F) in (11, 36, 43) and _kname(p, (w >> 6) & 0x1FF) == method:
            A, j = (w >> 24) & 0xFF, pc + 1
            while (
                j < len(p.code)
                and (p.code[j] & 0x3F) == OP_LOADK
                and ((p.code[j] >> 24) & 0xFF) >= A + 2
            ):
                pcs.append(j)
                j += 1
    return pcs


def init_proto(chunk):
    """The creature's own Init: the proto that sets mName and calls a base-class Init."""
    hits = [p for p in chunk.protos if b"mName" in _const_strs(p) and _call_loadks(p, "Init")]
    if len(hits) != 1:
        raise ValueError("expected one creature Init, found %d" % len(hits))
    return hits[0]


def hp_sites(chunk):
    """[(proto, [pcs])] of the LOADKs that set a creature's health: the hp argument of its
    Init's base-class `Init(hp)` call, every constant `SetHealth(...)` argument (the
    multi-phase bosses re-arm each head inline), and the numbers its `BestiaryGetHealth`
    returns. Every BA1 creature has the Init site; only the Sphinx and Codex have more."""
    init = init_proto(chunk)
    sites = [(init, _call_loadks(init, "Init")[:1])]
    for p in _walk(chunk):
        sites.append((p, _call_loadks(p, "SetHealth")))
    for name, n in function_names(chunk).items():
        if name.endswith(":BestiaryGetHealth"):
            p = chunk.protos[n]
            sites.append(
                (
                    p,
                    [
                        pc
                        for pc, w in enumerate(p.code)
                        if (w & 0x3F) == OP_LOADK
                        and p.consts[(w >> 6) & 0x3FFFF][0] in ("int", "num")
                    ],
                )
            )
    return [(p, pcs) for p, pcs in sites if pcs]


def scale_health(chunk, factor):
    """Scale every health site of a creature script by `factor` (see hp_sites)."""
    from bwakit.bytecode.edit import scale_loadks

    return [r for p, pcs in hp_sites(chunk) for r in scale_loadks(p, pcs, factor)]


def _xp_writes(p):
    return [
        pc
        for pc, w in enumerate(p.code)
        if (w & 0x3F) in _SETTABLES and _kname(p, (w >> 15) & 0x1FF) == "mXP"
    ]


def base_stats(chunk):
    """(health, XP) a creature's Init gives it, as the script stands now."""
    p = init_proto(chunk)
    health = p.consts[(p.code[_call_loadks(p, "Init")[0]] >> 6) & 0x3FFFF][1]
    c = (p.code[_xp_writes(p)[-1]] >> 6) & 0x1FF
    return health, p.consts[c - 250][1]


def set_xp(chunk, value):
    """Make every `t.mXP = <anything>` in the creature's Init award `value` instead (a
    write inside `if gTimedMode` or from a register counts too)."""
    p = init_proto(chunk)
    hits = _xp_writes(p)
    if not hits:
        raise ValueError("creature Init never sets mXP")
    for pc in hits:
        w = p.code[pc]
        C = (w >> 6) & 0x1FF
        ctype = p.consts[C - 250][0] if C >= 250 else "int"
        ni = append_const(p, (ctype, int(value) if ctype == "int" else float(value)))
        p.code[pc] = (w & ~(0x1FF << 6)) | (rk(ni) << 6)
    return len(hits)


def load_chunk(path):
    return T.parse_full(path)


def save_chunk(chunk, path):
    data = T.emit_popcap(chunk)
    with open(path, "wb") as f:
        f.write(data)
    return data


def apply_op(chunk, op, mod_dir, ctx=None):
    """Apply one transform op (a dict from mod.json or a builder) to an in-memory chunk.
    `ctx` is per-file state shared by the ops on one chunk (splice offsets, so `at_pc`
    stays in vanilla coordinates however many blocks other mods spliced first)."""
    ctx = {} if ctx is None else ctx
    kind = op["op"]
    if kind == "append_bound_method":
        src = os.path.join(mod_dir, op["source"])
        append_bound_method(chunk, op["class"], op["method"], compile_popcap_method(src))
    elif kind == "append_script":
        src = os.path.join(mod_dir, op["source"])
        names = op.get("names")
        if op.get("base_stats"):  # $HEALTH and $XP, as read_base_stats found them
            names = dict(names or {}, **dict(zip(("HEALTH", "XP"), map(str, ctx["base_stats"]))))
        append_script(chunk, compile_popcap_script(src, names))
    elif kind in (
        "inject_self_call",
        "inject_global_call",
        "inject_self_global_calls",
        "force_return_false",
    ):
        p = chunk.protos[target_proto(chunk, op)]
        at, pc = _at(p, op, ctx)
        if kind == "inject_self_call":
            n = inject_self_call(p, op["method"], op["args"], op["ret"], pc)
        elif kind == "inject_global_call":
            n = inject_global_call(p, op["global"], op["method"], op["args"], pc)
        elif kind == "inject_self_global_calls":
            n = inject_self_global_calls(
                p, op["calls"], at_pc=pc, then_return=op.get("then_return", False)
            )
        else:
            n = inject_return_false(p, pc)
        ctx.setdefault(id(p), []).append((at, n))
    elif kind == "repoint_global":
        from bwakit.game import encounters as E

        if not E.repoint_global(chunk, op["from"], op["to"]):
            raise ValueError("repoint_global: %s is never loaded" % op["from"])
    elif kind == "patch_compare_const":
        from bwakit.bytecode.edit import patch_compare_rk

        patch_compare_rk(
            chunk.protos[target_proto(chunk, op)],
            op["opcode"],
            op["operand"],
            op["from"],
            op["to"],
        )
    elif kind == "patch_compare_all":
        from bwakit.bytecode.edit import patch_compare_rk_all

        n = patch_compare_rk_all(chunk, op["opcode"], op["operand"], op["from"], op["to"])
        want = op.get("expect_count")
        if not n or (want is not None and n != want):
            raise ValueError(
                "patch_compare_all op%d %s==%r patched %d sites, expected %s"
                % (op["opcode"], op["operand"], op["from"], n, want or "some")
            )
    elif kind == "rename_consts":
        # {old: new} for string constants, wherever the script uses them
        names, seen = op["names"], set()
        for p in (chunk, *chunk.protos):
            for i, (t, v) in enumerate(p.consts):
                old = _s(v) if t == "str" else None
                if old in names:
                    p.consts[i] = (t, names[old].encode() + b"\x00")
                    seen.add(old)
        if set(names) - seen:
            raise ValueError("rename_consts: never used: %s" % ", ".join(sorted(set(names) - seen)))
    elif kind == "read_base_stats":
        # A step of its own because scripts are appended after every scaling op has run.
        ctx["base_stats"] = base_stats(chunk)
    elif kind == "scale_health":
        scale_health(chunk, op["factor"])
    elif kind == "repoint_roster":
        # randomizer roster repoints: each moves one AddEnemy (books) / preloader (packs)
        # LOADK; the expected old value makes a moved pc fail instead of editing a stranger
        p = chunk.protos[op["proto_index"]]
        for pc, _kidx, val, *old in op["repoints"]:
            w = p.code[pc] if pc < len(p.code) else 0
            kidx = (w >> 6) & 0x3FFFF
            cur = _s(p.consts[kidx][1]) if (w & 0x3F) == OP_LOADK else None
            if old and cur != old[0]:
                raise ValueError("repoint_roster: pc %d loads %r, expected %r" % (pc, cur, old[0]))
            _repoint_path(p, pc, kidx, val)
    elif kind == "set_xp":
        set_xp(chunk, op["value"])
    else:
        raise ValueError("unknown transform op %r" % kind)
