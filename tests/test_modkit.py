"""Logic checks that need no game files (run: python -m pytest tests)."""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bwakit.game import creatures as C  # noqa: E402
from bwakit.poplua import compile_source  # noqa: E402
from modkit import build as MB  # noqa: E402
from modkit import core  # noqa: E402
from modkit import transform as X  # noqa: E402


def test_clone_renames_code_not_strings():
    src = (
        "def Hydra = {};\ndef Hydra_mt = {__index = Hydra};\nfunction Hydra:Init() {\n"
        "\tlocal t = PAMBasedEnemy:Init(5);\n\tt.mName = \"Hydra\"; // Hydra boss\n"
        "\tdofile(\"scripts/creatures/Book1/dialog/Hydra.lua\");\n\tInitHydraDialog(t);\n"
        "\tt.x = 'it\\'s Hydra';\n\treturn t;\n}\n// chunkname: @scripts\\creatures\\Book1\\Hydra.lua\n"
    )
    out = C.clone_source(src, "HydraElite", hp=9)
    assert "def HydraElite = {}" in out and "HydraElite_mt = {__index = HydraElite}" in out
    assert "function HydraElite:Init" in out and "Init(9)" in out
    assert '"Hydra"' in out and "// Hydra boss" in out and "'it\\'s Hydra'" in out
    assert "ialog" not in out and "chunkname" not in out
    compile_source(out, "@x.lua")


def test_params_come_from_param_spec_and_bad_values_fail():
    mod = {
        "id": "m",
        "params": {"keep": False, "extra": 7},
        "param_spec": [
            {"key": "keep", "type": "bool", "default": True},
            {"key": "level", "type": "int", "default": 3, "min": 0, "max": 10},
            {"key": "d", "type": "float", "default": "0.6"},
        ],
    }
    assert MB.mod_params(mod) == {"keep": True, "level": 3, "d": 0.6, "extra": 7}
    assert MB.mod_params(mod, {"keep": "off", "level": "7"})["level"] == 7
    for bad in ({"level": "3.5"}, {"level": "11"}, {"keep": "maybe"}, {"nope": 1}):
        with pytest.raises(ValueError):
            MB.mod_params(mod, bad)


def test_splice_fixes_all_jumps_and_refuses_split_tests():
    jmp = lambda off: X._iABx(X.OP_JMP, 0, off + X._BIAS)  # noqa: E731
    tforprep = lambda off: X._iABx(X.OP_TFORPREP, 0, off + X._BIAS)  # noqa: E731
    nop = X._iABC(X.OP_MOVE, 1, 1, 0)
    code = [jmp(2), tforprep(1), nop, nop, X._iABC(X.OP_RETURN, 0, 1, 0)]
    new, _ = X._splice(code, [0] * 5, 3, [nop, nop])
    assert ((new[0] >> 6) & 0x3FFFF) - X._BIAS == 2 + 2  # 0 -> 3 straddles: moved past
    assert ((new[1] >> 6) & 0x3FFFF) - X._BIAS == 1 + 2  # TFORPREP fixed up too
    eq = X._iABC(23, 0, 1, 2)
    with pytest.raises(ValueError):
        X._splice([eq, jmp(0), nop], [0] * 3, 1, [nop])


def test_rk_limit():
    from bwakit.bytecode.edit import rk

    assert rk(261) == 511
    with pytest.raises(ValueError):
        rk(262)


def test_the_catalog_lists_every_mod():
    """What the web page and `client mods` show; some mods have separate transforms per game."""
    n = len([d for d in os.listdir(core.catalog_dir()) if os.path.isdir(os.path.join(core.catalog_dir(), d))])
    kinds = {m["id"]: m["_kind"] for m in core.catalog()}
    assert len(kinds) == n and kinds["randomizer"] == "builder"
    assert {m["id"] for m in core.catalog("ba2")} < set(kinds)
