"""A tiny interpreter for PopCap Lua chunks, enough to run one function in a test.

It models what the mods depend on: 0-based tables, case-insensitive names, parent classes,
and self-first (scoped) lookups. A bad lookup raises LuaError, as the game does."""

from bwakit.poplua import undump


class LuaError(Exception):
    pass


def _key(k):
    return k.lower() if isinstance(k, str) else k


class Table:
    def __init__(self, parent=None, **fields):
        self.d, self.parent = {}, parent
        for k, v in fields.items():
            self.set(k, v)

    def raw(self, k):
        return self.d.get(_key(k))

    def get(self, k):
        t = self
        while t is not None:
            if _key(k) in t.d:
                return t.d[_key(k)]
            t = t.parent
        return None

    def set(self, k, v):
        self.d[_key(k)] = v

    def __len__(self):
        n = 0
        while self.d.get(n) is not None:
            n += 1
        return n


class Recorder(Table):
    """A native object: every method exists and records (name, method, args)."""

    def __init__(self, name, log, returns=None):
        super().__init__()
        self.name, self.log, self.returns = name, log, returns or {}

    def get(self, k):
        def call(this, *args):
            self.log.append((self.name, k) + args)
            return self.returns.get(k)

        return self.d.get(_key(k), call)


class Closure:
    def __init__(self, vm, proto):
        self.vm, self.proto = vm, proto

    def __call__(self, *args):
        out = self.vm.run(self.proto, list(args))
        return out[0] if len(out) == 1 else (tuple(out) if out else None)


def _index(t, k):
    if not isinstance(t, Table):
        raise LuaError("attempt to index a %s value (%r)" % (type(t).__name__, k))
    return t.get(k)


class VM:
    def __init__(self, **globals_):
        self.G = Table(**globals_)
        self.G.set("pairs", lambda t: (None, t, None))

    def load(self, data):
        """Run a chunk's main body, defining its functions."""
        main = undump(data)
        self.run(main, [])
        return main

    def run(self, p, args, limit=200000):
        str_ = lambda v: v.rstrip(b"\0").decode("latin-1") if isinstance(v, bytes) else v
        K = [str_(k[1]) for k in p.k]
        R = {i: (args[i] if i < p.numparams and i < len(args) else None) for i in range(p.maxstack + 3)}
        rk = lambda x: K[x - 250] if x >= 250 else R[x]
        truth = lambda v: v is not None and v is not False
        G, code, pc, top = self.G, p.code, 0, 0

        def scoped(name):
            if not isinstance(R[0], Table):
                raise LuaError("attempt to index a nil value (scoped %r with no self)" % name)
            t = R[0]
            while t is not None:
                if _key(name) in t.d or isinstance(t, Recorder):
                    return t.get(name), True
                t = t.parent
            return G.get(name), False

        def call(a, b, c, drop_self=False):
            nonlocal top
            args = [R[i] for i in range(a + 1, a + b if b else top)]
            f = R[a]
            if drop_self:
                args = args[1:]
            if not callable(f):
                raise LuaError("attempt to call a %s value" % type(f).__name__)
            out = f(*args)
            out = list(out) if isinstance(out, tuple) else [out]
            n = c - 1 if c else len(out)
            for i in range(n):
                R[a + i] = out[i] if i < len(out) else None
            top = a + n

        for _ in range(limit):
            w = code[pc]
            pc += 1
            op, A, B, C, Bx = w & 63, w >> 24, (w >> 15) & 511, (w >> 6) & 511, (w >> 6) & 0x3FFFF
            jump = Bx - 131071
            if op == 0:
                R[A] = R[B]
            elif op == 1:
                R[A] = K[Bx]
            elif op == 2:
                R[A] = bool(B)
                pc += bool(C)
            elif op == 3:
                for i in range(A, B + 1):
                    R[i] = None
            elif op == 5:
                R[A] = G.get(K[Bx])
            elif op in (7, 37, 39):
                G.set(K[Bx], R[A])
            elif op == 36:  # Class@obj:method - the object waits two registers up
                R[A], R[A + 1] = _index(R[B], rk(C)), R[A + 2]
            elif op == 6:
                R[A] = _index(R[B], rk(C))
            elif op in (9, 38, 40):
                if not isinstance(R[A], Table):
                    raise LuaError("attempt to index a nil value")
                R[A].set(rk(B), rk(C))
            elif op == 10:
                R[A] = Table()
            elif op == 11:
                obj = R[B]
                R[A + 1], R[A] = obj, _index(obj, rk(C))
            elif op in (12, 13, 14):
                x, y = rk(B), rk(C)
                R[A] = x + y if op == 12 else x - y if op == 13 else x * y
            elif op == 15:
                x, y = rk(B), rk(C)
                R[A] = int(x / y) if isinstance(x, int) and isinstance(y, int) else x / y
            elif op == 17:
                R[A] = rk(B) % rk(C)
            elif op == 18:
                R[A] = -R[B]
            elif op == 19:
                R[A] = not truth(R[B])
            elif op == 20:
                R[A] = len(R[B])
            elif op == 21:
                R[A] = "".join(str(R[i]) for i in range(B, C + 1))
            elif op == 22:
                pc += jump
            elif op in (23, 24, 25):
                x, y = rk(B), rk(C)
                r = (x == y if not isinstance(x, Table) else x is y) if op == 23 else x < y if op == 24 else x <= y
                pc += r != bool(A)
            elif op == 26:
                if truth(R[B]) == bool(C):
                    R[A] = R[B]
                else:
                    pc += 1
            elif op == 27:
                call(A, B, C)
            elif op == 28:  # tail call
                call(A, B, 0)
                return [R[i] for i in range(A, top)]
            elif op == 29:
                return [R[i] for i in range(A, A + B - 1 if B else top)]
            elif op == 30:  # counted for: index, limit, step
                R[A] += R[A + 2]
                if R[A] <= R[A + 1] if R[A + 2] > 0 else R[A] >= R[A + 1]:
                    pc += jump
            elif op == 31:  # generic for: the state register holds a Python iterator
                entry = next(R[A + 1], None)
                if entry is None:
                    R[A + 2] = None
                    pc += 1
                else:
                    R[A + 2], R[A + 3] = entry
            elif op == 32:
                R[A + 1] = iter(list((R[A] if R[A] is not None else R[A + 1]).d.items()))
                pc += jump
            elif op == 33:
                for i in range((Bx & 31) + 1):
                    R[A].set(Bx - (Bx & 31) + i, R[A + 1 + i])
            elif op == 34:  # a list ending in a call: everything it returned
                for i in range(top - A - 1):
                    R[A].set(Bx - (Bx & 31) + i, R[A + 1 + i])
            elif op == 41:
                (R[0] if _key(K[Bx]) in R[0].d else G).set(K[Bx], R[A])
            elif op == 42:
                R[A] = scoped(K[Bx])[0]
            elif op == 43:
                R[A], R[A + 1] = scoped(rk(C))[0], R[0]
            elif op == 44:
                f = R[A]
                call(A, B, C, not (isinstance(f, Closure) and f.proto.ismethod))
            elif op == 46:
                R[A] = int(R[B])
            elif op == 48:
                R[A] = Closure(self, p.p[Bx])
                assert not p.p[Bx].nups, "upvalues are not modelled"
            else:
                raise NotImplementedError("opcode %d" % op)
        raise LuaError("ran too long")
