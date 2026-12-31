"""Late-game enemy-HP scaling (the shipped v3 mod), as composable scale_health ops.

Scales only the EXCESS attack-power above the end of Book 1, so Book 1 stays fully
vanilla and Books 2-3 ramp up:

    HP_new = round(HP_base * (1 + max(0, power - P0) / 100) ** d)

with P0 = 118.6 (Lex's attack-power % at the end of Book 1) and d = 0.6. scale_health finds
every health site by content (the Init's base-class Init(hp) argument; the multi-phase Sphinx
(2.4) and Codex (3.10) also re-arm each head with SetHealth(n, n) and report BestiaryGetHealth),
so every phase scales, not just the first. P0 and d are the tuning dials.
"""

import os
import re
import argparse
import pathlib

from bwakit.bytecode import luc_file as T
from bwakit.game.power_table import POWER_TABLE

NAME_FIX = {"PharoahofOld": "PharoahOfOld"}  # roster spelling -> actual filename
SKIP_CH = {(1, 3), (2, 9)}  # Sphinx 2.4, Codex 3.10 -> handled as multi-phase
SPECIAL = {(0, 6), (2, 9)}  # chapters whose POWER row is one logical slot
ROSTERS = (
    pathlib.Path(__file__).resolve().parent.parent
    / "game"
    / "data"
    / "enemy_rosters.txt"
)

SPHINX_POWER, CODEX_POWER = 159.3, 381.7


def _rosters():
    """Parse enemy_rosters.txt into names[book][chapter] = [creature, ...]."""
    names = [[], [], []]
    cb = -1
    for line in open(ROSTERS):
        mb = re.match(r"## Book (\d)", line)
        if mb:
            cb = int(mb.group(1)) - 1
            continue
        if re.match(r"\s*Chapter ", line):
            if cb >= 0:
                names[cb].append([])
            continue
        me = re.match(r"\s*-\s*(\S+)", line)
        if me and cb >= 0 and names[cb]:
            names[cb][-1].append(me.group(1))
    return names


# ---- BA2 (Volume 2) support -------------------------------------------------
# BA2 reuses BA1's exact leveling curve, so Lex's attack-power growth is computed
# from cumulative enemy XP per chapter -> level -> +12.5% per offense level
# (levels 2,5,8,...). Books are 0 (tutorial)/4/5/6, each with 10 chapters. P0
# defaults to Lex's power at the end of Book 4 (the first full book), so Book 0/4
# stay vanilla and Books 5-6 ramp -- mirroring BA1's "scale only the excess above
# the first book" design. Treasure attack bonuses are NOT modeled (BA1's table was
# TAS-observed and treasure-inclusive), so this curve is gentler than BA1's; raise
# `d` to increase late-game intensity.
_GXP = [
    2,
    25,
    60,
    100,
    175,
    275,
    400,
    600,
    850,
    1175,
    1625,
    2225,
    3025,
    4075,
    5475,
    7325,
    9825,
    13150,
    17575,
    23475,
    31325,
    41725,
    55525,
    73875,
    98275,
    130725,
    173875,
    231275,
    307575,
    409075,
    544075,
    723575,
    963575,
    1288575,
    1700000,
    2250000,
    3000000,
    4000000,
    5250000,
    7000000,
    9250000,
    14376230,
]
_BA2_BOOKS = [0, 4, 5, 6]


def _level_for(xp):
    L = 0
    for thr in _GXP:
        if xp >= thr:
            L += 1
        else:
            break
    return L


def _offense_levels(L):
    return sum(1 for k in range(1, L + 1) if k % 3 == 2)


def _ba2_roster(src, bnum):
    """[(chapter, name), ...] in AddEnemy order for books/Book{bnum}.luc."""
    from bwakit.game import encounters as _E

    chunk = T.parse_full(os.path.join(src, "scripts", "books", f"Book{bnum}.luc"))

    def _walk(p):
        yield p
        for s in p.protos:
            yield from _walk(s)

    rp = next(p for p in _walk(chunk) if "AddEnemy" in [_E._s(v) for _, v in p.consts])
    s = lambda i: _E._s(rp.consts[i][1])
    out, code, pc = [], rp.code, 0
    while pc < len(code):
        w = code[pc]
        if (w & 0x3F) == 11:  # SELF
            a = (w >> 24) & 0xFF
            C = (w >> 6) & 0x1FF
            if C >= 250 and s(C - 250) == "AddEnemy":
                chap = name = None
                j = pc + 1
                while j < len(code):
                    wj = code[j]
                    oj = wj & 0x3F
                    if oj == 1:  # LOADK
                        aj = (wj >> 24) & 0xFF
                        val = rp.consts[(wj >> 6) & 0x3FFFF][1]
                        if aj >= a + 2:
                            if (
                                isinstance(val, (int, float))
                                and not isinstance(val, bool)
                                and chap is None
                            ):
                                chap = int(val)
                            elif isinstance(val, (bytes, str)) and name is None:
                                vv = _E._s(val)
                                if vv and vv[0].isupper() and " " not in vv:
                                    name = vv
                    if oj == 27 and ((wj >> 24) & 0xFF) == a:
                        break  # CALL a
                    j += 1
                if name:
                    out.append((chap, name))
        pc += 1
    return out


def _ba2_creature_hp_xp(src, bnum, name):
    """(hp, mXP) for a creature, or (None, None) if not found."""
    from bwakit.game import encounters as _E

    f = _creature(src, bnum, name)
    if f is None:
        return None, None
    chunk = T.parse_full(f)
    p = chunk.protos[1] if len(chunk.protos) > 1 else chunk
    hp = _base_hp(chunk)
    mxp = None
    ki = [i for i, (t, v) in enumerate(p.consts) if _E._s(v) == "mXP"]
    for w in p.code:
        if (w & 0x3F) == 9:  # SETTABLE A B C
            B = (w >> 15) & 0x1FF
            Cc = (w >> 6) & 0x1FF
            if B >= 250 and (B - 250) in ki and Cc >= 250:
                v = p.consts[Cc - 250][1]
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    mxp = int(v)
    return hp, mxp


def _ba2_power_by_chapter(src):
    """({(book,chap): power%}, {(book,chap): [names]}) from the leveling curve."""
    from collections import OrderedDict

    power, rosters = {}, OrderedDict()
    cum = 0
    for b in _BA2_BOOKS:
        chs = OrderedDict()
        for chap, nm in _ba2_roster(src, b):
            chs.setdefault(chap, []).append(nm)
        for chap, nms in chs.items():
            rosters[(b, chap)] = nms
            power[(b, chap)] = 12.5 * _offense_levels(_level_for(cum))
            for nm in nms:
                _, mxp = _ba2_creature_hp_xp(src, b, nm)
                cum += mxp or 0
    return power, rosters


def _creature(src, bnum, name):
    """Path of creatures/Book{bnum}/{name}.luc, matched case-insensitively, or None."""
    d = os.path.join(src, "scripts", "creatures", f"Book{bnum}")
    want = f"{NAME_FIX.get(name, name)}.luc".lower()
    hits = [f for f in os.listdir(d) if f.lower() == want] if os.path.isdir(d) else []
    return os.path.join(d, hits[0]) if hits else None


def _base_hp(chunk):
    from modkit.transform import hp_sites

    p, pcs = hp_sites(chunk)[0]
    v = p.consts[(p.code[pcs[0]] >> 6) & 0x3FFFF][1]
    return int(v) if isinstance(v, (int, float)) else None


def _op(src, path, factor):
    """A scale_health op, or None when no site's HP would change."""
    base = _base_hp(T.parse_full(path))
    if base is None or max(1, round(base * factor)) == base:
        return None
    rel = os.path.relpath(path, src).replace(os.sep, "/")
    return {"file": rel, "op": "scale_health", "factor": factor}


def _ba2_ops(src, p0, d):
    power, rosters = _ba2_power_by_chapter(src)
    if p0 is None:
        p0 = max((pw for (b, c), pw in power.items() if b == 4), default=0.0)
    ops = []
    for (b, c), nms in rosters.items():
        f = (1 + max(0.0, power[(b, c)] - p0) / 100.0) ** d
        for nm in nms:
            path = _creature(src, b, nm)
            if path is None:
                raise FileNotFoundError(f"Book {b} chapter {c} fights {nm}, but there is no creature script for it")
            op = _op(src, path, f)
            if op:
                ops.append(op)
    return ops


def gen_transforms(src, *, p0=None, d=0.6, game="ba1", **_):
    """scale_health ops for every creature whose HP changes. p0, d: the scaling dials
    (defaults reproduce the shipped v3)."""
    if game == "ba2":
        return _ba2_ops(src, p0, float(d))
    p0 = 118.6 if p0 is None else float(p0)
    fac = lambda power: (1 + max(0.0, power - p0) / 100.0) ** float(d)
    names = _rosters()
    ops = []
    for b in range(3):
        for c in range(len(POWER_TABLE[b])):
            if (b, c) in SKIP_CH:
                continue
            slots = [0] if (b, c) in SPECIAL else range(len(POWER_TABLE[b][c]))
            row = names[b][c] if c < len(names[b]) else []
            for e in slots:
                nm = row[e] if e < len(row) else None
                if not nm:
                    continue
                path = _creature(src, b + 1, nm)
                if path is None:
                    raise FileNotFoundError(f"no creature script for {nm} (Book {b + 1})")
                op = _op(src, path, fac(POWER_TABLE[b][c][e]))
                if op:
                    ops.append(op)
    for b, nm, power in ((2, "SphinxPuzzle", SPHINX_POWER), (3, "Codex", CODEX_POWER)):
        rel = os.path.relpath(_creature(src, b, nm), src).replace(os.sep, "/")
        ops.append({"file": rel, "op": "scale_health", "factor": fac(power)})
    return ops


def cli(args):
    ap = argparse.ArgumentParser(prog="bwa mod hp-scaling")
    ap.add_argument(
        "--src", required=True, help="extracted pak root (contains scripts/creatures/)"
    )
    ap.add_argument("--base", required=True, help="clean main.pak to repack onto")
    ap.add_argument("-o", "--out", required=True)
    ap.add_argument(
        "--p0",
        type=float,
        default=None,
        help="power threshold below which HP is untouched (BA1 118.6; BA2 end of Book 4)",
    )
    ap.add_argument("--d", type=float, default=0.6, help="scaling exponent (steepness)")
    ap.add_argument("--game", choices=("ba1", "ba2"), default="ba1")
    a = ap.parse_args(args)
    from modkit.build import build_ops

    ops = gen_transforms(a.src, p0=a.p0, d=a.d, game=a.game)
    build_ops(a.base, a.src, ops, a.out, game=a.game, owner="hp-scaling")
    print({"scaled": len(ops), "out": a.out})
