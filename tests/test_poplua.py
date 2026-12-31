"""PopCap-dialect compiler and decompiler.

The snippets are ours. To check the real scripts too, point BWA_LUC_DIR at a folder of
extracted .luc files; for source/bytecode pairs, BWA_PAIR_DIR at Volume 2's scripts/common.
"""

import os
import pathlib
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bwakit.poplua import PopLuaError, compile_source, decompile, undump  # noqa: E402
from bwakit.poplua.opcodes import NAMES  # noqa: E402
from bwakit.poplua.verify import check, verify_tree  # noqa: E402


def ops(src, path="main"):
    p = dict(undump(compile_source(src)).walk())[path]
    return [NAMES[w & 63] for w in p.code]


SNIPPETS = """
def x = 1; const y = 2.5; def z; def p, q = 1, 2;
local a, b = f(), 2; a, b = b, a; a.x, a.y = 1;
local t = {1, 2, k = 3, ["odd key"] = 4, [5] = 6, f(), z = {7}}; t[0] = {(f())};
local big = {%s};
i++; t.n--; t[g()] += h() * 2; a -= b; a *= 3; t.x /= 2;
if (a) { f(); } else if (b or not c and d ~= 1) { g(); } else { h(); }
if (a == 1 and (b or c)) {} else { f(); }
local v = a and b or c; v = not (a == b); v = a > 1 or g(b and c);
for (i < *t) { if (t[i]) { continue; } if (x) { break; } f(i); }
for (i = 10, 1, -1) f(i);
for (k, v in pairs(t)) { local w = k; { local u = w; f(u); } g(w); }
while (a and f(b)) { a = nil; if (c) break; }
while (true) { if (f()) { break; } }
repeat { a++; } until (a > 5);
if a then f() elseif b then g() else h() end
local function rec(n) { return n and rec(n - 1); }
local up = 0; local fn = function(...) { up = up + *arg; return up, f(); };
class Foo { mX = 1; def mY = 2; Bar(mX); :gGlobal = mX; self.mY = int(mX / 2); }
class Baz : Foo (n) { super:Init(n); super.mZ = n; super.mZ += super.mZ; f(super.mZ); Foo@self:Go(n); return Go(n); }
function Foo:Go(n) { return function() { return n; }; }
function Foo.Static(a, b) { return a % b, -a, a ^ 2, a .. b .. "\\n\\"q\\"", 0xFF00FF00, -3; }
""".replace("%s", ", ".join("%d, k%d = %d" % (i, i, i) for i in range(70)))
SNIPPETS = SNIPPETS.strip().split("\n")


@pytest.mark.parametrize("src", SNIPPETS + ["\n".join(SNIPPETS)])
def test_round_trip(src):
    assert check(compile_source(src, "@scripts\\t.lua")) is None


def test_name_lookup_opcodes():
    src = "class A { m = n; f(1); :g(2); T@self:h(3); self:i(4); }"
    assert ops(src, "main/1") == (
        "GETSCOPED SETSCOPED SELFSCOPED LOADK CALLSCOPED GETGLOBAL LOADK CALL "
        "GETSCOPED MOVE SELFAT LOADK CALL SELF LOADK CALL RETURN"
    ).split()
    assert undump(compile_source(src)).p[1].ismethod == 1
    assert "GETGLOBAL" in ops("m = n;") and "GETSCOPED" not in ops("m = n;")


def test_ints_and_doubles_stay_apart():
    k = undump(compile_source("f(1, 1.0, 0xFFFFFFFF);")).k
    assert [v for v in k if v[0] != "str"] == [("int", 1), ("num", 1.0), ("int", -1)]


def test_lines_and_chunkname_survive():
    data = compile_source("\n\nf(\n1);\n\n\ng();\n", "@scripts\\a.lua")
    text = decompile(data)
    assert "// chunkname: @scripts\\a.lua" in text
    assert undump(compile_source(text)).lineinfo == undump(data).lineinfo


@pytest.mark.parametrize("src", ["x = ;", "f(", "break;", "local t = 1; t@x:m();", '"', "f\n(1);"])
def test_errors_have_a_line(src):
    with pytest.raises(PopLuaError) as e:
        compile_source(src)
    assert e.value.line >= 1


@pytest.mark.skipif("BWA_LUC_DIR" not in os.environ, reason="needs extracted game scripts")
def test_game_scripts_round_trip():
    result = verify_tree(os.environ["BWA_LUC_DIR"])
    assert result and not {f: why for f, why in result.items() if why}


@pytest.mark.skipif("BWA_PAIR_DIR" not in os.environ, reason="needs Volume 2's scripts/common")
def test_popcap_sources_compile_to_shipped_bytes():
    d = pathlib.Path(os.environ["BWA_PAIR_DIR"])
    sources = {f.stem.lower(): f for f in d.glob("*.lua")}
    pairs = [(f, sources[f.stem.lower()]) for f in d.glob("*.luc") if f.stem.lower() in sources]
    assert pairs
    for luc, lua in pairs:
        raw = luc.read_bytes()
        assert compile_source(lua.read_bytes(), undump(raw).source) == raw, luc.name
