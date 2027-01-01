"""mods/bug_fixes: its scripts run on small stand-ins for the game's classes, so most of this
needs no game files. The last tests put the whole mod on the real scripts (BWA_LUC_DIR and
BWA_LUC_DIR_BA2, as in test_mods_run.py)."""

import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from bwakit.bytecode import luc_file as F  # noqa: E402
from bwakit.poplua import compile_source, undump  # noqa: E402
from minivm import VM, Table  # noqa: E402
from modkit import build as MB  # noqa: E402
from modkit import transform as X  # noqa: E402

MOD = os.path.join(ROOT, "mods", "bug_fixes")


class Profile(Table):
    """The save: Get/Set/Delete/KeyExists on a plain dict."""

    def __init__(self, **saved):
        self.s = s = dict(saved)
        super().__init__(Get=lambda k, default=None: s.get(k, default), KeyExists=lambda k: k in s,
                         Set=s.__setitem__, Delete=lambda k: s.pop(k, None) and None)


def patched(tmp_path, src, script, names=None, **g):
    """A VM that ran `src` with a script of the mod appended to it."""
    f = tmp_path / "t.luc"
    f.write_bytes(compile_source(src))
    c = X.load_chunk(str(f))
    X.apply_op(c, {"op": "append_script", "source": script, "names": names or {}}, MOD)
    vm = VM(table=Table(contains=lambda t, k: t.get(k) is not None), **g)
    vm.load(F.emit_popcap(c))
    return vm


# ---- the op ------------------------------------------------------------------------------


def test_append_script_runs_after_the_file_and_fills_in_names(tmp_path):
    (tmp_path / "s.lua").write_text("$WHO.Old = $WHO.M;\nfunction $WHO:M(a) {\n\treturn self:Old(a) + $N;\n}\n")
    f = tmp_path / "t.luc"
    f.write_bytes(compile_source("def C = {};\nfunction C:M(a) {\n\treturn a * 2;\n}\n"))
    c = X.load_chunk(str(f))
    X.apply_op(c, {"op": "append_script", "source": "s.lua", "names": {"WHO": "C", "N": "1"}}, str(tmp_path))
    vm = VM()
    vm.load(F.emit_popcap(c))
    C = vm.G.get("C")
    assert C.get("M")(C, 4) == 9


# ---- boss heads --------------------------------------------------------------------------

# What the game's bosses do about the save, and nothing else
BOSS = """def Boss = {};
function Boss:Die() {
	profile.Set("HeadNum", mHead + 1);
	mHead++;
	if (mHead > mNumHeads) {
		profile.Delete("HeadNum");
		profile.Set("BossFlag", true);
	}
}
function Boss:HasBeenCreated() {
	if (profile.KeyExists("HeadNum")) {
		mHead = profile.Get("HeadNum");
	}
	else if (profile.KeyExists("BossFlag")) {
		mHead = mNumHeads;
	}
}
"""
MAIN = """def main = {};
function main.SaveUserData(end_battle, write_to_disk) {
	def gSaves = gSaves + 1;
}
"""


def boss(tmp_path, profile, replay=False, head=1, timed=False):
    vm = patched(tmp_path, BOSS, "BossHeads.lua", {"CLASS": "Boss", "REPLAY": ":gReplayMode", "FLAG": "BossFlag"},
                 profile=profile, gReplayMode=replay, gTimedMode=timed)
    b = Table(vm.G.get("Boss"), mHead=head, mNumHeads=5)
    return b, lambda name: b.get(name)(b)


def save(tmp_path, profile, b, end_battle=False, **g):
    vm = patched(tmp_path, MAIN, "SaveHead.lua", {"REPLAY": "gReplayMode"}, profile=profile, gSaves=0,
                 gBattleEngine=Table(mEnemyPtr=b), **dict(dict(gReplayMode=False, gTimedMode=False), **g))
    vm.G.get("main").get("SaveUserData")(end_battle, False)
    return vm.G.get("gSaves")


def test_quitting_after_a_kill_goes_back_to_the_same_head(tmp_path):
    p = Profile(CurrentBook=1, InGame=True, EnemyHealth=3.25)
    b, do = boss(tmp_path, p, head=2)
    b.set("mHealth", 3.25)
    b.set("mHeadDying", False)
    assert save(tmp_path, p, b) == 1 and p.s["HeadNum"] == 2
    do("Die")
    assert b.get("mHead") == 3 and p.s["HeadNum"] == 2  # the game alone would say 3 here
    b2, do = boss(tmp_path, p)
    do("HasBeenCreated")
    assert b2.get("mHead") == 2


@pytest.mark.parametrize("health,dying", [(0.0, False), (4.0, True)])
def test_no_save_between_a_head_dying_and_the_next_turn(tmp_path, health, dying):
    p = Profile(CurrentBook=1, HeadNum=2)
    b = Table(mHead=3, mNumHeads=5, mHealth=health, mHeadDying=dying)
    assert save(tmp_path, p, b) == 0 and p.s["HeadNum"] == 2
    assert save(tmp_path, p, b, end_battle=True) == 1


def test_ordinary_enemies_and_the_arena_save_as_before(tmp_path):
    p = Profile(CurrentBook=1)
    assert save(tmp_path, p, Table(mHealth=0.0)) == 1
    assert save(tmp_path, p, Table(mHead=2, mNumHeads=5, mHealth=0.0), gTimedMode=True) == 1
    assert "HeadNum" not in p.s


def test_the_last_head_ends_the_fight_as_before(tmp_path):
    p = Profile(HeadNum=5)
    _, do = boss(tmp_path, p, head=5)
    do("Die")
    assert "HeadNum" not in p.s and p.s["BossFlag"] is True


@pytest.mark.parametrize("replay", [False, True])
def test_a_beaten_boss_starts_again_from_its_first_head(tmp_path, replay):
    p = Profile(BossFlag=True)
    b, do = boss(tmp_path, p, replay=replay)
    do("HasBeenCreated")
    assert b.get("mHead") == 1


def test_replay_and_adventure_heads_are_kept_apart(tmp_path):
    p = Profile(CurrentBook=4, HeadNum=4, ReplayInGame=True, ReplayEnemyHealth=2.0)
    b, do = boss(tmp_path, p, replay=True, head=2)
    b.set("mHealth", 2.0)
    save(tmp_path, p, b, gReplayMode=True)
    do("Die")
    assert (p.s["HeadNum"], p.s["ReplayHeadNum"]) == (4, 2)
    b2, do = boss(tmp_path, p, replay=True)
    do("HasBeenCreated")
    assert b2.get("mHead") == 2 and p.s["HeadNum"] == 4


# ---- treasures ---------------------------------------------------------------------------


@pytest.mark.parametrize("when,word,extra", [("true", "CAT", 0.5), ("true", "", None), ('gForm == "ant"', "CAT", None)])
def test_extra_damage_reaches_the_attack(tmp_path, when, word, extra):
    vm = patched(tmp_path, "def T = {};\nfunction T:ProcessAttackEffects(c, e) {\n}\n", "ExtraDamage.lua",
                 {"CLASS": "T", "WHEN": when}, gForm="dragon", DamageEffect=Table(new=lambda c, amt, w: amt))
    T = vm.G.get("T")
    effects = Table(n=1)
    effects.set(0, Table(mWord=word))
    out = T.get("ProcessAttackEffects")(T, None, effects)
    assert (out and out.get(0)) == extra


# ---- arena and prologue --------------------------------------------------------------------

ENGINE = """def BattleEngine = {};
function BattleEngine:CanSubmitTiles() {
	if (gTimedMode) {
		return true, not mBusy;
	}
}
"""


@pytest.mark.parametrize("busy", [False, True])
def test_arena_words_also_wait_for_the_fight_to_be_idle(tmp_path, busy):
    vm = patched(tmp_path, ENGINE, "ArenaSubmit.lua", gTimedMode=True)
    e = Table(vm.G.get("BattleEngine"), mBusy=busy)
    # (True, x) lets x decide alone; (False, x) means "idle, and x"
    assert e.get("CanSubmitTiles")(e) == (False, not busy)


def test_outside_the_arena_the_game_still_decides(tmp_path):
    vm = patched(tmp_path, ENGINE, "ArenaSubmit.lua", gTimedMode=False)
    e = Table(vm.G.get("BattleEngine"))
    assert e.get("CanSubmitTiles")(e) is None


@pytest.mark.parametrize("head,rate", [(3, 8), (4, 9)])
def test_stuffy_is_certain_to_shuffle_on_step_4(tmp_path, head, rate):
    src = "def Stuffy = {};\nfunction Stuffy:SetupHead(i) {\n\tmAttacks = {gSmack, gShuffle};\n}\n"
    smack, shuffle = Table(mLore="Smack!", mRateCounter=0, mMax=-1), Table(mLore="Tile Shuffle", mRateCounter=8, mMax=9)
    vm = patched(tmp_path, src, "StuffyShuffle.lua", gSmack=smack, gShuffle=shuffle)
    s = Table(mHead=head, mAttacks=Table())  # no parent class yet, as in Stuffy:Init
    vm.G.get("Stuffy").get("SetupHead")(s, True)
    assert (shuffle.get("mRateCounter"), smack.get("mRateCounter")) == (rate, 0)


# ---- on the real scripts -----------------------------------------------------------------

GAMES = [("ba1", "BWA_LUC_DIR"), ("ba2", "BWA_LUC_DIR_BA2")]


@pytest.mark.parametrize("game,var", GAMES)
def test_every_script_goes_onto_the_real_game(tmp_path, game, var):
    if not os.environ.get(var):
        pytest.skip(var + " not set")
    root = os.path.dirname(os.path.abspath(os.environ[var]))
    files = MB.GameFiles(root)
    ops = MB.collect_ops(MB.resolve_order([MB.load_mod(MOD)], game), root, game, files=files)
    MB.stage_ops(ops, files, str(tmp_path), None)
    with open(os.path.join(MOD, "mod.json"), encoding="utf-8") as f:
        ts = json.load(f)["transforms"][game]
    assert len(ops) == len(ts)
    for rel in {files.real(t["file"]) for t in ts}:
        added = sum(files.real(t["file"]) == rel for t in ts)
        old, new = (undump(open(p, "rb").read()) for p in (files.path(rel), tmp_path / rel))
        assert len(new.p) == len(old.p) + added and [q.code for q in new.p[:-added]] == [q.code for q in old.p]


# ---- the Sphinx's letters ------------------------------------------------------------------

SPHINX = """def SphinxPuzzle = {};
function SphinxPuzzle:HasBeenCreated() {
}
"""


def sphinx(tmp_path, old, new, word, shuffle=False):
    """The board after BugFixLetters: `old` tiles stay, `new` ones may change."""
    def tile(c):
        t = Table(mLetter=c)
        t.set("SetLetter", lambda this, x: this.set("mLetter", x))
        return t

    tiles = {i: tile(c) for i, c in enumerate(old + new)}

    def find(s, c, start=0, plain=False):
        i = s.find(c, start)
        return None if i < 0 else i

    def removeidx(t, i):
        kept = [t.get(k) for k in range(len(t)) if k != i]
        t.d = dict(enumerate(kept))

    vm = patched(tmp_path, SPHINX, "SphinxLetters.lua", gTilesHigh=4, gTilesWide=4, gTileTable=Table(),
                 gBoard=Table(GridGetTile=lambda this, x, y: y * 4 + x), sexy=Table(NextRand=lambda: 5),
                 string=Table(find=find, sub=lambda s, a, n: s[a:a + n], len=len))
    vm.G.get("table").set("removeidx", removeidx)
    for i, t in tiles.items():
        vm.G.get("gTileTable").set(i, t)
    S = vm.G.get("SphinxPuzzle")
    S.get("BugFixLetters")(S, word, Table(**{}) if not new else _array([tiles[len(old) + i] for i in range(len(new))]), shuffle)
    return "".join(t.get("mLetter") for t in tiles.values())


def _array(items):
    t = Table()
    for i, x in enumerate(items):
        t.set(i, x)
    return t


@pytest.mark.parametrize("old,new,word,board", [
    ("NONMKMOHATAY", "FNOA", "FIST", "NONMKMOHATAYFISA"),  # T is on an old tile; F is kept
    ("OANNEWOOEUKH", "TTSO", "TRUTH", "OANNEWOOEUKHTTRO"),  # both Ts kept, only the R added
    ("EGOUIOTHENEY", "LXWA", "WALL", "EGOUIOTHENEYLLWA"),  # a doubled letter counts twice
    ("WATERXXXXXXX", "QZVJ", "WATER", "WATERXXXXXXXQZVJ"),  # nothing missing, nothing changed
    ("XXXXXXXXXXXX", "QZVJ", "", "XXXXXXXXXXXXQZVJ"),  # after the last riddle
    ("NIJJRJAEHDVA", "JJJJ", "TRUTH", "NIJJRJAEHDVATUTJ"),  # several added, one letter to a tile
])
def test_the_sphinx_keeps_letters_the_answer_needs(tmp_path, old, new, word, board):
    assert sphinx(tmp_path, old, new, word) == board


def test_the_sphinx_opening_deals_the_first_answer(tmp_path):
    board = sphinx(tmp_path, "", "SXXXAEIOXXXXTTTT", "SKYWH", shuffle=True)
    assert len(board) == 16 and set("SKYWH") <= set(board) and board[0] == "S"
