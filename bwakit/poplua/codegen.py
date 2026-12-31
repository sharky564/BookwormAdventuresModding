"""Code generator: Lua 5.0.2's lcode.c with PopCap's changes.

Function names follow lcode.c so the two can be read side by side. The original is
Copyright (C) 1994-2004 Tecgraf, PUC-Rio (MIT licence, https://www.lua.org/license.html).
"""

from .chunk import INT, NIL, NUM, STR
from .opcodes import (
    BIAS, MAXARG_BX, MAXARG_C, MAXSTACK, NO_JUMP, NO_REG, TESTS, abc, abx,
    OP_ADD, OP_CONCAT, OP_CONSTGLOBAL, OP_CONSTTABLE, OP_DEFGLOBAL, OP_DEFTABLE, OP_EQ,
    OP_GETGLOBAL, OP_GETSCOPED, OP_GETTABLE, OP_GETUPVAL, OP_INT, OP_JMP, OP_LE, OP_LOADBOOL,
    OP_LOADK, OP_LOADNIL, OP_LT, OP_MOVE, OP_NOT, OP_SELF, OP_SELFAT, OP_SETGLOBAL,
    OP_SETSCOPED, OP_SETTABLE, OP_SETUPVAL, OP_SIZE, OP_TEST, OP_UNM,
)  # fmt: skip

# expression kinds, in PopCap's order (VSCOPED is new)
(VVOID, VNIL, VTRUE, VFALSE, VK, VLOCAL, VUPVAL, VGLOBAL, VSCOPED, VINDEXED, VJMP,
 VRELOCABLE, VNONRELOC, VCALL) = range(14)  # fmt: skip

BINOPS = {
    op: (i, left, right)
    for i, (op, left, right) in enumerate(
        [
            ("+", 6, 6), ("-", 6, 6), ("*", 7, 7), ("/", 7, 7), ("^", 10, 9), ("%", 7, 7),
            ("..", 5, 4), ("~=", 3, 3), ("==", 3, 3), ("<", 3, 3), ("<=", 3, 3), (">", 3, 3),
            (">=", 3, 3), ("and", 2, 2), ("or", 1, 1),
        ]
    )
}  # fmt: skip
_COMPARE = {"~=": OP_EQ, "==": OP_EQ, "<": OP_LT, "<=": OP_LE, ">": OP_LT, ">=": OP_LE}
UNARY_PRIORITY = 8


class Exp:
    __slots__ = ("k", "info", "aux", "t", "f")

    def __init__(self, k=VVOID, info=0, aux=0):
        self.k, self.info, self.aux, self.t, self.f = k, info, aux, NO_JUMP, NO_JUMP

    def set(self, o):
        self.k, self.info, self.aux, self.t, self.f = o.k, o.info, o.aux, o.t, o.f


class FuncState:
    def __init__(self, ls, proto, prev):
        self.ls, self.f, self.prev = ls, proto, prev
        self.h = {}
        self.bl = None
        self.lasttarget = 0
        self.jpc = NO_JUMP
        self.freereg = 0
        self.actvar = []  # indices into f.locvars
        self.upv = []  # (kind, info)
        self.classname = None  # class whose method is being compiled, for `super`

    @property
    def pc(self):
        return len(self.f.code)

    @property
    def nactvar(self):
        return len(self.actvar)

    # -- emission
    def code(self, ins, line=None):
        jpc, self.jpc = self.jpc, NO_JUMP
        self.patchlistaux(jpc, self.pc, NO_REG, self.pc, NO_REG, self.pc)
        self.f.code.append(ins)
        self.f.lineinfo.append(self.ls.lastline if line is None else line)
        return self.pc - 1

    def abc(self, op, a, b, c):
        return self.code(abc(op, a, b, c))

    def abx(self, op, a, bx):
        return self.code(abx(op, a, bx))

    def asbx(self, op, a, sbx):
        return self.code(abx(op, a, sbx + BIAS))

    def seta(self, pc, a):
        self.f.code[pc] = self.f.code[pc] & 0xFFFFFF | a << 24

    def setb(self, pc, b):
        self.f.code[pc] = self.f.code[pc] & ~(511 << 15) | b << 15

    def setc(self, pc, c):
        self.f.code[pc] = self.f.code[pc] & ~(511 << 6) | c << 6

    def setop(self, pc, op):
        self.f.code[pc] = self.f.code[pc] & ~63 | op

    # -- jumps
    def jump(self):
        jpc, self.jpc = self.jpc, NO_JUMP
        j = self.asbx(OP_JMP, 0, NO_JUMP)
        return self.concat(j, jpc)

    def condjump(self, op, a, b, c):
        self.abc(op, a, b, c)
        return self.jump()

    def fixjump(self, pc, dest):
        off = dest - (pc + 1)
        if abs(off) > BIAS:
            self.ls.error("control structure too long")
        self.f.code[pc] = self.f.code[pc] & ~(MAXARG_BX << 6) | (off + BIAS) << 6

    def getlabel(self):
        self.lasttarget = self.pc
        return self.pc

    def getjump(self, pc):
        off = (self.f.code[pc] >> 6 & MAXARG_BX) - BIAS
        return NO_JUMP if off == NO_JUMP else pc + 1 + off

    def jumpcontrol(self, pc):
        return pc - 1 if pc >= 1 and self.f.code[pc - 1] & 63 in TESTS else pc

    def need_value(self, lst, cond):
        while lst != NO_JUMP:
            i = self.f.code[self.jumpcontrol(lst)]
            if i & 63 != OP_TEST or i >> 6 & 511 != cond:
                return True
            lst = self.getjump(lst)
        return False

    def patchlistaux(self, lst, ttarget, treg, ftarget, freg, dtarget):
        while lst != NO_JUMP:
            nxt = self.getjump(lst)
            c = self.jumpcontrol(lst)
            i = self.f.code[c]
            if i & 63 != OP_TEST:
                self.fixjump(lst, dtarget)
            else:
                reg, target = (treg, ttarget) if i >> 6 & 511 else (freg, ftarget)
                self.seta(c, i >> 15 & 511 if reg == NO_REG else reg)
                self.fixjump(lst, target)
            lst = nxt

    def patchlist(self, lst, target):
        if target == self.pc:
            self.patchtohere(lst)
        else:
            self.patchlistaux(lst, target, NO_REG, target, NO_REG, target)

    def patchtohere(self, lst):
        self.getlabel()
        self.jpc = self.concat(self.jpc, lst)

    def concat(self, l1, l2):
        if l2 == NO_JUMP:
            return l1
        if l1 == NO_JUMP:
            return l2
        lst = l1
        while (nxt := self.getjump(lst)) != NO_JUMP:
            lst = nxt
        self.fixjump(lst, l2)
        return l1

    # -- registers
    def checkstack(self, n):
        new = self.freereg + n
        if new > self.f.maxstack:
            if new >= MAXSTACK:
                self.ls.error("function or expression too complex")
            self.f.maxstack = new

    def reserve(self, n):
        self.checkstack(n)
        self.freereg += n

    def freeregister(self, reg):
        if self.nactvar <= reg < MAXSTACK:
            self.freereg -= 1

    def freeexp(self, e):
        if e.k == VNONRELOC:
            self.freeregister(e.info)

    # -- constants
    def addk(self, kind, v):
        key = (kind, v)
        i = self.h.get(key)
        if i is None:
            i = self.h[key] = len(self.f.k)
            if i > MAXARG_BX:
                self.ls.error("constant table overflow")
            self.f.k.append(key)
        return i

    def stringk(self, s):
        return self.addk(STR, s)

    def intk(self, v):
        return self.addk(INT, ((v + (1 << 31)) & 0xFFFFFFFF) - (1 << 31))

    # -- expressions
    def nil(self, frm, n):
        if self.pc > self.lasttarget and self.pc:
            prev = self.f.code[-1]
            if prev & 63 == OP_LOADNIL:
                pfrom, pto = prev >> 24, prev >> 15 & 511
                if pfrom <= frm <= pto + 1:
                    if frm + n - 1 > pto:
                        self.setb(self.pc - 1, frm + n - 1)
                    return
        self.abc(OP_LOADNIL, frm, frm + n - 1, 0)

    def setcallreturns(self, e, n):
        if e.k == VCALL:
            self.setc(e.info, n + 1)
            if n == 1:
                e.k, e.info = VNONRELOC, self.f.code[e.info] >> 24

    def dischargevars(self, e):
        k = e.k
        if k == VLOCAL:
            e.k = VNONRELOC
        elif k == VUPVAL:
            e.info, e.k = self.abc(OP_GETUPVAL, 0, e.info, 0), VRELOCABLE
        elif k == VGLOBAL:
            e.info, e.k = self.abx(OP_GETGLOBAL, 0, e.info), VRELOCABLE
        elif k == VSCOPED:
            e.info, e.k = self.abx(OP_GETSCOPED, 0, e.info), VRELOCABLE
        elif k == VINDEXED:
            self.freeregister(e.aux)
            self.freeregister(e.info)
            e.info, e.k = self.abc(OP_GETTABLE, 0, e.info, e.aux), VRELOCABLE
        elif k == VCALL:
            self.setcallreturns(e, 1)

    def discharge2reg(self, e, reg):
        self.dischargevars(e)
        k = e.k
        if k == VNIL:
            self.nil(reg, 1)
        elif k in (VFALSE, VTRUE):
            self.abc(OP_LOADBOOL, reg, int(k == VTRUE), 0)
        elif k == VK:
            self.abx(OP_LOADK, reg, e.info)
        elif k == VRELOCABLE:
            self.seta(e.info, reg)
        elif k == VNONRELOC:
            if reg != e.info:
                self.abc(OP_MOVE, reg, e.info, 0)
        else:
            return
        e.info, e.k = reg, VNONRELOC

    def discharge2anyreg(self, e):
        if e.k != VNONRELOC:
            self.reserve(1)
            self.discharge2reg(e, self.freereg - 1)

    def exp2reg(self, e, reg):
        self.discharge2reg(e, reg)
        if e.k == VJMP:
            e.t = self.concat(e.t, e.info)
        if e.t != e.f:
            p_f = p_t = NO_JUMP
            if self.need_value(e.t, 1) or self.need_value(e.f, 0):
                fj = NO_JUMP if e.k == VJMP else self.jump()
                self.getlabel()
                p_f = self.abc(OP_LOADBOOL, reg, 0, 1)
                self.getlabel()
                p_t = self.abc(OP_LOADBOOL, reg, 1, 0)
                self.patchtohere(fj)
            final = self.getlabel()
            self.patchlistaux(e.f, p_f, NO_REG, final, reg, p_f)
            self.patchlistaux(e.t, final, reg, p_t, NO_REG, p_t)
        e.f = e.t = NO_JUMP
        e.info, e.k = reg, VNONRELOC

    def exp2nextreg(self, e):
        self.dischargevars(e)
        self.freeexp(e)
        self.reserve(1)
        self.exp2reg(e, self.freereg - 1)

    def exp2anyreg(self, e):
        self.dischargevars(e)
        if e.k == VNONRELOC:
            if e.t == e.f:
                return e.info
            if e.info >= self.nactvar:
                self.exp2reg(e, e.info)
                return e.info
        self.exp2nextreg(e)
        return e.info

    def exp2val(self, e):
        if e.t != e.f:
            self.exp2anyreg(e)
        else:
            self.dischargevars(e)

    def exp2rk(self, e):
        self.exp2val(e)
        if e.k == VNIL and len(self.f.k) + MAXSTACK <= MAXARG_C:
            e.info, e.k = self.addk(NIL, None), VK
            return e.info + MAXSTACK
        if e.k == VK and e.info + MAXSTACK <= MAXARG_C:
            return e.info + MAXSTACK
        return self.exp2anyreg(e)

    def storevar(self, var, e):
        if var.k == VLOCAL:
            self.freeexp(e)
            self.exp2reg(e, var.info)
            return
        if var.k == VUPVAL:
            self.abc(OP_SETUPVAL, self.exp2anyreg(e), var.info, 0)
        elif var.k == VGLOBAL:
            self.abx(OP_SETGLOBAL, self.exp2anyreg(e), var.info)
        elif var.k == VSCOPED:
            self.abx(OP_SETSCOPED, self.exp2anyreg(e), var.info)
        elif var.k == VINDEXED:
            rk = self.exp2rk(e)
            self.abc(OP_SETTABLE, var.info, var.aux, rk)
        self.freeexp(e)

    def storedef(self, var, e, const):
        """`def`/`const`: create the key as declared. In a method the target is self."""
        if var.k == VGLOBAL:
            op = OP_CONSTGLOBAL if const else OP_DEFGLOBAL
            self.abx(op, self.exp2anyreg(e), var.info)
        else:
            op = OP_CONSTTABLE if const else OP_DEFTABLE
            if var.k == VSCOPED:
                var.k = VK
                key = self.exp2rk(var)
                self.abc(op, 0, key, self.exp2rk(e))
            else:
                self.abc(op, var.info, var.aux, self.exp2rk(e))
        self.freeexp(e)

    def self_(self, e, key):
        self.exp2anyreg(e)
        self.freeexp(e)
        func = self.freereg
        self.reserve(2)
        rk = self.exp2rk(key)
        self.abc(OP_SELF, func, e.info, rk)
        self.freeexp(key)
        e.info, e.k = func, VNONRELOC

    def selfat(self, e, obj, key):
        """`T@obj:m(...)`: look m up in T, pass obj as self. The VM takes self from the
        register the preceding MOVE wrote."""
        func = self.exp2anyreg(e)
        if func < self.nactvar:
            # PopCap's compiler reuses the local's register for the call and destroys it.
            self.ls.error("the table in `T@obj:m()' must not be a local variable")
        self.exp2anyreg(obj)
        self.freeexp(e)
        self.freeexp(obj)
        self.reserve(2)
        self.abc(OP_MOVE, self.freereg, obj.info, 0)
        rk = self.exp2rk(key)
        self.abc(OP_SELFAT, func, func, rk)
        self.freeexp(key)
        e.info, e.k = func, VNONRELOC

    def invertjump(self, e):
        c = self.jumpcontrol(e.info)
        self.seta(c, int(self.f.code[c] >> 24 == 0))

    def jumponcond(self, e, cond):
        if e.k == VRELOCABLE and self.f.code[e.info] & 63 == OP_NOT:
            b = self.f.code[e.info] >> 15 & 511
            self.f.code.pop()
            self.f.lineinfo.pop()
            return self.condjump(OP_TEST, NO_REG, b, int(not cond))
        self.discharge2anyreg(e)
        self.freeexp(e)
        return self.condjump(OP_TEST, NO_REG, e.info, cond)

    def goiftrue(self, e):
        self.dischargevars(e)
        if e.k in (VK, VTRUE):
            pc = NO_JUMP
        elif e.k == VFALSE:
            pc = self.jump()
        elif e.k == VJMP:
            self.invertjump(e)
            pc = e.info
        else:
            pc = self.jumponcond(e, 0)
        e.f = self.concat(e.f, pc)

    def goiffalse(self, e):
        self.dischargevars(e)
        if e.k in (VNIL, VFALSE):
            pc = NO_JUMP
        elif e.k == VTRUE:
            pc = self.jump()
        elif e.k == VJMP:
            pc = e.info
        else:
            pc = self.jumponcond(e, 1)
        e.t = self.concat(e.t, pc)

    def indexed(self, t, k):
        t.aux = self.exp2rk(k)
        t.k = VINDEXED

    def _unary(self, op, e):
        self.exp2anyreg(e)
        self.freeexp(e)
        e.info, e.k = self.abc(op, 0, e.info, 0), VRELOCABLE

    def prefix(self, op, e):
        if op == "not":
            self.dischargevars(e)
            if e.k in (VNIL, VFALSE):
                e.k = VTRUE
            elif e.k in (VK, VTRUE):
                e.k = VFALSE
            elif e.k == VJMP:
                self.invertjump(e)
            else:
                self.discharge2anyreg(e)
                self.freeexp(e)
                e.info, e.k = self.abc(OP_NOT, 0, e.info, 0), VRELOCABLE
            e.f, e.t = e.t, e.f
        elif op == "*":
            self._unary(OP_SIZE, e)
        else:
            self.exp2val(e)
            kind, v = self.f.k[e.info] if e.k == VK else (None, None)
            if op == "-":
                if kind == NUM:
                    e.info = self.addk(NUM, -v)
                elif kind == INT:
                    e.info = self.intk(-v)
                else:
                    self._unary(OP_UNM, e)
            elif kind == NUM:  # int(2.5) folds
                e.info = self.intk(int(v))
            elif kind != INT:
                self._unary(OP_INT, e)

    def infix(self, op, v):
        if op == "and":
            self.goiftrue(v)
            self.patchtohere(v.t)
            v.t = NO_JUMP
        elif op == "or":
            self.goiffalse(v)
            self.patchtohere(v.f)
            v.f = NO_JUMP
        elif op == "..":
            self.exp2nextreg(v)
        else:
            self.exp2rk(v)

    def posfix(self, op, e1, e2):
        if op == "and":
            self.dischargevars(e2)
            f = self.concat(e1.f, e2.f)
            e1.set(e2)
            e1.f = f
        elif op == "or":
            self.dischargevars(e2)
            t = self.concat(e1.t, e2.t)
            e1.set(e2)
            e1.t = t
        elif op == "..":
            self.exp2val(e2)
            if e2.k == VRELOCABLE and self.f.code[e2.info] & 63 == OP_CONCAT:
                self.freeexp(e1)
                self.setb(e2.info, e1.info)
                e1.k, e1.info = e2.k, e2.info
            else:
                self.exp2nextreg(e2)
                self.freeexp(e2)
                self.freeexp(e1)
                e1.info, e1.k = self.abc(OP_CONCAT, 0, e1.info, e2.info), VRELOCABLE
        else:
            o1 = self.exp2rk(e1)
            o2 = self.exp2rk(e2)
            self.freeexp(e2)
            self.freeexp(e1)
            if op in _COMPARE:
                if op in (">", ">="):
                    o1, o2 = o2, o1
                e1.info = self.condjump(_COMPARE[op], int(op != "~="), o1, o2)
                e1.k = VJMP
            else:
                e1.info, e1.k = self.abc(OP_ADD + BINOPS[op][0], 0, o1, o2), VRELOCABLE
