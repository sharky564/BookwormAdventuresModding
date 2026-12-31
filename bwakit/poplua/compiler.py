"""Parser for PopCap's dialect: Lua 5.0.2's lparser.c with the game's changes.

Ported from the compiler inside BA1.exe (functions around 0x4d7040-0x4dd570); names follow
lparser.c. Compiling the original sources that ship with Volume 2 reproduces PopCap's .luc
files byte for byte, line numbers included; see verify.py.

lparser.c is Copyright (C) 1994-2004 Tecgraf, PUC-Rio (MIT, https://www.lua.org/license.html).
"""

import re

from .chunk import NUM, STR, Proto, dump
from .codegen import (
    BINOPS, UNARY_PRIORITY, VCALL, VFALSE, VGLOBAL, VINDEXED, VK, VLOCAL, VNIL, VNONRELOC,
    VRELOCABLE, VSCOPED, VTRUE, VUPVAL, VVOID, Exp, FuncState,
)  # fmt: skip
from .lexer import EOS, INTEGER, NAME, NUMBER, STRING, PopLuaError, tokenize
from .opcodes import (
    FIELDS_PER_FLUSH, NO_JUMP, OP_ADD, OP_CALL, OP_CALLSCOPED, OP_CLOSE, OP_CLOSURE,
    OP_DIV, OP_FORLOOP, OP_GETGLOBAL, OP_GETTABLE, OP_GETUPVAL, OP_LOADK, OP_MOD, OP_MOVE,
    OP_MUL, OP_NEWTABLE, OP_RETURN, OP_SELFAT, OP_SELFSCOPED, OP_SETGLOBAL, OP_SETLIST,
    OP_SETLISTO, OP_SETSCOPED, OP_SETTABLE, OP_SETUPVAL, OP_SUB, OP_TAILCALL,
    OP_TAILCALLSCOPED, OP_DEFGLOBAL, OP_TFORLOOP, OP_TFORPREP,
)  # fmt: skip

MULTRET = -1
_CHUNKNAME = re.compile(rb"// chunkname: (@[^\r\n]*)\s*\Z")
MAXEXPWHILE = 100
_BLOCK_FOLLOW = frozenset(["}", "else", "elseif", "end", "until", EOS])
_COMPOUND = {"+": OP_ADD, "-": OP_SUB, "*": OP_MUL, "/": OP_DIV, "%": OP_MOD}
_UNOPS = {"not": "not", "-": "-", "*": "*", "int": "int"}

# Body of the `Class:new(...)` that a class statement generates, exactly as the game emits it:
#   local obj = {}; setprot(obj); setmetatable(obj, self.mt); obj:Init(unpack(arg)); return obj
_NEW_BODY = (
    0x200000A, 0x3000005, 0x4010000, 0x301005B, 0x3000045, 0x4010000, 0x5003F06, 0x301805B,
    0x3013F4B, 0x5000105, 0x6008000, 0x501001B, 0x300005B, 0x201001D,
)  # fmt: skip


def int2fb(x):
    m = 0
    while x >= 16:
        x = (x + 1) >> 1
        m += 1
    return x if x < 8 else (m + 1) << 3 | (x - 8)


class Block:
    __slots__ = ("previous", "breaks", "continues", "nactvar", "upval", "breakable")

    def __init__(self, fs, breakable):
        self.previous, self.breakable = fs.bl, breakable
        self.breaks = self.continues = NO_JUMP
        self.nactvar, self.upval = fs.nactvar, False
        fs.bl = self


class Parser:
    def __init__(self, src, source, pos_lines=None):
        self.source = source
        # Set only by the decompiler's draft pass, which puts every token on its own line and so
        # must supply the line numbers __POS stands for.
        self.pos_lines = pos_lines
        self.toks = tokenize(src, source.decode("latin-1").lstrip("@"))
        self.i = -1  # current token
        self.lexed = -1  # last token read from the input (current, or the lookahead)
        self.lastline = 1
        self.fs = None
        self.level = 0

    # -- tokens
    @property
    def linenumber(self):
        return self.toks[self.lexed][2] if self.lexed >= 0 else 1

    def next(self):
        self.lastline = self.linenumber
        self.i += 1
        self.lexed = max(self.lexed, self.i)
        self.token, self.value, _ = self.toks[self.i]

    def lookahead(self):
        self.lexed = self.i + 1
        return self.toks[self.lexed][0]

    def error(self, msg):
        near = self.value.decode("latin-1") if isinstance(self.value, bytes) else self.token
        raise PopLuaError(
            "%s near '%s'" % (msg, near), self.linenumber,
            self.source.decode("latin-1").lstrip("@"),
        )  # fmt: skip

    def testnext(self, t):
        if self.token == t:
            self.next()
            return True
        return False

    def check(self, t):
        if not self.testnext(t):
            self.error("'%s' expected" % t)

    def check_match(self, what, who, line):
        if not self.testnext(what):
            self.error("'%s' expected (to close '%s' at line %d)" % (what, who, line))

    def checkname(self):
        if self.token != NAME:
            self.error("name expected")
        v = self.value
        self.next()
        return v

    def namek(self):
        return Exp(VK, self.fs.stringk(self.checkname()))

    # -- variables
    def new_localvar(self, name, pending):
        if self.fs.nactvar + len(pending) + 1 > 200:
            self.error("too many local variables")
        self.fs.f.locvars.append([name, 0, 0])
        pending.append(len(self.fs.f.locvars) - 1)

    def adjustlocalvars(self, pending):
        fs = self.fs
        for i in pending:
            fs.actvar.append(i)
            fs.f.locvars[i][1] = fs.pc

    def removevars(self, level):
        fs = self.fs
        while fs.nactvar > level:
            fs.f.locvars[fs.actvar.pop()][2] = fs.pc

    def create_local(self, name):
        pending = []
        self.new_localvar(name, pending)
        self.adjustlocalvars(pending)

    def singlevar(self, fs, name, base=True):
        if fs is None:
            return Exp(VGLOBAL, 255)
        for v in range(fs.nactvar - 1, -1, -1):
            if fs.f.locvars[fs.actvar[v]][0] == name:
                if not base:
                    bl = fs.bl
                    while bl and bl.nactvar > v:
                        bl = bl.previous
                    if bl:
                        bl.upval = True
                return Exp(VLOCAL, v)
        e = self.singlevar(fs.prev, name, False)
        if e.k == VGLOBAL:
            if base:
                if fs.f.ismethod:
                    e.k = VSCOPED
                e.info = fs.stringk(name)
        else:
            key = (e.k, e.info)
            if key not in fs.upv:
                if len(fs.upv) >= 32:
                    self.error("too many upvalues")
                fs.upv.append(key)
                fs.f.upvalues.append(name)
            e.info, e.k = fs.upv.index(key), VUPVAL
        return e

    def adjust_assign(self, nvars, nexps, e):
        fs = self.fs
        extra = nvars - nexps
        if e.k == VCALL:
            extra = max(extra + 1, 0)
            if extra:
                fs.reserve(extra - 1)
            fs.setcallreturns(e, extra)
        else:
            if e.k != VVOID:
                fs.exp2nextreg(e)
            if extra > 0:
                reg = fs.freereg
                fs.reserve(extra)
                fs.nil(reg, extra)

    # -- functions and blocks
    def open_func(self, line=0):
        p = Proto(self.source if self.fs is None else None)
        p.linedefined = line
        self.fs = FuncState(self, p, self.fs)
        return self.fs

    def close_func(self):
        fs = self.fs
        self.removevars(0)
        fs.abc(OP_RETURN, 0, 1, 0)
        fs.f.nups = len(fs.upv)
        fs.f.locvars = [tuple(v) for v in fs.f.locvars]
        self.fs = fs.prev
        return fs

    def pushclosure(self, func):
        fs = self.fs
        fs.f.p.append(func.f)
        e = Exp(VRELOCABLE, fs.abx(OP_CLOSURE, 0, len(fs.f.p) - 1))
        for k, info in func.upv:
            fs.abc(OP_MOVE if k == VLOCAL else OP_GETUPVAL, 0, info, 0)
        return e

    def leaveblock(self):
        fs = self.fs
        bl, fs.bl = fs.bl, fs.bl.previous
        self.removevars(bl.nactvar)
        if bl.upval:
            fs.abc(OP_CLOSE, bl.nactvar, 0, 0)
        fs.freereg = fs.nactvar
        fs.patchtohere(bl.breaks)

    def enterlevel(self):
        self.level += 1
        if self.level > 200:
            self.error("too many syntax levels")

    def chunk(self, multi=True):
        self.enterlevel()
        while self.token not in _BLOCK_FOLLOW:
            last = self.statement()
            self.testnext(";")
            self.fs.freereg = self.fs.nactvar
            if last or not multi:
                break
        self.level -= 1

    def block(self, multi=True):
        Block(self.fs, False)
        self.chunk(multi)
        self.leaveblock()

    def open_body(self):
        """After a loop or `if` head: (c_style, multi). `then`/`do` start a stock block that
        ends in `end`; `{` starts a braced block; anything else is a single statement."""
        if self.token in ("then", "do"):
            self.next()
            return False, True
        return True, self.testnext("{")

    def code_params(self, pending, dots):
        fs = self.fs
        self.adjustlocalvars(pending)
        if fs.nactvar > 100:
            self.error("too many parameters")
        fs.f.numparams, fs.f.is_vararg = fs.nactvar, int(dots)
        if dots:
            self.create_local(b"arg")
        fs.reserve(fs.nactvar)

    def body(self, needself, line, params=True):
        fs = self.open_func(line)
        if params:
            self.check("(")
        fs.f.ismethod = int(needself)
        if needself:
            self.create_local(b"self")
        pending, dots = [], False
        if params:
            if self.token != ")":
                while True:
                    if self.testnext("..."):
                        dots = True
                        break
                    self.new_localvar(self.checkname(), pending)
                    if not self.testnext(","):
                        break
        self.code_params(pending, dots)
        if params:
            self.check(")")
        start = self.linenumber
        brace = self.testnext("{")
        self.chunk()
        if brace:
            self.check_match("}", "{", start)
        else:
            self.check_match("end", "function", line)
        return self.pushclosure(self.close_func())

    # -- expressions
    def field(self, v):
        self.fs.exp2anyreg(v)
        self.next()
        self.fs.indexed(v, self.namek())

    def index(self):
        self.next()
        e = self.expr()
        self.fs.exp2val(e)
        self.check("]")
        return e

    def constructor(self):
        fs, line = self.fs, self.linenumber
        pc = fs.abc(OP_NEWTABLE, 0, 0, 0)
        t = Exp(VRELOCABLE, pc)
        fs.exp2nextreg(t)
        self.check("{")
        v = Exp()
        na = nh = pending = 0
        while True:
            self.testnext(";")
            if self.token == "}":
                break
            if v.k != VVOID:
                fs.exp2nextreg(v)
                v.k = VVOID
                if pending == FIELDS_PER_FLUSH:
                    fs.abx(OP_SETLIST, t.info, na - 1)
                    pending = 0
                    fs.freereg = t.info + 1
            if self.token == "[" or (self.token == NAME and self.lookahead() == "="):
                reg = fs.freereg
                if self.token == NAME:
                    nh += 1
                    key = self.namek()
                else:
                    key = self.index()
                self.check("=")
                fs.exp2rk(key)
                val = self.expr()
                c = fs.exp2rk(val)
                fs.abc(OP_SETTABLE, t.info, fs.exp2rk(key), c)
                fs.freereg = reg
            else:
                v = self.expr()
                na += 1
                pending += 1
            if not (self.testnext(",") or self.testnext(";")):
                break
        self.check_match("}", "{", line)
        if pending:
            if v.k == VCALL:
                fs.setcallreturns(v, MULTRET)
                fs.abx(OP_SETLISTO, t.info, na - 1)
            else:
                if v.k != VVOID:
                    fs.exp2nextreg(v)
                fs.abx(OP_SETLIST, t.info, na - 1)
            fs.freereg = t.info + 1
        fs.setb(pc, int2fb(na))
        fs.setc(pc, nh.bit_length())
        return t

    def pos(self):
        """__POS is {file, line}"""
        fs = self.fs
        pc = fs.abc(OP_NEWTABLE, 0, 0, 0)
        t = Exp(VRELOCABLE, pc)
        fs.exp2nextreg(t)
        line = self.linenumber if self.pos_lines is None else self.pos_lines.pop(0)
        src, line = fs.stringk(self.source), fs.intk(line)
        fs.reserve(2)
        fs.abx(OP_LOADK, t.info + 1, src)
        fs.abx(OP_LOADK, t.info + 2, line)
        fs.abx(OP_SETLIST, t.info, 1)
        fs.freereg = t.info + 1
        fs.setb(pc, 2)
        self.next()
        return t

    def explist1(self):
        n, e = 1, self.expr()
        while self.testnext(","):
            self.fs.exp2nextreg(e)
            e = self.expr()
            n += 1
        return n, e

    def funcargs(self, f):
        fs, line = self.fs, self.linenumber
        if self.token == "(":
            if line != self.lastline and self.pos_lines is None:
                self.error("ambiguous syntax (function call x new statement)")
            self.next()
            if self.token == ")":
                args = Exp()
            else:
                args = self.explist1()[1]
                fs.setcallreturns(args, MULTRET)
            self.check_match(")", "(", line)
        elif self.token == "{":
            args = self.constructor()
        elif self.token == STRING:
            args = Exp(VK, fs.stringk(self.value))
            self.next()
        else:
            self.error("function arguments expected")
        base = f.info
        if args.k == VCALL:
            nparams = MULTRET
        else:
            if args.k != VVOID:
                fs.exp2nextreg(args)
            nparams = fs.freereg - (base + 1)
        f.k, f.info = VCALL, fs.abc(OP_CALL, base, nparams + 1, 2)
        f.t = f.f = NO_JUMP
        fs.f.lineinfo[-1] = line
        fs.freereg = base + 1

    def prefixexp(self):
        if self.token == "(":
            line = self.linenumber
            self.next()
            v = self.expr()
            self.check_match(")", "(", line)
            self.fs.dischargevars(v)
            return v
        if self.token == ":":  # `:name` forces a global inside a method
            self.next()
            return Exp(VGLOBAL, self.fs.stringk(self.checkname()))
        if self.token == NAME:
            return self.singlevar(self.fs, self.checkname())
        self.error("unexpected symbol")

    def superexp(self):
        fs = self.fs
        cls = fs.prev and fs.prev.classname
        if not (fs.actvar and fs.f.locvars[fs.actvar[0]][0] == b"self" and cls):
            self.error("'super' only allowed in method calls")
        self.next()
        if self.token == ".":
            base = fs.stringk(b"base")
            name = fs.stringk(cls)
            v = Exp(VINDEXED, fs.freereg, fs.freereg + 1)
            fs.reserve(2)
            fs.abx(OP_GETGLOBAL, v.info, name)
            fs.abx(OP_LOADK, v.aux, base)
            self.field(v)
            return v
        if self.token != ":":
            self.error("':' expected in statement of form super:method")
        self.next()
        key = self.namek()
        v = Exp()
        reg = fs.exp2anyreg(v)
        fs.reserve(1)
        name = fs.stringk(cls)
        base = fs.stringk(b"base")
        fs.abx(OP_GETGLOBAL, reg, name)
        fs.abx(OP_LOADK, reg + 1, base)
        fs.abc(OP_GETTABLE, reg, reg, reg + 1)
        fs.abc(OP_MOVE, reg + 1, 0, 0)
        fs.abc(OP_SELFAT, reg, reg, fs.exp2rk(key))
        self.funcargs(v)
        return v

    def primaryexp(self):
        fs = self.fs
        v = self.prefixexp()
        while True:
            t = self.token
            if t == ".":
                self.field(v)
            elif t == "[":
                fs.exp2anyreg(v)
                fs.indexed(v, self.index())
            elif t == ":":
                self.next()
                fs.self_(v, self.namek())
                self.funcargs(v)
            elif t == "@":
                self.next()
                obj = self.prefixexp()
                self.check(":")
                fs.selfat(v, obj, self.namek())
                self.funcargs(v)
            elif t in ("(", STRING):
                if v.k == VSCOPED:
                    func = fs.freereg
                    v.k = VK
                    fs.reserve(2)
                    rk = fs.exp2rk(v)
                    fs.abc(OP_SELFSCOPED, func, 0, rk)
                    fs.freeexp(v)
                    v.k, v.info = VNONRELOC, func
                    self.funcargs(v)
                    fs.setop(v.info, OP_CALLSCOPED)
                else:
                    fs.exp2nextreg(v)
                    self.funcargs(v)
            else:
                return v

    def simpleexp(self):
        t = self.token
        if t == NUMBER:
            e = Exp(VK, self.fs.addk(NUM, self.value))
        elif t == INTEGER:
            e = Exp(VK, self.fs.intk(self.value))
        elif t == STRING:
            e = Exp(VK, self.fs.addk(STR, self.value))
        elif t in ("nil", "true", "false"):
            e = Exp({"nil": VNIL, "true": VTRUE, "false": VFALSE}[t])
        elif t == "{":
            return self.constructor()
        elif t == "function":
            self.next()
            return self.body(False, self.linenumber)
        elif t == "super":
            return self.superexp()
        elif t == "__POS":
            return self.pos()
        elif t in ("cobj", "Table"):
            self.error("'%s' address literals are debugger-only" % t)
        else:
            return self.primaryexp()
        self.next()
        return e

    def subexpr(self, limit, v=None):
        self.enterlevel()
        if v is None:
            op = _UNOPS.get(self.token)
            if op:
                self.next()
                v = self.subexpr(UNARY_PRIORITY)
                self.fs.prefix(op, v)
            else:
                v = self.simpleexp()
        while self.token in BINOPS and BINOPS[self.token][1] > limit:
            op = self.token
            self.next()
            self.fs.infix(op, v)
            self.fs.posfix(op, v, self.subexpr(BINOPS[op][2]))
        self.level -= 1
        return v

    def expr(self):
        return self.subexpr(-1)

    # -- statements
    def check_conflict(self, targets, v):
        fs, conflict = self.fs, False
        for lh in targets:
            if lh.k == VINDEXED:
                if lh.info == v.info:
                    conflict, lh.info = True, fs.freereg
                if lh.aux == v.info:
                    conflict, lh.aux = True, fs.freereg
        if conflict:
            fs.abc(OP_MOVE, fs.freereg, v.info, 0)
            fs.reserve(1)

    def targets(self, first):
        out = [first]
        while self.testnext(","):
            v = self.primaryexp()
            if v.k == VLOCAL:
                self.check_conflict(out, v)
            out.append(v)
        return out

    def assignment(self, first):
        fs = self.fs
        out = [first]
        if self.token == ",":
            for v in out:
                if not VLOCAL <= v.k <= VINDEXED:
                    self.error("syntax error")
            out = self.targets(first)
        for v in out:
            if not VLOCAL <= v.k <= VINDEXED:
                self.error("syntax error")
        store, op, step = fs.storevar, None, None
        if self.token in _COMPOUND:
            sign = self.token
            op = _COMPOUND[sign]
            self.next()
            if sign in "+-" and self.testnext(sign):
                step = Exp(VK, fs.intk(1))
            else:
                self.check("=")
        else:
            self.check("=")
        nexps, e = (1, step) if step else self.explist1()
        if op is not None and nexps == len(out):
            v = out.pop()
            fs.setcallreturns(e, 1)
            self.compound(op, v, e)
        elif op is not None:
            self.error("one value expected in compound assignment")
        else:
            self.store_all(out, nexps, e, store)
            return
        for v in reversed(out):
            store(v, Exp(VNONRELOC, fs.freereg - 1))

    def compound(self, op, v, e):
        fs = self.fs
        kind, info, aux = v.k, v.info, v.aux
        free = fs.freereg
        fs.dischargevars(v)
        fs.dischargevars(e)
        fs.freereg = free
        a = fs.exp2anyreg(v)
        fs.abc(op, a, a, fs.exp2anyreg(e))
        if kind == VLOCAL:
            fs.abc(OP_MOVE, info, a, 0)
        elif kind == VUPVAL:
            fs.abc(OP_SETUPVAL, a, info, 0)
        elif kind == VGLOBAL:
            fs.abx(OP_SETGLOBAL, a, info)
        elif kind == VSCOPED:
            fs.abx(OP_SETSCOPED, a, info)
        else:
            fs.abc(OP_SETTABLE, info, aux, a)

    def store_all(self, out, nexps, e, store):
        fs = self.fs
        if nexps == len(out):
            fs.setcallreturns(e, 1)
            store(out.pop(), e)
        else:
            self.adjust_assign(len(out), nexps, e)
            if nexps > len(out):
                fs.freereg -= nexps - len(out)
        for v in reversed(out):
            store(v, Exp(VNONRELOC, fs.freereg - 1))

    def defstat(self, const):
        """`def a.b = v;` / `const a.b = v;` / `def x;`"""
        self.next()
        out = self.targets(self.primaryexp())
        for v in out:
            if v.k not in (VGLOBAL, VSCOPED, VINDEXED):
                self.error("only globals and fields can be declared")
        if self.testnext("="):
            nexps, e = self.explist1()
        else:
            if self.token != ";":
                self.error("';' or '=' expected")
            self.next()
            nexps, e = 0, Exp()
        self.store_all(out, nexps, e, lambda v, e: self.fs.storedef(v, e, const))

    def cond(self):
        fs = self.fs
        if self.token == "(":
            line = self.linenumber
            self.next()
            v = self.expr()
            self.check_match(")", "(", line)
            fs.dischargevars(v)
            if self.token in BINOPS:
                v = self.subexpr(-1, v)
        else:
            v = self.expr()
        if v.k == VNIL:
            v.k = VFALSE
        fs.goiftrue(v)
        fs.patchtohere(v.t)
        return v

    def whilestat(self, line):
        fs = self.fs
        self.next()
        whileinit = fs.jump()
        expinit = fs.getlabel()
        if self.token == "(":
            start = self.linenumber
            self.next()
            v = self.expr()
            self.check_match(")", "(", start)
        else:
            v = self.expr()
        if v.k == VK:
            v.k = VTRUE
        lineexp = self.linenumber
        fs.goiffalse(v)
        v.f = fs.concat(v.f, fs.jpc)
        fs.jpc = NO_JUMP
        saved = fs.f.code[expinit:]
        if len(saved) > MAXEXPWHILE:
            self.error("'while' condition too complex")
        del fs.f.code[expinit:], fs.f.lineinfo[expinit:]
        bl = Block(fs, True)
        start = self.linenumber
        c_style, multi = self.open_body()
        blockinit = fs.getlabel()
        self.block(multi)
        fs.patchtohere(whileinit)
        fs.patchtohere(bl.continues)
        if v.t != NO_JUMP:
            v.t += fs.pc - expinit
        if v.f != NO_JUMP:
            v.f += fs.pc - expinit
        for ins in saved:
            fs.code(ins, lineexp)
        self.close_body(c_style, multi, "while", line, start)
        self.leaveblock()
        fs.patchlist(v.t, blockinit)
        fs.patchtohere(v.f)

    def close_body(self, c_style, multi, what, line, start):
        if not c_style:
            self.check_match("end", what, line)
        elif multi:
            self.check_match("}", "{", start)

    def repeatstat(self, line):
        fs = self.fs
        init = fs.getlabel()
        bl = Block(fs, True)
        self.next()
        start = self.linenumber
        brace = self.testnext("{")
        self.block()
        if brace:
            self.check_match("}", "{", start)
        self.check_match("until", "repeat", line)
        if bl.continues != NO_JUMP:
            # The game's compiler never patches these: the loop would hang.
            self.error("'continue' does not work inside repeat-until")
        v = self.cond()
        fs.patchlist(v.f, init)
        self.leaveblock()

    def forbody(self, base, line, pending, isnum):
        fs, start = self.fs, self.linenumber
        self.adjustlocalvars(pending)
        c_style, multi = self.open_body()
        bl = Block(fs, True)
        prep = fs.getlabel()
        self.block(multi)
        fs.patchtohere(prep - 1)
        fs.patchtohere(bl.continues)
        if isnum:
            end = fs.asbx(OP_FORLOOP, base, NO_JUMP)
        else:
            fs.abc(OP_TFORLOOP, base, 0, len(pending) - 3)
        fs.f.lineinfo[-1] = line
        fs.patchlist(end if isnum else fs.jump(), prep)
        self.leaveblock()
        if c_style and multi:
            self.check_match("}", "{", start)
        return c_style

    def forstat(self, line):
        fs = self.fs
        Block(fs, False)
        self.next()
        paren = self.testnext("(")
        pending, base = [], fs.freereg
        name = self.checkname()

        def nextreg():
            fs.exp2nextreg(self.expr())

        def number(v):
            fs.abx(OP_LOADK, fs.freereg, fs.intk(v))
            fs.reserve(1)

        if self.token in ("=", "<"):
            for n in (name, b"_forlimit", b"_forstep"):
                self.new_localvar(n, pending)
            if self.testnext("="):
                nextreg()
                self.check(",")
                nextreg()
                if self.testnext(","):
                    nextreg()
                else:
                    number(1)
                fs.abc(OP_SUB, base, base, base + 2)
            else:  # for (i < n): 0 .. n-1
                self.next()
                number(0)
                nextreg()
                number(1)
                fs.abc(OP_SUB, base, base, base + 2)
                fs.abc(OP_SUB, base + 1, base + 1, base + 2)
            fs.jump()
            isnum = True
        elif self.token in (",", "in"):
            for n in (b"(for generator)", b"(for state)", name):
                self.new_localvar(n, pending)
            while self.testnext(","):
                self.new_localvar(self.checkname(), pending)
            self.check("in")
            line = self.linenumber
            n, e = self.explist1()
            self.adjust_assign(len(pending), n, e)
            fs.checkstack(3)
            fs.asbx(OP_TFORPREP, base, NO_JUMP)
            isnum = False
        else:
            self.error("'=', '<' or 'in' expected")
        if paren:
            self.check(")")
        if not self.forbody(base, line, pending, isnum):
            self.check_match("end", "for", line)
        self.leaveblock()

    def test_then_block(self):
        self.next()
        v = self.cond()
        start = self.linenumber
        c_style, multi = self.open_body()
        self.block(multi)
        if c_style and multi:
            self.check_match("}", "{", start)
        return v, c_style

    def ifstat(self, line):
        fs = self.fs
        escape = NO_JUMP
        v, c_style = self.test_then_block()
        while True:
            if c_style and self.token == "else" and self.lookahead() == "if":
                self.next()  # `else if` is `elseif`
            elif self.token != "elseif":
                break
            escape = fs.concat(escape, fs.jump())
            fs.patchtohere(v.f)
            v, c_style = self.test_then_block()
        if self.token == "else":
            start = self.linenumber
            escape = fs.concat(escape, fs.jump())
            fs.patchtohere(v.f)
            self.next()
            brace = c_style and self.testnext("{")
            self.block(brace or not c_style)
            if brace:
                self.check_match("}", "{", start)
        else:
            escape = fs.concat(escape, v.f)
        fs.patchtohere(escape)
        if not c_style:
            self.check_match("end", "if", line)

    def localfunc(self):
        fs, pending = self.fs, []
        self.new_localvar(self.checkname(), pending)
        v = Exp(VLOCAL, fs.freereg)
        fs.reserve(1)
        self.adjustlocalvars(pending)
        fs.storevar(v, self.body(False, self.linenumber))
        fs.f.locvars[fs.actvar[-1]][1] = fs.pc

    def localstat(self):
        pending = []
        while True:
            self.new_localvar(self.checkname(), pending)
            if not self.testnext(","):
                break
        nexps, e = self.explist1() if self.testnext("=") else (0, Exp())
        self.adjust_assign(len(pending), nexps, e)
        self.adjustlocalvars(pending)

    def funcstat(self, line):
        fs = self.fs
        self.next()
        first = self.checkname()
        v = self.singlevar(fs, first)
        while self.token == ".":
            self.field(v)
        needself = self.token == ":"
        if needself:
            fs.classname = first
            self.field(v)
        e = self.body(needself, line)
        fs.classname = None
        if v.k == VGLOBAL:
            fs.storedef(v, e, False)
        else:
            fs.storevar(v, e)
        fs.f.lineinfo[-1] = line

    def classstat(self):
        """class Name [: Parent] (';' | [params] { constructor })"""
        fs = self.fs
        self.next()
        name = self.checkname()
        parent = self.checkname() if self.testnext(":") else None
        r = fs.freereg
        fs.reserve(5)
        k = fs.stringk
        kname, kclassname, knew, kmt, kindex = map(
            k, (name, b"classname", b"new", b"mt", b"__index")
        )

        def setfield(table, key, value):  # table[key] = value, key staged in r+4
            fs.abx(OP_LOADK, r + 4, key)
            fs.abc(OP_SETTABLE, table, r + 4, value)

        fs.abc(OP_NEWTABLE, r, 0, 0)
        fs.abx(OP_DEFGLOBAL, r, kname)
        fs.abx(OP_LOADK, r + 1, kclassname)
        fs.abx(OP_LOADK, r + 2, kname)
        fs.abc(OP_SETTABLE, r, r + 1, r + 2)
        fs.abc(OP_NEWTABLE, r + 1, 0, 1)
        setfield(r + 1, kindex, r)
        setfield(r, kmt, r + 1)
        if parent:
            kparent, kgetclass, kbase, ksetmt = map(
                k, (parent, b"getclass", b"base", b"setmetatable")
            )
            fs.abx(OP_GETGLOBAL, r + 1, kgetclass)
            fs.abx(OP_LOADK, r + 2, kparent)
            fs.abc(OP_CALL, r + 1, 2, 2)
            setfield(r, kbase, r + 1)
            fs.abx(OP_LOADK, r + 4, kmt)
            fs.abc(OP_GETTABLE, r + 3, r + 1, r + 4)
            fs.abx(OP_GETGLOBAL, r + 1, ksetmt)
            fs.abc(OP_MOVE, r + 2, r, 0)
            fs.abc(OP_CALL, r + 1, 3, 1)
        new = self.open_func(self.linenumber)
        new.f.ismethod, new.f.maxstack = 1, 7
        self.create_local(b"self")
        self.code_params([], True)
        self.create_local(b"obj")
        for s in (b"setprot", b"setmetatable", b"mt", b"Init", b"unpack"):
            new.stringk(s)
        for ins in _NEW_BODY:
            new.code(ins)
        fs.exp2reg(self.pushclosure(self.close_func()), r + 1)
        setfield(r, knew, r + 1)
        fs.freereg -= 5
        if self.token not in ("(", "{"):
            if not self.testnext(";"):
                self.error("';' or constructor expected after class name")
            return
        r = fs.freereg
        fs.reserve(2)
        kinit = k(b"Init")
        fs.abx(OP_GETGLOBAL, r, kname)
        fs.abx(OP_LOADK, r + 1, kinit)
        fs.classname = name
        e = self.body(True, self.linenumber, params=self.token == "(")
        fs.classname = None
        fs.storedef(Exp(VINDEXED, r, r + 1), e, False)

    def exprstat(self):
        v = self.superexp() if self.token == "super" else self.primaryexp()
        if v.k == VCALL:
            self.fs.setcallreturns(v, 0)
        else:
            self.assignment(v)

    def retstat(self):
        fs = self.fs
        self.next()
        first = nret = 0
        if self.token not in _BLOCK_FOLLOW and self.token != ";":
            nret, e = self.explist1()
            if e.k == VCALL:
                fs.setcallreturns(e, MULTRET)
                if nret == 1:
                    scoped = fs.f.code[e.info] & 63 == OP_CALLSCOPED
                    fs.setop(e.info, OP_TAILCALLSCOPED if scoped else OP_TAILCALL)
                first, nret = fs.nactvar, MULTRET
            elif nret == 1:
                first = fs.exp2anyreg(e)
            else:
                fs.exp2nextreg(e)
                first = fs.nactvar
        fs.abc(OP_RETURN, first, nret + 1, 0)

    def jumpstat(self, attr):
        fs, word = self.fs, self.token
        self.next()
        bl, upval = fs.bl, False
        while bl and not bl.breakable:
            upval |= bl.upval
            bl = bl.previous
        if not bl:
            self.error("no loop to %s" % word)
        if upval:
            fs.abc(OP_CLOSE, bl.nactvar, 0, 0)
        setattr(bl, attr, fs.concat(getattr(bl, attr), fs.jump()))

    def statement(self):
        """Parse one statement; true if it must be the last in its block."""
        t, line = self.token, self.linenumber
        if t == "if":
            self.ifstat(line)
        elif t == "while":
            self.whilestat(line)
        elif t in ("{", "do"):
            self.next()
            self.block()
            self.check_match("}" if t == "{" else "end", t, line)
        elif t == "for":
            self.forstat(line)
        elif t == "repeat":
            self.repeatstat(line)
        elif t == "function":
            if self.fs.prev:
                self.error("named functions can only be defined at file level")
            self.funcstat(line)
        elif t == "local":
            self.next()
            if self.testnext("function"):
                self.localfunc()
            else:
                self.localstat()
        elif t in ("def", "const"):
            self.defstat(t == "const")
        elif t == "class":
            self.classstat()
        elif t == "return":
            self.retstat()
            return True
        elif t in ("break", "continue"):
            self.jumpstat(t + "s")
            return True
        else:
            self.exprstat()
        return False


def compile_proto(src, source="@script.lua", pos_lines=None):
    """Compile dialect source (bytes or str) to a Proto."""
    if isinstance(src, str):
        src = src.encode("latin-1")
    if isinstance(source, str):
        source = source.encode("latin-1")
    p = Parser(src, source, pos_lines)
    p.open_func()
    p.next()
    p.chunk()
    if p.token != EOS:
        p.error("<eof> expected")
    return p.close_func().f


def compile_source(src, source=None):
    """Compile dialect source to .luc bytes. `source` is the chunk name the game shows in error
    messages, e.g. "@scripts\\\\tiles\\\\GarnetTile.lua". By default it comes from the
    `// chunkname:` comment the decompiler leaves on the last line."""
    if isinstance(src, str):
        src = src.encode("latin-1")
    if source is None:
        m = _CHUNKNAME.search(src)
        source = m[1] if m else b"@script.lua"
    return dump(compile_proto(src, source))
