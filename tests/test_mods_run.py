"""Run the code the mods splice in, in tests/minivm.py. The first tests need no game files;
the rest run the modded game functions and need BWA_LUC_DIR = BA1's extracted scripts/ folder,
BWA_LUC_DIR_BA2 = BA2's."""

import os
import re
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from bwakit.bytecode import luc_file as F  # noqa: E402
from bwakit.poplua import compile_source  # noqa: E402
from minivm import VM, LuaError, Recorder, Table  # noqa: E402
from modkit import build as MB  # noqa: E402
from modkit import transform as X  # noqa: E402

SRC = """def C = {};
function C.Plain() {
	return 1;
}
function C:Method(a) {
	return a;
}
"""
CALLS = [{"global": "gBoard", "method": "Set", "args": [{"bool": False}]}]


def _chunk(tmp_path, src=SRC):
    f = tmp_path / "t.luc"
    f.write_bytes(compile_source(src))
    return X.load_chunk(str(f))


def _vm(data, **g):
    vm = VM(**g)
    vm.load(data)
    return vm


def test_injected_globals_load_without_a_self(tmp_path):
    c = _chunk(tmp_path)
    for fn in ("C.Plain", "C:Method"):
        X.apply_op(c, {"op": "inject_self_global_calls", "function": fn, "calls": CALLS}, "")
        X.apply_op(c, {"op": "inject_global_call", "function": fn, "global": "profile",
                       "method": "Set", "args": [{"str": "k"}]}, "")
    log, seen = [], []
    profile = Table(Set=lambda *a: seen.append(a))
    # a field on self with the global's name must not hide the global
    vm = _vm(F.emit_popcap(c), gBoard=Recorder("gBoard", log), profile=profile)
    C = vm.G.get("C")
    assert C.get("Plain")() == 1
    assert C.get("Method")(Table(gBoard="mine"), 5) == 5
    assert log == [("gBoard", "Set", False)] * 2 and seen == [("k",)] * 2


def test_scoped_load_without_a_self_is_the_crash(tmp_path):
    """What the injector used to emit (op 42) fails in a plain function."""
    c = _chunk(tmp_path)
    X.apply_op(c, {"op": "inject_self_global_calls", "function": "C.Plain", "calls": CALLS}, "")
    p = c.protos[X.function_proto(c, "C.Plain")]
    p.code[0] = (p.code[0] & ~0x3F) | X.OP_GETSCOPED
    vm = _vm(F.emit_popcap(c), gBoard=Recorder("gBoard", []))
    with pytest.raises(LuaError, match="nil value"):
        vm.G.get("C").get("Plain")()


def test_self_call_refuses_a_plain_function(tmp_path):
    op = {"op": "inject_self_call", "method": "M", "args": [1], "ret": 1}
    X.apply_op(_chunk(tmp_path), dict(op, function="C:Method"), "")
    with pytest.raises(ValueError, match="needs a method"):
        X.apply_op(_chunk(tmp_path), dict(op, function="C.Plain"), "")


def test_a_new_method_is_compiled_and_bound(tmp_path):
    (tmp_path / "m.lua").write_text("function C:Extra(n) {\n\treturn n + 1;\n}\n")
    c = _chunk(tmp_path)
    X.apply_op(c, {"op": "append_bound_method", "class": "C", "method": "Extra",
                   "source": "m.lua"}, str(tmp_path))
    C = _vm(F.emit_popcap(c)).G.get("C")
    assert C.get("Extra")(C, 4) == 5 and C.get("Plain")() == 1


# ---- the shipped mods, on real game files -----------------------------------------------

GAME = os.environ.get("BWA_LUC_DIR")
needs_game = pytest.mark.skipif(not GAME, reason="BWA_LUC_DIR not set")
GAME2 = os.environ.get("BWA_LUC_DIR_BA2")
needs_ba2 = pytest.mark.skipif(not GAME2, reason="BWA_LUC_DIR_BA2 not set")


def _stager(scripts, game, tmp_path):
    """go(script, *mods): proto lookup in that script with those mods composed in."""
    root = os.path.dirname(os.path.abspath(scripts))
    if MB.detect_game(root) != game:
        pytest.skip("%s isn't %s's scripts folder" % (scripts, game))

    def go(rel, *ids):
        mods = MB.resolve_order([MB.load_mod(os.path.join(ROOT, "mods", i)) for i in ids], game)
        files = MB.GameFiles(root)
        ops = [o for o in MB.collect_ops(mods, root, game, files=files) if o[1]["file"] == files.real(rel)]
        MB.stage_ops(ops, files, str(tmp_path))
        path = tmp_path / rel if ops else files.path(files.real(rel))
        from bwakit.poplua import undump

        chunk, main = X.load_chunk(str(path)), undump(open(path, "rb").read())
        return lambda fn: main.p[X.function_proto(chunk, fn)]

    return go


@pytest.fixture
def staged(tmp_path):
    return _stager(GAME, "ba1", tmp_path)


@pytest.fixture
def staged2(tmp_path):
    return _stager(GAME2, "ba2", tmp_path)


def _engine(log):
    return dict(gBattleEngine=Recorder("gBattleEngine", log), gBoard=Recorder("gBoard", log))


@needs_game
def test_scramble_lesson_closes_and_unlocks(staged):
    log = []
    fn = staged("scripts/Tutorial.luc", "enable_scramble")("Tutorial.Chap4ScrambleUpdate")
    assert VM(**_engine(log)).run(fn, []) == []
    assert [e[1] for e in log] == [
        "ScrambleUseNormalForDisabled", "RestoreState", "RemoveOverlayCallback", "IntroDialogComplete"
    ]


@needs_game
def test_scramble_unlocks_when_the_intro_and_play_tutorial_end(staged):
    log = []
    fader = Recorder("fader", log)
    fader.set("mDone", True)
    it = Table(mState=4, mFader=fader)
    fn = staged("scripts/IntroTutorial.luc", "enable_scramble")("IntroTutorial.Update")
    g = _engine(log)
    for who in ("mPlayerPtr", "mEnemyPtr"):
        g["gBattleEngine"].set(who, Recorder(who, log))
    VM(IntroTutorial=it, **g).run(fn, [])
    assert ("gBoard", "SetScrambleDisabled", False) in log and it.get("mState") == -1

    log.clear()  # state 2 (spelling PLAY): scramble must stay off
    it.set("mState", 2)
    it.set("mNextLetter", "P")
    it.set("mArrow", Table(mY=0, mDY=1, mBTY=40, mTTY=0))
    VM(IntroTutorial=it, **g).run(fn, [])
    assert ("gBoard", "SetScrambleDisabled", False) not in log

    log.clear()
    me = Table(mCObj=Recorder("be", log, {"GetState": "END"}), BE_END_CHAPTER="END")
    VM(**_engine(log)).run(staged("scripts/BattleEngine.luc", "enable_scramble")("BattleEngine:IntroDialogComplete"), [me])
    assert log[0] == ("gBoard", "SetScrambleDisabled", False)


@needs_game
@pytest.mark.parametrize("book", [2, 3])
def test_skipped_book_intro_reports_no_dialog(staged, book):
    """BattleEngine starts a chapter's first enemy only if HasInitialTileDialog is false."""
    get = staged("scripts/books/Book%d.luc" % book, "disable_dialog")
    me = Table()
    assert VM().run(get("Book%d:HasInitialTileDialog" % book), [me, None]) == [False]
    assert VM().run(get("Book%d:InitialTilesDone" % book), [me]) == [False]


@needs_game
def test_resistance_never_turns_no_damage_or_healing_into_damage(staged):
    fn = staged("scripts/creatures/CreatureBaseClass.luc", "enemy_resistance")("CreatureBaseClass:ApplyResistance")
    me = Table()

    def hit(amt, book, chapter=1, stage=1):
        sel = Table(mBookNum=book, mSelectedChapter=Table(mChapterNumber=chapter))
        vm = VM(gBattleEngine=Table(mEnemyPtr=me, mStageNum=stage), gBookManager=Table(mSelectedBook=sel),
                common=Table(DecimalFloor=lambda v, d: int(v / d) * d))
        return vm.run(fn, [me, amt])[0]

    assert [hit(a, 3, 10, 5) for a in (0, -2, 5.0)] == [0, -2, 1.0]
    assert hit(5.0, 1, 10, 5) == 5.0 and hit(0.25, 3, 10, 5) == 0.25


@needs_game
def test_rack_spells_the_word_only_in_campaign_fights(staged):
    fn = staged("scripts/TileEngine.luc", "misunderstanding_rack", "skip_intro_tutorial")("TileEngine:NextNeeded")
    sel = Table(mSelectedChapter=Table(mChapterNumber=1))

    def deal(**g):
        tiles = Table(n=0)
        vm = VM(gTileTable=tiles, gBookManager=Table(mSelectedBook=sel), **g)
        for t in range(100, 116):
            tiles.set(t, Table(mLetter=vm.run(fn, [Table(), t, "Z"])[0]))
        return "".join(sorted(tiles.get(t).get("mLetter") for t in range(100, 116)))

    assert deal() == "".join(sorted("MISUNDERSTANDING"))
    assert deal(gMiniGame=Table()) == deal(gTimedMode=True) == "Z" * 16


@needs_game
def test_replaying_a_chapter_after_beating_it_still_starts_the_enemy(staged):
    """Beating a boss sets Tutorial.mCanShowEndDialog; left set, a replayed Book 1 chapter
    says it has an intro dialog and then doesn't show one, so the enemy never starts."""
    get = staged("scripts/books/Book.luc", "disable_dialog")
    tutorial = Table(mCanShowEndDialog=True)
    vm = VM(Tutorial=tutorial)
    assert vm.run(get("Book:HasVictoryCompleteDialog"), [Table(), None, 5, True]) == [False]
    assert tutorial.get("mCanShowEndDialog") is False


# ---- BA2 ---------------------------------------------------------------------------------


def _ba2_intro(get, book, chapter, replay=False):
    """(HasInitialTileDialog(), InitialTilesDone(), engine calls, profile writes) as a chapter's
    first enemy starts, with the game's own functions around the mod's."""
    log, saved = [], {}

    def seen(chap, stage):
        return not any(
            (e.get("mChapter"), e.get("mStage"), e.get("mBook")) == (chap, stage, book)
            for e in (saved.get("SeenStageDialog") or Table()).d.values()
        )

    name = "Book%d" % book
    chap = Table(mChapterNumber=chapter)
    me = Table(mBookNum=book, GetSelectedChapter=lambda *a: chap)
    # stand-ins for the game's: "is a dialog registered" and "show it"
    me.set("HasInitialTileDialog", get(name + ":HasInitialTileDialog"))
    engine = Recorder("gBattleEngine", log)
    engine.set("mStageNum", 1)
    vm = VM(gBattleEngine=engine, gReplayMode=replay, gTimedMode=False,
            profile=Table(Set=lambda k, v: saved.__setitem__(k, v)),
            Tutorial=Table(NeedsStageTutorial=seen),
            Book=Table(HasInitialTileDialog=lambda *a: "game's own"))
    has = vm.run(me.get("HasInitialTileDialog"), [me, None])
    done = vm.run(get(name + ":InitialTilesDone"), [me])
    return has, done, [e[1] for e in log], saved


@needs_ba2
@pytest.mark.parametrize("book", [4, 5, 6])
def test_ba2_chapter_intro_is_skipped_and_the_fight_starts(staged2, book):
    get = staged2("scripts/books/Book%d.luc" % book, "disable_dialog")
    for chapter in (1, 4, 6, 7, 10):
        has, done, calls, _ = _ba2_intro(get, book, chapter)
        assert (has, done, calls) == ([False], [False], []), chapter
        # a replayed chapter starts its enemy only through IntroDialogComplete
        has, done, calls, _ = _ba2_intro(get, book, chapter, replay=True)
        assert (has, done, calls) == ([False], [True], ["IntroDialogComplete"]), chapter


@needs_ba2
def test_ba2_treasure_lesson_and_rainbow_gift_are_kept(staged2):
    get = staged2("scripts/books/Book4.luc", "disable_dialog")
    me = Table(mBookNum=4)
    vm = VM(Book=Table(HasInitialTileDialog=lambda *a: "game's own"))
    assert [vm.run(get("Book4:HasInitialTileDialog"), [me, c]) for c in (2, 8)] == [["game's own"]] * 2


@needs_ba2
def test_ba2_resistance_scales_books_5_and_6_only(staged2):
    fn = staged2("scripts/creatures/CreatureBaseClass.luc", "enemy_resistance")("CreatureBaseClass:ApplyResistance")
    me = Table()

    def hit(book, chapter, stage=1, amt=10.0):
        sel = Table(mBookNum=book, mSelectedChapter=Table(mChapterNumber=chapter))
        vm = VM(gBattleEngine=Table(mEnemyPtr=me, mStageNum=stage), gBookManager=Table(mSelectedBook=sel),
                common=Table(DecimalFloor=lambda v, d: int(v / d) * d))
        return vm.run(fn, [me, amt])[0]

    assert [hit(0, 1), hit(4, 10, 5), hit(-1, 1), hit(5, 1)] == [10.0] * 4
    curve = [hit(b, c, s) for b in (5, 6) for c in range(1, 11) for s in ((1,) if c == 7 else (1, 5))]
    assert curve == sorted(curve, reverse=True) and curve[-1] == 2.0


@pytest.mark.parametrize("game", [pytest.param("ba1", marks=needs_game), pytest.param("ba2", marks=needs_ba2)])
def test_resistance_applies_once_to_buffered_damage(request, game):
    """Attacks add up in mDamageBuffer and are then paid out through DecHealth again."""
    go = request.getfixturevalue("staged" if game == "ba1" else "staged2")
    get = go("scripts/creatures/CreatureBaseClass.luc", "enemy_resistance")
    book = {"ba1": 3, "ba2": 6}[game]
    log = []
    me = Table(mHealth=50.0, mMaxHealth=50.0, mDamageBuffer=0, mHealthBar=Recorder("bar", log), mState=1,
               mHealthLostAnims=Table(), mTreasures=Table(), mStatusEffects=Table())
    sel = Table(mBookNum=book, mSelectedChapter=Table(mChapterNumber=10))
    vm = VM(gBattleEngine=Table(mEnemyPtr=me, mStageNum=1, mPlayerPtr=Table()), CREATURE_DYING=9,
            gBookManager=Table(mSelectedBook=sel), Heart=Recorder("Heart", log),
            common=Table(DecimalFloor=lambda v, d: int(v / d) * d, Append=lambda *a: None))
    me.set("ApplyResistance", lambda *a: vm.run(get("CreatureBaseClass:ApplyResistance"), list(a))[0])
    vm.run(get("CreatureBaseClass:DecHealth"), [me, 10.0])
    assert (me.get("mHealth"), me.get("mDamageBuffer")) == (50.0, 10.0)
    me.set("mDamageBuffer", None)
    vm.run(get("CreatureBaseClass:DecHealth"), [me, 10.0])
    assert me.get("mHealth") == 50.0 - 2.0


@needs_ba2
def test_ba2_rack_leaves_the_prologue_and_wild_tiles_alone(staged2):
    fn = staged2("scripts/TileEngine.luc", "misunderstanding_rack", "skip_intro_tutorial")("TileEngine:NextNeeded")

    def first(book, letter):
        sel = Table(mSelectedChapter=Table(mChapterNumber=1), mBookNum=book)
        return VM(gTileTable=Table(n=0), gBookManager=Table(mSelectedBook=sel)).run(fn, [Table(), 1, letter])[0]

    assert [first(4, "Z"), first(0, "Z"), first(4, "?")] == ["M", "Z", "?"]


@needs_ba2
def test_ba2_randomizer_keeps_the_rosters_in_step():
    from bwakit.mods import randomizer as R

    root = os.path.dirname(os.path.abspath(GAME2))
    ops = R.gen_transforms(root, seed="7", level=10, balance_hp=2, balance_xp=2)
    assert {o["file"].split("/")[-1] for o in ops if o["op"] == "repoint_roster"} == {
        "Book4.luc", "Book5.luc", "Book6.luc"
    }
    moved = {r[2] for o in ops if o["op"] == "repoint_roster" for r in o["repoints"]}
    assert moved and not moved & (R._SURVIVAL | {"BigBadWolf", "Stuffy"})
    with pytest.raises(ValueError, match="BA1 only"):
        R.gen_transforms(root, treasures=True)


@pytest.mark.parametrize("scripts", [pytest.param(GAME, marks=needs_game), pytest.param(GAME2, marks=needs_ba2)])
def test_moved_enemies_bring_their_sounds(scripts):
    """Every sound of a moved enemy is loaded by its new chapter, and no id is declared twice."""
    from bwakit.mods import randomizer as R

    root = os.path.dirname(os.path.abspath(scripts))
    args = (root, "7", 10, False, False)
    ops, (moved, name2path) = R._sound_transforms(*args), R._moved(*args)
    renamed = {o["file"]: o["names"] for o in ops if o["op"] == "rename_consts"}
    lists = {o["file"].lower(): o["data"].decode("latin-1") for o in ops if o["op"] == "replace_file"}
    home, where = {}, {}
    for b in R._books(root):
        for chapter, sounds in R._chapter_sounds(root, b)[1].items():
            home.update(dict.fromkeys(sounds, (b, chapter)))
        for group in lists["properties/book%d.xml" % b].split("<Resources ")[1:]:
            chapter = re.match(r'id="Book\d+Chapter(\d+)"', group)
            for new in re.findall(r'id="(MOVED_\w+)"', group):
                assert "SOUND_" + new not in where
                where["SOUND_" + new] = b, int(chapter.group(1))
    assert where
    for name, now, came, _ in moved:
        rel = R._resolve(root, "scripts/%s.luc" % name2path[name])
        if now[:2] != came[:2]:
            for old, new in renamed.get(rel, {}).items():
                assert home[old] == came[:2] and where[new] == now[:2]


@pytest.mark.parametrize("scripts", [pytest.param(GAME, marks=needs_game), pytest.param(GAME2, marks=needs_ba2)])
def test_bosses_anywhere(scripts):
    """Mixed in, every enemy still appears once, the survival fights stay, each chapter keeps
    its treasure and its cutscene's art, and the other modes' seeds give what they always did."""
    from bwakit.mods import randomizer as R

    root = os.path.dirname(os.path.abspath(scripts))
    args = (root, "7", 10, R.MIX, False)
    per_book, orig, name2path = R._assign(*args)
    now = {(b, i): s[7] for b in per_book for i, s in enumerate(per_book[b][4])}
    assert sorted(now.values()) == sorted(orig.values())
    assert all(now[k] == nm for k, nm in orig.items() if nm in R._SURVIVAL)
    last = {k for k in now if per_book[k[0]][4][k[1]][2]}
    bosses = {orig[k] for k in last}
    assert any(now[k] not in bosses for k in last) and any(now[k] in bosses for k in set(now) - last)

    ops = {o["source"]: o["names"] for o in R._mix_transforms(*args, False)}
    awards = dict(x.split(" = :") for x in ops["BossTreasures.lua"]["TREASURES"].split(", "))
    owners = dict(x.split(" = ") for x in ops["Cutscenes.lua"]["OWNERS"].split(", "))
    for b, i in now:
        key, was = "b%dc%d" % (b, per_book[b][4][i][0]), orig[(b, i)]
        if now[(b, i)] != was and (b, i) in last:
            assert key in awards
        if now[(b, i)] != was and was in per_book[b][5] and was != "Cat":
            assert owners[key] == '"%s"' % name2path[was]


RANDOMIZER = os.path.join(ROOT, "mods", "randomizer")
AWARD = """def BattleEngine = {};
function BattleEngine:SetupEnemy(a, name, mid, final) {
	def self.mEnemyPtr = {mTreasure = "own"};
}
"""


@pytest.mark.parametrize("chapter,final,timed,treasure", [
    (2, True, False, "the chapter's"), (2, False, False, None),
    (3, True, False, "own"),  # its boss never moved
    (2, False, True, "own"),  # the arena awards nothing and is left alone
])
def test_the_chapter_gives_its_treasure(tmp_path, chapter, final, timed, treasure):
    prize = Table(new=lambda this: "the chapter's")
    manager = Table(mSelectedBook=Table(mBookNum=1), GetSelectedChapter=lambda this: Table(mChapterNumber=chapter))
    chunk = _chunk(tmp_path, AWARD)
    X.apply_op(chunk, {"op": "append_script", "source": "BossTreasures.lua", "names": {"TREASURES": "b1c2 = :Prize"}},
               RANDOMIZER)  # fmt: skip
    vm = _vm(F.emit_popcap(chunk), gTimedMode=timed, Prize=prize, gBookManager=manager)
    engine = vm.G.get("BattleEngine")
    engine.get("SetupEnemy")(engine, False, "X", False, final)
    assert engine.get("mEnemyPtr").get("mTreasure") == treasure


def test_a_moved_enemys_animation_plays_the_copy_of_its_sound(tmp_path):
    chunk = _chunk(tmp_path, "def PAMAnimator = {};\nfunction PAMAnimator.PAMListener(a, b, c) {\n\theard(c);\n}\n")
    X.apply_op(chunk, {"op": "append_script", "source": "AnimationSounds.lua", "names": {"NAMES": 'OLD = "NEW"'}}, RANDOMIZER)
    heard, loaded = [], {"OLD": None}
    vm = _vm(F.emit_popcap(chunk), heard=heard.append, string=Table(upper=str.upper),
             table=Table(contains=lambda t, k: k in loaded), gTimedMode=False)  # fmt: skip
    listen = vm.G.get("PAMAnimator").get("PAMListener")
    listen(1, "playsound", "OLD")  # its home chapter: the old name is loaded
    loaded.clear()
    listen(1, "playsound", "OLD")
    listen(1, "playsound", "OTHER")
    listen(1, "offset", "OLD")
    assert heard == ["OLD", "NEW", "OTHER", "OLD"]


def test_volume_2s_scramble_arrow_comes_down(tmp_path):
    from test_bug_fixes import Profile

    chunk = _chunk(tmp_path, "def BattleEngine = {};\nfunction BattleEngine:UpdateScrambleArrow() {\n\tran();\n}\n")
    X.apply_op(chunk, {"op": "append_script", "source": "NoArrow.lua"}, os.path.join(ROOT, "mods", "enable_scramble"))
    ran, profile = [], Profile(TutorialScrambleArrow=True)
    vm = _vm(F.emit_popcap(chunk), ran=lambda: ran.append(1), profile=profile)
    engine = vm.G.get("BattleEngine")
    engine.get("UpdateScrambleArrow")(engine)
    assert profile.s == {"TutorialScrambleArrow": False} and ran


@pytest.mark.parametrize("scripts", [pytest.param(GAME, marks=needs_game), pytest.param(GAME2, marks=needs_ba2)])
def test_a_mixed_build_needs_its_cutscene_art(scripts, tmp_path):
    """The build's roster check takes a mixed game, and refuses it without Cutscenes.lua."""
    from bwakit.game import encounters as E
    from bwakit.mods import randomizer as R

    root = os.path.dirname(os.path.abspath(scripts))
    vanilla = lambda rel: X.load_chunk(os.path.join(root, R._resolve(root, rel)))  # noqa: E731

    def check(skip=()):
        made = {}
        for o in R.gen_transforms(root, seed="7", level=10, mix_bosses=True):
            if o.get("source") not in skip and ("books/" in o["file"] or "packs/Book" in o["file"]) and "lua" not in o["op"]:
                c = made.setdefault(o["file"].lower(), vanilla(o["file"]))
                X.apply_op(c, o, RANDOMIZER)
        E.check_rosters(lambda rel: made.get(rel.lower()) or vanilla(rel), vanilla, R._books(root))

    check()
    with pytest.raises(ValueError, match="cutscene"):
        check(skip=("Cutscenes.lua",))
