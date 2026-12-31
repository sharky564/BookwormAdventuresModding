"""Decompiler: .luc -> PopCap-dialect source that compiles back to the same bytes.

Three passes:
  1. Function rebuilds statements from the instructions, using the debug info PopCap left in
     every file (local names and scopes, line numbers).
  2. Printer turns them into a flat list of tokens.
  3. layout() compiles a draft with one token per line. The draft's line info then says which
     token produced each instruction's line number, so the original line numbers can be copied
     onto the tokens.
Nothing here is trusted: verify.py recompiles the result and compares it with the original.
"""

import re

from .chunk import INT, NIL, NUM, STR, undump
from .codegen import BINOPS, UNARY_PRIORITY
from .compiler import compile_proto
from .lexer import KEYWORDS
from .opcodes import *  # noqa: F403
from .opcodes import MAXARG_C, MAXSTACK, NAMES, fields

_ARITH = {OP_ADD: "+", OP_SUB: "-", OP_MUL: "*", OP_DIV: "/", OP_POW: "^", OP_MOD: "%"}
_UNARY = {OP_UNM: "-", OP_NOT: "not", OP_SIZE: "*", OP_INT: "int"}
_IDENT = re.compile(rb"[A-Za-z_][A-Za-z0-9_]*\Z")
_CONDS = (OP_EQ, OP_LT, OP_LE, OP_TEST)


class DecompileError(Exception):
    pass


def is_name(s):
    return bool(_IDENT.match(s)) and s.decode() not in KEYWORDS


def neg(e):
    """Logical negation, pushed down to the leaves (it compiles the same either way)."""
    t = e[0]
    if t == "or":
        return ("and", neg(e[1]), neg(e[2]))
    if t == "and":
        return ("or", neg(e[1]), neg(e[2]))
    if t == "un" and e[1] == "not":
        return e[2]
    if t == "bin" and e[1] in ("==", "~="):
        return ("bin", "~=" if e[1] == "==" else "==", e[2], e[3])
    return ("un", "not", e)


def index(obj, key):
    return ("superindex", key[2]) if obj == ("superbase",) else ("index", obj, key)


class Function:
    def __init__(self, proto, parent=None):
        self.p, self.parent = proto, parent
        self.F = [fields(w) for w in proto.code]
        self.st = []  # expressions in temporaries, first is register nact
        self.late = None  # register loaded after the one above it: left side of an `op=`
        self.act = []  # names of active locals
        self.nextloc = 0
        self.loops = []  # (continue target, exit pc)
        self.find_loops()

    def fail(self, pc, msg):
        raise DecompileError("pc %d (line %d): %s" % (pc, self.p.lineinfo[pc], msg))

    # -- code queries
    def op(self, pc):
        return self.F[pc][0] if 0 <= pc < len(self.F) else -1

    def tgt(self, pc):
        return pc + 1 + self.F[pc][5]

    def ujmp(self, pc):
        """An unconditional forward JMP (not the second half of a test)?"""
        return (
            self.op(pc) == OP_JMP
            and self.op(pc - 1) not in (*_CONDS, OP_TFORLOOP)
            and self.F[pc][5] >= 0
        )

    def find_loops(self):
        back = {}
        for pc, f in enumerate(self.F):
            if f[0] == OP_JMP and f[5] < 0 and self.op(pc - 1) != OP_TFORLOOP:
                back.setdefault(self.tgt(pc), []).append(pc)
        self.whiles, self.while_cond, self.repeats = {}, {}, {}
        for b, js in back.items():
            w = self.tgt(b - 1) if b and self.ujmp(b - 1) else None
            if w is not None and w <= js[-1]:
                self.whiles[b - 1] = (w, js[-1] + 1)
                self.while_cond[w] = b - 1
                js = [j for j in js if j < w]
            if js:
                self.repeats[b] = js[-1] + 1

    # -- registers
    @property
    def nact(self):
        return len(self.act)

    @property
    def free(self):
        return len(self.act) + len(self.st)

    def take(self, pc, *regs):
        """Expressions for the operands; temporaries must be on top of the stack and are freed."""
        out = []
        temps = set()
        for r in regs:
            if r >= MAXSTACK:
                out.append(self.const(r - MAXSTACK))
            elif r < self.nact:
                out.append(("local", self.act[r]))
            elif r < self.free:
                out.append(self.st[r - self.nact])
                temps.add(r)
            else:
                self.fail(pc, "register %d is empty" % r)
        if temps:
            if temps != set(range(min(temps), self.free)):
                self.fail(pc, "operands %s are not on top of the stack" % sorted(temps))
            del self.st[min(temps) - self.nact :]
        return out

    def dest(self):
        """The register the next new temporary goes to."""
        if len(self.st) > 1 and self.st[-2] == ("hole",):
            return self.free - 2
        return self.free

    def push(self, pc, reg, e):
        if len(self.st) > 1 and self.st[-2] == ("hole",) and reg == self.free - 2:
            self.st[-2] = e
            self.late = reg
            return
        if reg == self.free + 1:  # `x op= a * b` settles the right side's register last
            self.st.append(("hole",))
        if reg != self.free:
            self.fail(pc, "expected a write to register %d, got %d" % (self.free, reg))
        self.st.append(e)

    def const(self, i):
        kind, v = self.p.k[i]
        if kind == NIL:
            return ("nil",)
        minus = v is not None and kind in (INT, NUM) and v < 0 and (kind, -v) in self.p.k[:i]
        return ("k", kind, v, i, minus)

    def name_const(self, pc, e):
        if e[0] != "k" or e[1] != STR or not is_name(e[2]):
            self.fail(pc, "method name is not an identifier")
        return e[2]

    def glob(self, bx):
        return ("global", self.p.k[bx][1], bool(self.p.ismethod))

    # -- one instruction of an expression or simple statement
    def step(self, pc):
        """Execute one instruction. Returns (next pc, statement or None)."""
        op, a, b, c, bx, _ = self.F[pc]
        nxt = pc + 1
        F, k = self.F, self.p.k
        if op == OP_MOVE:
            for q in (pc + 1, pc + 2):  # T@obj:m()
                if self.op(q) == OP_SELFAT and F[q][1] + 2 == a and (
                    q == pc + 1 or (F[pc + 1][0] == OP_LOADK and F[pc + 1][1] == a)
                ):
                    key = k[F[pc + 1][4]][1] if q > pc + 1 else k[F[q][3] - MAXSTACK][1]
                    obj = self.take(pc, b)[0]
                    func = self.take(pc, F[q][1])[0]
                    self.push(pc, F[q][1], ("selfat", func, obj, key))
                    self.st.append(("selfslot",))
                    return q + 1, None
            e = self.take(pc, b)[0]
        elif op == OP_LOADK:
            e = self.const(bx)
            f = F[nxt]
            if f[0] in (OP_SELF, OP_SELFSCOPED) and f[3] == a == f[1] + 2:
                # The method name's constant index is too big for an operand.
                return self.method(nxt, e)
        elif op == OP_LOADBOOL:
            if c:
                self.fail(pc, "stray LOADBOOL pair")
            e = ("true",) if b else ("false",)
        elif op == OP_LOADNIL:
            stores = [self.act[r] for r in range(a, min(b + 1, self.nact))]
            for r in range(max(a, self.nact), b + 1):
                self.push(pc, r, ("nil",))
            if stores:
                if self.st:
                    if len(self.st) != b + 1 - max(a, self.nact):
                        return self.store(pc, nxt, ("local", stores[0]), ("nil",))
                    self.fail(pc, "LOADNIL covers locals and temporaries")
                return nxt, ("seq", [("assign", [("local", n)], [("nil",)]) for n in stores])
            return nxt, None
        elif op == OP_GETUPVAL:
            e = ("local", self.p.upvalues[b])
        elif op == OP_GETGLOBAL:
            base = (
                F[pc + 1][0] == OP_LOADK and F[pc + 1][1] == a + 1
                and k[F[pc + 1][4]] == (STR, b"base")
                and F[pc + 2][:4] == (OP_GETTABLE, a, a, a + 1)
                and k[bx][1] == self.classname()
            )  # fmt: skip
            if base:
                q = pc + 4
                if F[pc + 3][:3] == (OP_MOVE, a + 1, 0):
                    if self.op(q) == OP_LOADK and self.op(q + 1) == OP_SELFAT:
                        q += 1
                    if self.op(q) == OP_SELFAT and F[q][1] == a:
                        key = k[F[q - 1][4] if q > pc + 4 else F[q][3] - MAXSTACK][1]
                        self.push(pc, a, ("supercall", key))
                        self.st.append(("selfslot",))
                        return q + 1, None
                nxt, e = pc + 3, ("superbase",)
            else:
                e = self.glob(bx)
        elif op == OP_GETSCOPED:
            e = ("global", k[bx][1], False)
        elif op == OP_GETTABLE:
            temps = [r for r in (b, c) if self.nact <= r < MAXSTACK]
            if temps and a == self.dest():  # table still in use: first half of `t.x op= v`
                e = ("compound", b, c)
            else:
                e = index(*self.take(pc, b, c))
        elif op in _ARITH:
            if a == b:
                left = self.st[b - self.nact] if self.nact <= b < self.free else None
                # `op=` evaluates its right side first and always puts it in a register.
                late = left and (self.nact <= c < b or (self.late == b and c == b + 1))
                if left and left[0] in ("global", "index", "superindex", "local") and b < c < self.free:
                    right = self.st[c - self.nact]
                    late = late or right[0] == "compound" or (
                        right[0] == "k" and right[3] + MAXSTACK <= MAXARG_C
                    )
                if (b < self.nact and F[nxt][:3] == (OP_MOVE, a, a)) or late or (
                    left and left[0] == "compound"
                ):
                    return self.compound(pc, _ARITH[op], left)
            e = ("bin", _ARITH[op], *self.take(pc, b, c))
        elif op in _UNARY:
            e = ("un", _UNARY[op], self.take(pc, b)[0])
        elif op == OP_CONCAT:
            parts = self.take(pc, *range(b, c + 1))
            e = parts[-1]
            for p in reversed(parts[:-1]):
                e = ("bin", "..", p, e)
        elif op == OP_NEWTABLE:
            if (
                F[pc + 1][:2] == (OP_LOADK, a + 1) and F[pc + 2][:2] == (OP_LOADK, a + 2)
                and F[pc + 3][0] == OP_SETLIST and F[pc + 3][1] == a and b == 2 and not c
                and k[F[pc + 1][4]] == (STR, self.source()) and k[F[pc + 2][4]][0] == INT
            ):  # fmt: skip
                nxt, e = pc + 4, ("pos", k[F[pc + 2][4]][1])
            else:
                e = ("table", [], c, [])
        elif op in (OP_SETLIST, OP_SETLISTO):
            i = a - self.nact
            self.flush_items(pc, i)
            return nxt, None
        elif op in (OP_SELF, OP_SELFSCOPED):
            return self.method(pc, self.const(c - MAXSTACK) if c >= MAXSTACK else None)
        elif op in (OP_CALL, OP_CALLSCOPED, OP_TAILCALL, OP_TAILCALLSCOPED):
            i = a - self.nact
            if i < 0 or i >= len(self.st) or (b and b - 1 != len(self.st) - i - 1):
                self.fail(pc, "call argument count")
            func, args = self.st[i], self.st[i + 1 :]
            del self.st[i:]
            # The second slot is filled by SELF, SELFAT and friends and is not written as an
            # argument.
            if args and args[0] == ("selfslot",):
                args = args[1:]
            e = ("call", func, args, c)
            if c == 1:
                if self.st:
                    self.fail(pc, "call statement inside an expression")
                return nxt, ("expr", e)
            self.st.append(e)
            self.st += [("more",)] * (c - 2)
            return nxt, None
        elif op == OP_CLOSURE:
            sub = Function(self.p.p[bx], self)
            own = False
            for q in range(sub.p.nups):
                own |= F[nxt + q][0] == OP_MOVE and F[nxt + q][2] == a
            nxt += sub.p.nups
            e = ("func", sub, own and a >= self.nact)
        elif op in (OP_SETGLOBAL, OP_SETSCOPED, OP_SETUPVAL, OP_SETTABLE):
            if op == OP_SETTABLE:
                i = a - self.nact
                if 0 <= i < len(self.st) and self.st[i][0] == "table":
                    key, val = self.take(pc, b, c)
                    # Positional items stay in registers until SETLIST; remember where this
                    # field came among them.
                    waiting = len(self.st) - i - 1
                    if waiting:
                        self.st[i][3].append((waiting, key, val))
                    else:
                        self.st[i][1].append((key, val))
                    return nxt, None
                extra = self.extra_values(c)
                val = self.take(pc, c)[0] if c != a and c != b else self.peek(c)
                # A direct nil would be a constant operand, so this one was filled in.
                filled = val == ("nil",) and c < MAXSTACK
                return self.store(pc, nxt, ("slot", a, b), val, filled, extra)
            var = (
                ("local", self.p.upvalues[b]) if op == OP_SETUPVAL
                else self.glob(bx) if op == OP_SETGLOBAL
                else ("global", k[bx][1], False)
            )  # fmt: skip
            extra = self.extra_values(a)
            return self.store(pc, nxt, var, self.take(pc, a)[0], False, extra)
        elif op in (OP_DEFGLOBAL, OP_CONSTGLOBAL, OP_DEFTABLE, OP_CONSTTABLE):
            word = "def" if op in (OP_DEFGLOBAL, OP_DEFTABLE) else "const"
            if op in (OP_DEFGLOBAL, OP_CONSTGLOBAL):
                var, val = self.glob(bx), self.take(pc, a)[0]
                if val == ("nil",):
                    val = None
            else:
                tbl, key, val = self.take(pc, a, b, c)
                if val == ("nil",) and c < MAXSTACK and not self.nact <= b < c:
                    val = None  # `def x;`
                var = ("index", tbl, key)
                if a == 0 and self.p.ismethod and key[0] == "k" and key[1] == STR:
                    var = ("global", key[2], False)  # `def x` in a method declares self.x
            if not self.st:
                return nxt, (word, [var], [val] if val else [], self.p.lineinfo[pc])
            targets, vals = [var], [val or ("nil",)]  # def a, b = x, y
            while self.st:
                op2, a, _, _, bx, _ = F[nxt]
                if op2 != op or op not in (OP_DEFGLOBAL, OP_CONSTGLOBAL) or a != self.free - 1:
                    self.fail(nxt, "multiple targets in def")
                targets.append(self.glob(bx))
                vals.append(self.st.pop())
                nxt += 1
            return nxt, (word, targets[::-1], vals[::-1], self.p.lineinfo[pc])
        elif op == OP_RETURN:
            if b == 1:
                vals = []
            elif b == 2:
                vals = self.take(pc, a)
            else:
                vals, self.st = self.st, []
            if self.st:
                self.fail(pc, "values left at return")
            return nxt, ("return", vals)
        elif op == OP_CLOSE:
            return nxt, ("seq", [])
        else:
            self.fail(pc, "unexpected " + NAMES[op])
        return self.write(pc, nxt, a, e)

    def method(self, pc, key):
        """SELF / SELFSCOPED: function in A, self in A+1."""
        op, a, b = self.F[pc][:3]
        if key is None or key[1] != STR:
            self.fail(pc, "method name is not a constant")
        if op == OP_SELF:
            self.push(pc, a, ("self", self.take(pc, b)[0], key[2]))
        else:
            self.push(pc, a, ("global", key[2], False))
        self.st.append(("selfslot",))
        return pc + 1, None

    def extra_values(self, r):
        """Values beyond the last target, as in `x = 1, 2`: evaluated, then dropped."""
        if not self.nact <= r < self.free - 1:
            return []
        i = r + 1 - self.nact
        out = self.st[i:]
        del self.st[i:]
        return out

    def write(self, pc, nxt, reg, e):
        if reg < self.nact:
            return self.store(pc, nxt, ("local", self.act[reg]), e, self.op(pc) == OP_MOVE)
        self.push(pc, reg, e)
        return nxt, None

    def peek(self, r):
        if r >= MAXSTACK:
            return self.const(r - MAXSTACK)
        return ("local", self.act[r]) if r < self.nact else self.st[r - self.nact]

    def flush_items(self, pc, i):
        if not 0 <= i < len(self.st) or self.st[i][0] != "table":
            self.fail(pc, "table store outside a constructor")
        _, items, _, keyed = self.st[i]
        for n, v in enumerate(self.st[i + 1 :], 1):
            items.append((None, v))
            items.extend((k, x) for at, k, x in keyed if at == n)
        keyed.clear()
        del self.st[i + 1 :]

    def source(self):
        f = self
        while f.parent:
            f = f.parent
        return f.p.source

    def classname(self):
        f = self
        while f.parent and f.parent.parent:
            f = f.parent
        return getattr(f, "cls", None)

    def compound(self, pc, sign, left):
        _, a, b, c, _, _ = self.F[pc]
        used = {r for r in (b, c) if self.nact <= r < MAXSTACK}

        def resolve(e):
            if e[0] != "compound":
                return e
            used.update(r for r in e[1:] if self.nact <= r < MAXSTACK)
            return index(self.peek(e[1]), self.peek(e[2]))

        val = resolve(self.peek(c))
        var = resolve(left) if left else ("local", self.act[a])
        op, a2, b2, c2, bx, _ = self.F[pc + 1]
        ok = {
            "global": op in (OP_SETGLOBAL, OP_SETSCOPED) and a2 == a,
            "local": a2 == a and op == (OP_SETUPVAL if left else OP_MOVE),
            "index": op == OP_SETTABLE and c2 == a,
            "superindex": op == OP_SETTABLE and c2 == a,
        }.get(var[0])
        if not ok or used != set(range(self.nact, self.free)):
            self.fail(pc, "malformed compound assignment")
        self.st = []
        return pc + 2, ("compound", sign, var, val)

    def slot_temps(self, var):
        return {r for r in var[1:] if self.nact <= r < MAXSTACK} if var[0] == "slot" else set()

    def store(self, pc, nxt, var, val, moved=False, extra=()):
        """An assignment; keeps going while temporaries remain (a, b = x, y)."""
        targets, vals = [var], [val]
        used = self.slot_temps(var)
        while len(self.st) > len(used):
            op, a, b, c, bx, _ = self.F[nxt]
            if op == OP_SETTABLE:
                var, r = ("slot", a, b), c
                used |= self.slot_temps(var)
            elif op == OP_SETGLOBAL:
                var, r = self.glob(bx), a
            elif op == OP_SETSCOPED:
                var, r = ("global", self.p.k[bx][1], False), a
            elif op == OP_SETUPVAL:
                var, r = ("local", self.p.upvalues[b]), a
            elif op == OP_MOVE and a < self.nact:
                var, r = ("local", self.act[a]), b
            else:
                self.fail(nxt, "temporaries left after an assignment")
            if r != self.free - 1:
                self.fail(nxt, "multiple assignment order")
            targets.append(var)
            vals.append(self.st.pop())
            nxt += 1
        if used != set(range(self.nact, self.free)):
            self.fail(pc, "assignment leaves temporaries")
        targets = [
            index(self.peek(v[1]), self.peek(v[2])) if v[0] == "slot" else v
            for v in targets[::-1]
        ]
        vals = vals[::-1]
        while vals[-1] == ("more",) or (moved and len(vals) > 1 and vals[-1] == ("nil",)):
            vals.pop()
        self.st = []
        vals += extra
        return nxt, ("assign", targets, vals, self.p.lineinfo[pc])

    # -- conditions
    def test(self, pc):
        """Expression that is true when the test at pc jumps."""
        op, a, b, c, _, _ = self.F[pc]
        if op == OP_TEST:
            e = self.take(pc, b)[0]
            return e if c else ("un", "not", e)
        swap = op != OP_EQ and self.swapped(b, c)
        x, y = self.take(pc, b, c)
        if op == OP_EQ:
            return ("bin", "==" if a else "~=", x, y)
        less, more = ("<", ">") if op == OP_LT else ("<=", ">=")
        e = ("bin", more, y, x) if swap else ("bin", less, x, y)
        return e if a else ("un", "not", e)

    def swapped(self, b, c):
        """Was `b < c` written `c > b`? Registers and constant numbering show evaluation order."""
        tb, tc = self.nact <= b < MAXSTACK, self.nact <= c < MAXSTACK
        if tb and tc:
            return b > c
        if b >= MAXSTACK:
            ks = _constants(self.peek(c))
            return not ks or b - MAXSTACK > max(ks) or b - MAXSTACK in ks
        if c >= MAXSTACK:
            ks = _constants(self.peek(b))
            return bool(ks) and c - MAXSTACK < min(ks) and self.first_use(c, ks)
        return False

    def first_use(self, c, ks):
        return False

    def extent(self, pc):
        """End of the smallest region that every jump from the test at pc stays within, and
        the LOADBOOL pair at its end, if any."""
        end, q = self.tgt(pc + 1), pc + 2
        while q <= end and q < len(self.F):
            op, _, b, c, _, off = self.F[q]
            if op == OP_LOADBOOL:
                if c:
                    end = max(end, q + 2)
                elif q == end and self.is_pair(q - 1):
                    end = q + 1
            elif q < end and op == OP_JMP:
                if self.is_pair(q + 1):  # its target may be threaded past the end
                    end = max(end, q + 3)
                    q += 1
                    continue
                if off < 0:
                    return None, None
                end = max(end, self.tgt(q))
            elif q < end and op in (OP_FORLOOP, OP_TFORPREP, OP_RETURN):
                return None, None
            q += 1
        return end, end - 2 if self.is_pair(end - 2) and end - 2 > pc else None

    def is_pair(self, q):
        F = self.F
        return (
            self.op(q) == OP_LOADBOOL == self.op(q + 1)
            and F[q][2:4] == (0, 1) and F[q + 1][2:4] == (1, 0) and F[q][1] == F[q + 1][1]
        )  # fmt: skip

    def value(self, pc, limit):
        """`and`/`or`/comparison producing a value. Returns (expression, register, next pc) or
        None if the test at pc belongs to a condition."""
        end, pf = self.extent(pc)
        if end is None or end > limit:
            return None
        saved = list(self.st)
        try:
            return self.value_region(pc, end, pf)
        except DecompileError:
            self.st = saved
            return None

    def value_region(self, pc, end, pf):
        items, start = [], pc
        height, regs = None, set()
        if pf is not None:
            regs.add(self.F[pf][1])
        final = None
        while True:
            op, a = self.F[pc][:2]
            jumps = self.test(pc)
            if height is None:
                height = len(self.st)
            elif len(self.st) != height:
                self.fail(pc, "unbalanced and/or")
            t = self.tgt(pc + 1)
            if t == end:
                if op != OP_TEST:
                    self.fail(pc, "comparison is not a value")
                regs.add(a)
                t = "T" if self.F[pc][3] else "F"
            elif pf is not None and t in (pf, pf + 1):
                t = "F" if t == pf else "T"
            items.append((start, pc + 2, jumps, t))
            pc = start = pc + 2
            if pc == pf:
                break
            stop = pf - 1 if pf is not None else end
            while pc < stop:
                self.check_pure(pc, start)
                if self.op(pc) in _CONDS:
                    e2, _ = self.extent(pc)
                    r = self.value(pc, end - 1) if e2 is not None and e2 < end else None
                    if r is None:
                        break
                    e, reg, pc = r
                    if reg < self.nact:
                        if pc != stop:
                            self.fail(pc, "assignment inside and/or")
                        final = e
                    else:
                        self.push(pc, reg, e)
                    continue
                nxt, stmt = self.step(pc)
                if stmt:
                    if stmt[0] == "seq" and len(stmt[1]) == 1:
                        stmt = stmt[1][0]
                    if nxt != stop or stmt[0] != "assign" or len(stmt[1]) != 1:
                        self.fail(pc, "statement inside and/or")
                    if len(regs) != 1 or min(regs) >= self.nact or (
                        stmt[1][0] != ("local", self.act[min(regs)])
                    ):
                        self.fail(pc, "statement inside and/or")
                    final = stmt[2][0]
                pc = nxt
            else:
                if pc != stop:
                    self.fail(pc, "and/or overruns")
                if len(regs) != 1:
                    self.fail(pc, "and/or has no single result register")
                reg = min(regs)
                if final is None:
                    if len(self.st) == height + 1:
                        final = self.st.pop()
                    elif reg < self.nact and len(self.st) == height:
                        final = ("local", self.act[reg])
                    else:
                        self.fail(pc, "and/or without a final value")
                break
        reg = min(regs) if len(regs) == 1 else -1
        if len(self.st) != height or (reg >= self.nact and reg != self.free) or reg < 0:
            self.fail(pc, "and/or result register")
        items = self.reduce(items)
        for s, e, j, t in reversed(items):
            if t == "T":
                final = j if final is None else ("or", j, final)
            elif t == "F" and final is not None:
                final = ("and", neg(j), final)
            elif t == e and final is not None:  # `c and false or x`
                final = ("or", ("and", neg(j), ("false",)), final)
            else:
                self.fail(pc, "and/or structure")
        return final, reg, end

    def check_pure(self, pc, start):
        if pc in self.repeats or pc in self.whiles:
            self.fail(pc, "loop inside an expression")
        if self.nextloc < len(self.p.locvars) and self.p.locvars[self.nextloc][1] == pc:
            if pc > start or self.st:
                self.fail(pc, "local declared inside an expression")

    @staticmethod
    def reduce(items):
        """Merge (start, end, true-when-it-jumps, target) items into and/or trees."""
        items = list(items)
        i = 0
        while i + 1 < len(items):
            (s1, _e1, j1, t1), (s2, e2, j2, t2) = items[i], items[i + 1]
            new = None
            if not any(t == s2 for _, _, _, t in items):
                if t1 == t2:
                    new = ("or", j1, j2)
                elif t1 == e2:
                    new = ("and", neg(j1), j2)
            if new:
                items[i : i + 2] = [(s1, e2, new, t2)]
                i = max(i - 1, 0)
            else:
                i += 1
                if i + 1 >= len(items):
                    break
        return items

    def cond_items(self, pc, limit):
        """As many consecutive tests as can be read from pc without meeting a statement."""
        items, start = [], pc
        saved, self.st = self.st, []
        try:
            while pc < limit:
                self.check_pure(pc, start if items else -1)
                if self.op(pc) in _CONDS:
                    r = self.value(pc, limit)
                    if r:
                        if r[1] < self.nact:
                            break
                        self.push(pc, r[1], r[0])
                        pc = r[2]
                        continue
                    j = self.test(pc)
                    if self.st:
                        break
                    items.append((start, pc + 2, j, self.tgt(pc + 1)))
                    pc = start = pc + 2
                    continue
                if self.op(pc) == OP_JMP:
                    break
                pc, stmt = self.step(pc)
                if stmt:
                    break
        except DecompileError:
            pass
        self.st = saved
        return items

    # -- statements
    def disp(self, pc):
        """Where a jump to pc really goes: jumps to a jump are threaded through it."""
        return self.tgt(pc) if self.ujmp(pc) else pc

    def resolve_end(self, t, lo, end):
        """The position in [lo, end] that a jump to t was aimed at, or None."""
        if lo <= t <= end:
            i = self.while_cond.get(t)
            return i if i is not None and lo <= i < t else t
        if self.ujmp(end) and self.tgt(end) == t:
            return end
        if end - 1 >= lo and self.ujmp(end - 1) and self.tgt(end - 1) == t:
            return end - 1
        i = self.while_cond.get(t)
        if i is not None and lo <= i <= end:
            return i
        for j in range(lo + 1, end):
            if self.ujmp(j) and self.tgt(j) == t and self.ujmp(j - 1):
                return j
        return None

    def parse_block(self, pc, end, until=None):
        """Statements in [pc, end). With `until`, stop where the repeat condition starts."""
        level = self.nact
        out = []
        while pc < end or self.local_here(pc):
            if until is not None:
                cond = self.until_cond(pc, *until)
                if cond:
                    self.leave(level)
                    return out, cond
            before = self.nextloc
            pc, stmt = self.statement(pc, end)
            if stmt[0] == "seq":
                out += stmt[1]
                continue
            if stmt[0] == "locals" and until is None:
                stop = self.p.locvars[before][2]
                if stop < end and not (stop == end - 1 and self.op(stop) == OP_CLOSE):
                    rest = self.parse_block(pc, stop)
                    self.leave(level if not out else self.nact - len(stmt[1]))
                    out.append(("do", [stmt] + rest))
                    pc = stop
                    continue
            out.append(stmt)
        if pc != end:
            self.fail(min(pc, len(self.F) - 1), "statement crosses the end of its block")
        self.leave(level)
        if until is not None:
            self.fail(end - 1, "repeat without a condition")
        return out

    def leave(self, level):
        del self.act[level:]

    def local_here(self, pc):
        lv = self.p.locvars
        return bool(self.st) and self.nextloc < len(lv) and lv[self.nextloc][1] == pc

    def activate(self, n):
        for _ in range(n):
            self.act.append(self.p.locvars[self.nextloc][0])
            self.nextloc += 1

    def statement(self, pc, end):
        F, start = self.F, pc
        self.late = None
        op, a = F[pc][:2]
        if pc in self.repeats:
            stop = self.repeats.pop(pc)
            self.loops.append((None, stop))
            body, cond = self.parse_block(pc, stop, (pc, stop))
            self.loops.pop()
            return stop, ("repeat", body, cond)
        if pc in self.whiles:
            return self.while_stat(pc)
        if op == OP_JMP:
            return self.jump_stat(pc, end)
        if op == OP_NEWTABLE and F[pc + 1][:2] == (OP_DEFGLOBAL, a) and (
            F[pc + 2][0] == OP_LOADK and self.p.k[F[pc + 2][4]] == (STR, b"classname")
        ):  # fmt: skip
            return self.class_stat(pc)
        while True:
            lv = self.p.locvars
            if self.local_here(pc):
                n = 0
                while (
                    n < len(self.st) and self.nextloc + n < len(lv)
                    and lv[self.nextloc + n][1] == pc
                    and lv[self.nextloc + n][2] == lv[self.nextloc][2]
                ):  # fmt: skip
                    n += 1
                vals, self.st = self.st, []
                names = [v[0] for v in lv[self.nextloc : self.nextloc + n]]
                self.activate(n)
                while vals and vals[-1] == ("more",):
                    vals.pop()
                if all(v == ("nil",) for v in vals):
                    vals = []
                return pc, ("locals", names, vals)
            if pc >= end:
                self.fail(min(pc, len(F) - 1), "block ends inside an expression")
            op, a, b, c, _, _ = F[pc]
            if op in _CONDS:
                r = self.value(pc, end)
                if r is None:
                    if self.st and len(self.st) > 2:
                        self.fail(pc, "condition inside an expression")
                    self.st = []
                    return self.if_stat(start, end)
                e, reg, nxt = r
                nxt, stmt = self.write(pc, nxt, reg, e)
            elif op == OP_TFORPREP:
                return self.for_in(pc)
            elif op == OP_SUB and a == b == self.nact and c == a + 2 and len(self.st) == 3:
                return self.for_num(pc)
            else:
                nxt, stmt = self.step(pc)
            if stmt:
                return nxt, stmt
            pc = nxt

    def for_num(self, pc):
        lt = self.op(pc + 1) == OP_SUB
        jmp = pc + 1 + lt
        loop = self.tgt(jmp) if self.op(jmp) == OP_JMP else -1
        if self.op(loop) != OP_FORLOOP:
            self.fail(pc, "malformed numeric for")
        head, self.st = self.st, []
        name = self.p.locvars[self.nextloc][0]
        self.activate(3)
        self.loops.append((loop, loop + 1))
        body = self.parse_block(jmp + 1, loop)
        self.loops.pop()
        self.leave(self.nact - 3)
        return loop + 1, ("forlt" if lt else "fornum", name, head, body)

    def for_in(self, pc):
        loop = self.tgt(pc)
        n = self.F[loop][3] + 3 if self.op(loop) == OP_TFORLOOP else -1
        vals, self.st = self.st, []
        if len(vals) < n or n < 0:
            self.fail(pc, "malformed for-in")
        names = [v[0] for v in self.p.locvars[self.nextloc + 2 : self.nextloc + n]]
        while vals[-1] in (("more",), ("nil",)) and len(vals) > 1:
            vals.pop()
        self.activate(n)
        self.loops.append((loop, loop + 2))
        body = self.parse_block(pc + 1, loop)
        self.loops.pop()
        self.leave(self.nact - n)
        return loop + 2, ("forin", names, vals, body)

    def while_stat(self, pc):
        w, stop = self.whiles.pop(pc)
        self.loops.append((w, stop))
        body = self.parse_block(pc + 1, w)
        self.loops.pop()
        if self.op(w) == OP_JMP and stop == w + 1:
            return stop, ("while", ("true",), body)
        items = self.cond_items(w, stop)
        if not items or items[-1][1] != stop:
            self.fail(w, "unreadable while condition")
        items = [
            (s, e, j, t if t == pc + 1 or w <= t < stop else stop) for s, e, j, t in items
        ]
        items = self.reduce(items)
        if len(items) != 1 or items[0][3] != pc + 1:
            self.fail(w, "unstructured while condition")
        return stop, ("while", items[0][2], body)

    def until_cond(self, pc, init, stop):
        if self.st:
            return None
        if pc == stop - 1 and self.op(pc) == OP_JMP and self.tgt(pc) == init:
            return ("false",)
        items = self.cond_items(pc, stop)
        if not items or items[-1][1] != stop:
            return None
        items = self.reduce(items)
        if len(items) != 1 or items[0][3] != init:
            return None
        return neg(items[0][2])

    def jump_stat(self, pc, end):
        t = self.tgt(pc)
        if self.loops:
            cont, stop = self.loops[-1]
            if t == cont:
                return pc + 1, ("continue",)
            if t == stop or t == self.disp(stop):
                return pc + 1, ("break",)
        e = self.resolve_end(t, pc + 1, end)
        if e is None:
            self.fail(pc, "jump to %d fits no statement" % t)
        return self.if_body(pc + 1, t, e, end, ("false",))

    def if_stat(self, pc, end):
        items = self.cond_items(pc, end)
        for n in range(len(items), 0, -1):
            body = items[n - 1][1]
            head = items[:n]
            r = self.reduce(head)
            if len(r) != 1 and self.ujmp(body):
                # The block starts with a jump, so "condition is true" was threaded through it.
                via = self.tgt(body)
                r = self.reduce([(s, e, j, body if t == via else t) for s, e, j, t in head])
            if len(r) != 1 or pc < r[0][3] < body:
                continue
            t = r[0][3]
            e = self.resolve_end(t, body, end)
            if e is not None:
                return self.if_body(body, t, e, end, neg(r[0][2]))
        self.fail(pc, "unstructured condition")

    def if_body(self, body, t, e, end, cond):
        if e - 1 >= body and self.ujmp(e - 1):
            stop = self.resolve_end(self.tgt(e - 1), e, end)
            if stop is not None:
                then = self.parse_block(body, e - 1)
                return stop, ("if", cond, then, self.parse_block(e, stop))
        return e, ("if", cond, self.parse_block(body, e), None)

    def class_stat(self, pc):
        F, k = self.F, self.p.k
        r = F[pc][1]
        name = k[F[pc + 1][4]][1]
        q, parent = pc + 10, None
        if self.op(q) == OP_GETGLOBAL:
            parent = k[F[q + 1][4]][1]
            q += 10
        if self.op(q) != OP_CLOSURE:
            self.fail(pc, "malformed class")
        q += 3
        ctor = None
        if (
            F[q][:2] == (OP_GETGLOBAL, r) and k[F[q][4]] == (STR, name)
            and F[q + 1][:2] == (OP_LOADK, r + 1) and k[F[q + 1][4]] == (STR, b"Init")
            and F[q + 2][0] == OP_CLOSURE
        ):  # fmt: skip
            sub = Function(self.p.p[F[q + 2][4]], self)
            nxt = q + 3 + sub.p.nups
            if F[nxt][:3] == (OP_DEFTABLE, r, r + 1) and sub.p.ismethod:
                sub.cls, ctor, q = name, sub, nxt + 1
        return q, ("class", name, parent, ctor)

    # -- whole function
    def params(self):
        names = [v[0] for v in self.p.locvars[: self.p.numparams]]
        if self.p.ismethod:
            names = names[1:]
        return names + ([b"..."] if self.p.is_vararg else [])

    def decompile(self):
        self.activate(self.p.numparams + bool(self.p.is_vararg))
        return self.parse_block(0, len(self.F) - 1)


def _constants(e):
    """Constant indices an expression mentions."""
    out, todo = set(), [e]
    while todo:
        e = todo.pop()
        if isinstance(e, tuple) and e[:1] == ("k",):
            out.add(e[3])
        elif isinstance(e, (tuple, list)):
            todo.extend(e)
    return out


# ---------------------------------------------------------------- printing

_GLUE_BEFORE = frozenset([",", ";", ")", "]", ".", ":", "@"])
_PREFIX = ("local", "global", "index", "call")
_ESCAPES = {7: "\\a", 8: "\\b", 9: "\\t", 10: "\\n", 11: "\\v", 12: "\\f", 13: "\\r",
            34: '\\"', 92: "\\\\"}  # fmt: skip


def quote(s):
    return '"%s"' % "".join(
        _ESCAPES.get(c) or (chr(c) if 32 <= c < 127 else "\\%03d" % c) for c in s
    )


class Token:
    __slots__ = ("text", "glue", "role", "depth", "line")

    def __init__(self, text, glue, role, depth):
        self.text, self.glue, self.role, self.depth = text, glue, role, depth
        self.line = None


class Printer:
    """Emits tokens. Roles: 's' starts a statement, '}' closes a block, 'i' a table item."""

    def __init__(self):
        self.toks = []
        self.depth = 0
        self.pos = []
        self.glue = False  # suppress the space before the next token

    def t(self, text, role=None, glue=False):
        self.toks.append(Token(text, glue or self.glue or text in _GLUE_BEFORE, role, self.depth))
        self.glue = False

    def tight(self, text):
        """A token with no space on either side."""
        self.t(text, glue=True)
        self.glue = True

    # -- expressions
    def listing(self, items, item):
        for i, x in enumerate(items):
            if i:
                self.t(",")
            item(x)

    def exprs(self, vals, open_end=False):
        for i, v in enumerate(vals):
            if i:
                self.t(",")
            if open_end and i == len(vals) - 1 and v[0] == "call" and v[3]:
                self.paren(v)  # (f()) keeps one value where f() would pass them all
            else:
                self.expr(v)

    def paren(self, e):
        self.t("(")
        self.glue = True
        self.expr(e)
        self.t(")")

    def priority(self, e):
        if e[0] == "bin":
            return BINOPS[e[1]][1:]
        if e[0] in ("and", "or"):
            return BINOPS[e[0]][1:]
        if e[0] == "un" or (e[0] == "k" and e[1] in (INT, NUM) and e[4]):
            return (UNARY_PRIORITY, UNARY_PRIORITY)
        return (99, 99)

    def expr(self, e):
        t = e[0]
        if t == "k":
            self.constant(e)
        elif t in ("nil", "true", "false"):
            self.t(t)
        elif t == "local":
            self.t(e[1].decode())
        elif t == "global":
            if e[2]:
                self.toks.append(Token(":", self.glue, None, self.depth))
                self.glue = True
            self.t(e[1].decode())
        elif t == "index":
            self.prefix(e[1])
            self.key(e[2])
        elif t == "superindex":
            self.t("super")
            self.tight(".")
            self.t(e[1].decode())
        elif t == "call":
            self.call(e)
        elif t in ("bin", "and", "or"):
            op, x, y = e[1:] if t == "bin" else (t, *e[1:])
            left, right = BINOPS[op][1:]
            lo = self.priority(x)[1]
            self.paren(x) if lo < left else self.expr(x)
            self.t(op)
            self.paren(y) if self.priority(y)[0] <= right else self.expr(y)
        elif t == "un":
            if e[1] == "int":
                self.t("int")
                self.glue = True
                self.paren(e[2])
                return
            self.t(e[1])
            self.glue = e[1] != "not"
            x = e[2]
            if self.priority(x)[0] <= UNARY_PRIORITY and x[0] != "un":
                self.paren(x)
            elif e[1] == "-" and x[0] == "k" and x[1] in (INT, NUM):
                self.paren(x)
            else:
                self.expr(x)
        elif t == "func":
            self.t("function")
            self.body(e[1])
        elif t == "table":
            self.table(e)
        elif t == "pos":
            self.t("__POS")
            self.pos.append(e[1])
        else:
            raise DecompileError("cannot print %r" % (t,))

    def constant(self, e):
        _, kind, v, _, minus = e
        if kind == STR:
            self.t(quote(v))
        elif minus:
            self.t("-")
            self.glue = True
            self.t(repr(-v))
        elif kind == INT:
            self.t(str(v) if v >= 0 else "0x%08X" % (v & 0xFFFFFFFF))
        else:
            self.t("1e999" if v == float("inf") else repr(v))

    def prefix(self, e):
        if e[0] in _PREFIX:
            self.expr(e)
        else:
            self.paren(e)

    def key(self, k):
        if k[0] == "k" and k[1] == STR and is_name(k[2]):
            self.tight(".")
            self.t(k[2].decode())
        else:
            self.tight("[")
            self.expr(k)
            self.t("]")

    def call(self, e):
        f, args = e[1], e[2]
        if f[0] == "self":
            self.prefix(f[1])
            self.tight(":")
            self.t(f[2].decode())
        elif f[0] == "selfat":
            self.prefix(f[1])
            self.tight("@")
            if f[2][0] in ("local", "global"):
                self.expr(f[2])
            else:
                self.paren(f[2])
            self.tight(":")
            self.t(f[3].decode())
        elif f[0] == "supercall":
            self.t("super")
            self.tight(":")
            self.t(f[1].decode())
        else:
            self.prefix(f)
        self.t("(", glue=True)
        self.glue = True
        self.exprs(args, open_end=True)
        self.t(")")

    def table(self, e):
        self.t("{")
        self.glue = True
        self.depth += 1
        last = len(e[1]) - 1
        for i, (k, v) in enumerate(e[1]):
            if i:
                self.t(",")
            n = len(self.toks)
            if k is not None:
                if e[2] and k[0] == "k" and k[1] == STR and is_name(k[2]):
                    self.t(k[2].decode())
                else:
                    self.t("[")
                    self.glue = True
                    self.expr(k)
                    self.t("]")
                self.t("=")
                self.expr(v)
            else:
                self.exprs([v], open_end=i == last)
            self.toks[n].role = "i"
        self.depth -= 1
        self.glue = True
        self.t("}", role="t")

    # -- statements
    def body(self, fn, params=True):
        if params:
            self.t("(", glue=True)
            self.glue = True
            self.listing(fn.params(), lambda n: self.t(n.decode()))
            self.t(")")
        self.block(fn.decompile())

    def block(self, stmts):
        self.t("{")
        self.depth += 1
        for s in stmts:
            self.stmt(s)
        self.depth -= 1
        self.t("}", role="}")

    def paren_cond(self, e):
        self.t("(")
        self.glue = True
        self.expr(e)
        self.t(")")

    def stmt(self, s):
        n = len(self.toks)
        getattr(self, "s_" + s[0])(*s[1:])
        if len(self.toks) > n:
            self.toks[n].role = "s"

    def s_seq(self, stmts):
        for s in stmts:
            self.stmt(s)

    def s_expr(self, e):
        self.expr(e)
        self.t(";")

    def s_do(self, stmts):
        self.block(stmts)

    def s_locals(self, names, vals):
        self.t("local")
        if len(vals) == 1 and vals[0][0] == "func" and vals[0][2] and len(names) == 1:
            self.t("function")
            self.t(names[0].decode())
            self.body(vals[0][1])
            return
        self.listing(names, lambda n: self.t(n.decode()))
        if vals:
            self.t("=")
            self.exprs(vals)
        self.t(";")

    def func_stat(self, var, val, line):
        """`function a.b:c() {...}` if that is how var = val was written."""
        if not val or val[0] != "func" or val[1].parent.parent:
            return False
        path, v = [], var
        while v[0] == "index":
            if v[2][0] != "k" or v[2][1] != STR or not is_name(v[2][2]):
                return False
            path.append(v[2][2])
            v = v[1]
        fn = val[1]
        if v[0] not in ("global", "local") or (line != fn.p.linedefined and not fn.p.ismethod):
            return False
        path.append(v[1])
        path.reverse()
        self.t("function")
        for i, name in enumerate(path):
            if i:
                self.tight(":" if fn.p.ismethod and i == len(path) - 1 else ".")
            self.t(name.decode())
        if fn.p.ismethod:
            fn.cls = path[0]
        self.body(fn)
        return True

    def s_assign(self, targets, vals, line=None):
        if len(targets) == 1 and self.func_stat(targets[0], vals[0], line):
            return
        self.exprs(targets)
        self.t("=")
        self.exprs(vals)
        self.t(";")

    def s_compound(self, sign, var, val):
        self.expr(var)
        self.t(sign)
        if sign in "+-" and val[0] == "k" and val[1:3] == (INT, 1):
            self.toks[-1].glue = True
            self.t(sign, glue=True)
        else:
            self.t("=", glue=True)
            self.expr(val)
        self.t(";")

    def define(self, word, targets, vals, line):
        if word == "def" and len(vals) == 1 and targets[0][0] == "global":
            if self.func_stat(targets[0], vals[0], line):
                return
        self.t(word)
        self.exprs(targets)
        if vals:
            self.t("=")
            self.exprs(vals)
        self.t(";")

    def s_def(self, *a):
        self.define("def", *a)

    def s_const(self, *a):
        self.define("const", *a)

    def s_return(self, vals):
        self.t("return")
        self.exprs(vals, open_end=True)
        self.t(";")

    def s_break(self):
        self.t("break")
        self.t(";")

    def s_continue(self):
        self.t("continue")
        self.t(";")

    def s_if(self, cond, then, other):
        self.t("if")
        self.paren_cond(cond)
        self.block(then)
        while other is not None:
            self.t("else", role="e")
            if len(other) == 1 and other[0][0] == "if":
                _, cond, then, other = other[0]
                self.t("if")
                self.paren_cond(cond)
                self.block(then)
            else:
                self.block(other)
                break

    def s_while(self, cond, body):
        self.t("while")
        self.paren_cond(cond)
        self.block(body)

    def s_repeat(self, body, cond):
        self.t("repeat")
        self.block(body)
        self.t("until")
        self.paren_cond(cond)
        self.t(";")

    def s_fornum(self, name, head, body):
        self.t("for")
        self.t("(")
        self.glue = True
        self.t(name.decode())
        self.t("=")
        if head[2][0] == "k" and head[2][1:3] == (INT, 1):
            head = head[:2]
        self.exprs(head)
        self.t(")")
        self.block(body)

    def s_forlt(self, name, head, body):
        self.t("for")
        self.t("(")
        self.glue = True
        self.t(name.decode())
        self.t("<")
        self.expr(head[1])
        self.t(")")
        self.block(body)

    def s_forin(self, names, vals, body):
        self.t("for")
        self.t("(")
        self.glue = True
        self.listing(names, lambda n: self.t(n.decode()))
        self.t("in")
        self.exprs(vals)
        self.t(")")
        self.block(body)

    def s_class(self, name, parent, ctor):
        self.t("class")
        self.t(name.decode())
        if parent:
            self.toks.append(Token(":", False, None, self.depth))
            self.t(parent.decode())
        if ctor:
            self.body(ctor, params=bool(ctor.params()))
        else:
            self.t(";")


# ---------------------------------------------------------------- line layout


def constrain(toks, draft, orig):
    """Copy the original line numbers onto the draft's tokens. Returns the number of tokens
    that would need two different lines."""
    clash = 0
    for (_, d), (_, o) in zip(draft.walk(), orig.walk()):
        pairs = list(zip(d.lineinfo, o.lineinfo))
        if d.linedefined:
            pairs.append((d.linedefined, o.linedefined))
        for unit, line in pairs:
            t = toks[unit - 1]
            if t.line is None:
                t.line = line
            else:
                clash += t.line != line
    return clash


def layout(toks):
    """Give every token a line (keeping the fixed ones) and return the text."""
    n = len(toks)
    for i in range(n - 2, -1, -1):  # keep a.b.c( and `if (not x` with the token that has a line
        a, b = toks[i], toks[i + 1]
        if a.line is None and (
            (b.glue and b.text not in (")", ";", ",", "]", "}")) or a.text in ("if", "not", "while")
        ):  # fmt: skip
            a.line = b.line
    bound, first = [0] * n, [None] * n  # next fixed line; next fixed line in the same statement
    nxt, stmt = None, None
    for i in range(n - 1, -1, -1):
        if toks[i].line is not None:
            nxt = stmt = toks[i].line
        bound[i], first[i] = nxt, stmt
        if toks[i].role in ("s", "}", "e"):
            stmt = None
    cur, out, row = 1, [], []

    def flush(line):
        nonlocal cur, row
        while cur < line:
            out.append("".join(row))
            row = []
            cur += 1

    for i, t in enumerate(toks):
        if t.line is not None:
            want = t.line
        elif not t.role:
            want = cur
        elif t.role == "i":
            want = first[i] or cur
        elif t.role == "t":
            want = cur
        else:
            want = first[i] if t.role == "s" and first[i] else cur + bool(i)
            if bound[i] is not None:
                want = min(want, bound[i])
        flush(max(want, cur))
        if not row:
            row.append("\t" * t.depth)
        elif not t.glue:
            row.append(" ")
        row.append(t.text)
    out.append("".join(row))
    return "\n".join(out) + "\n"


def decompile(data):
    """Decompile .luc bytes (or a Proto) to dialect source text."""
    p = undump(data) if isinstance(data, (bytes, bytearray)) else data
    pr = Printer()
    for s in Function(p).decompile():
        pr.stmt(s)
    tail = "// chunkname: %s\n" % p.source.decode("latin-1") if p.source else ""
    if not pr.toks:
        return tail
    draft = "\n".join(t.text for t in pr.toks).encode("latin-1")
    constrain(pr.toks, compile_proto(draft, p.source, list(pr.pos)), p)
    return layout(pr.toks) + tail
