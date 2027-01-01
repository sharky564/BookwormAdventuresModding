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


@pytest.mark.parametrize("scripts", [pytest.param(GAME, marks=needs_game), pytest.param(GAME2, marks=needs_ba2)])
def test_shuffled_treasures_fit_the_treasure_screen(scripts):
    """Every treasure comes once, from any book; none comes after the upgrade that shares its
    place on the screen, and BA2's screen (two treasures and a companion) can be completed."""
    from bwakit.game import encounters as E
    from bwakit.mods import randomizer as R

    root = os.path.dirname(os.path.abspath(scripts))
    facts = {}
    for name in R._treasure_names(root):
        vm = VM(setmetatable=lambda t, m: t, TreasureBaseClass=Table())
        vm.load(open(os.path.join(root, R._resolve(root, "scripts/treasures/%s.luc" % name)), "rb").read())
        facts[name] = tuple(vm.G.get(name).get(k) for k in ("BOOK", "POS", "NUMBER"))
    ba2 = R._books(root) == R._BOOKS["ba2"]
    assert {n for n, (_, pos, _) in facts.items() if ba2 and 12 < pos < 19} == (R._COMPANIONS if ba2 else set())
    pairs = {u: b for u in facts for b in facts if facts[u][1] == facts[b][1] and facts[u][::2] > facts[b][::2]}
    assert pairs and pairs == {u: b for u, b in R._UPGRADES.items() if u in facts and b in facts}

    home = {}
    for b in R._books(root):
        chapters = E.chapter_slots(E.chapter_scripts_proto(F.parse_full("%s/scripts/packs/Book%d.luc" % (root, b))))
        for c, ch in enumerate(chapters, 1):
            rel = R._resolve(root, "scripts/%s.luc" % ch[-1][2])
            home[rel] = (b, c), E.boss_treasure(F.parse_full("%s/%s" % (root, rel)), set(facts))
    vanilla = dict(home.values())
    moved, early, strangers = set(), set(), 0
    for seed in range(40):
        plan = R._treasure_plan(root, str(seed))
        now = {at: plan.get(rel, (None, was))[1] for rel, (at, was) in home.items()}
        when = {t: at for at, t in now.items()}
        assert sorted(when) == sorted(vanilla.values())
        assert all(when[b] < when[u] for u, b in pairs.items())
        moved |= {t for at, t in now.items() if vanilla[at] != t}
        strangers += sum(facts[t][0] != at[0] for at, t in now.items())
        for places in ({19}, set()) if ba2 else ():  # by place on the screen: an upgrade takes its base's
            for at in sorted(now):
                places = places | {facts[now[at]][1]}
                companions = sum(12 < p < 19 for p in places)
                if len(places) > 3:
                    assert companions >= 1 and len(places) - companions >= 2, (seed, at)
                else:
                    assert companions <= 1, (seed, at)
                    early |= {at for _ in range(companions)}
    assert strangers > 400 and (not ba2 or {(4, 1), (4, 2), (4, 3)} <= early)
    assert moved == set(facts) - {"ArtemisBow"}  # 1.1 is the tutorial


@pytest.mark.parametrize("scripts", [pytest.param(GAME, marks=needs_game), pytest.param(GAME2, marks=needs_ba2)])
def test_moved_enemies_bring_their_sounds(scripts):
    """Every sound of a moved enemy is loaded by its new chapter, and no id is declared twice."""
    from bwakit.mods import randomizer as R

    root = os.path.dirname(os.path.abspath(scripts))
    args = (root, "7", 10, False, True)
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


@pytest.mark.parametrize("amount,factor,arena,want", [
    (3.0, "0.3400", False, 1.0), (1.5, "0.5724", False, 0.75), (0.25, "0.3400", False, 0.25),
    (0.5, "3.0000", False, 1.5), (3.0, "0.3400", True, 3.0),
])  # fmt: skip
def test_armor_is_scaled_with_health(amount, factor, arena, want):
    with open(os.path.join(RANDOMIZER, "Armor.lua")) as f:
        src = f.read().replace("$CLASS", "Boss").replace("$FACTOR", factor)
    vm = _vm(compile_source(src), gTimedMode=arena, int=int, XPDefenseBonus=Table(new=lambda this, n: n))
    helper = vm.G.get("BossArmor")
    assert helper.get("new")(helper, amount) == want


@pytest.mark.parametrize("scripts", [pytest.param(GAME, marks=needs_game), pytest.param(GAME2, marks=needs_ba2)])
def test_every_rebalanced_armored_enemy_has_its_armor_scaled(scripts):
    """Same factor as its health, and no armor left that goes round the helper."""
    from bwakit.mods import randomizer as R

    root = os.path.dirname(os.path.abspath(scripts))
    health, armor, by_file = {}, {}, {}
    for o in R.gen_transforms(root, seed="42", level=10, mix_bosses=True, balance_hp=2, mods=["skip_intro_tutorial"]):
        by_file.setdefault(o["file"], []).append(o)
        if o["op"] == "scale_health":
            health[o["file"]] = "%.4f" % o["factor"]
        elif o.get("source") == "Armor.lua":
            armor[o["file"]] = o["names"]["FACTOR"]
    strings = lambda p: {R.E._s(v) for t, v in p.consts if t == "str"}  # noqa: E731
    armored = {f for f in health if any("XPDefenseBonus" in strings(p) for p in X.load_chunk(os.path.join(root, f)).protos)}
    assert len(armored) > 30 and armor == {f: health[f] for f in armored}
    for f in armored:
        chunk = X.load_chunk(os.path.join(root, f))
        ctx = {}
        for o in sorted(by_file[f], key=lambda o: o["op"] in X.SPLICING_OPS):
            X.apply_op(chunk, o, RANDOMIZER, ctx)
        loads = [
            {R.E._s(p.consts[(w >> 6) & 0x3FFFF][1]) for w in p.code if (w & 0x3F) in R.E._GLOBAL_OPS}
            for p in R.E._walk(chunk)
        ]
        assert sum("XPDefenseBonus" in names for names in loads) == 1, f  # the helper's own
        helper = next(o["names"]["CLASS"] for o in by_file[f] if o.get("source") == "Armor.lua") + "Armor"
        made = X.init_proto(chunk)
        assert helper in {R.E._s(made.consts[(w >> 6) & 0x3FFFF][1]) for w in made.code if (w & 0x3F) in R.E._GLOBAL_OPS}, f


@pytest.mark.parametrize("scripts", [pytest.param(GAME, marks=needs_game), pytest.param(GAME2, marks=needs_ba2)])
@pytest.mark.parametrize("seed", ["1", "42", "7"])
def test_balanced_xp_fits_the_place(scripts, seed):
    """Every fight gives about what that place normally does, 0 included, so Lex never levels
    far ahead of the chapter he is in."""
    from bwakit.mods import randomizer as R

    root = os.path.dirname(os.path.abspath(scripts))
    made = {
        o["file"]: o["value"]
        for o in R.gen_transforms(root, seed=seed, level=10, mix_bosses=True, balance_xp=2, mods=["skip_intro_tutorial"])
        if o["op"] == "set_xp"
    }
    per_book, orig, name2path = R._assign(root, seed, 10, R.MIX, True)
    own, usual, now = R._base_mxp(root, name2path), 0, 0
    for b in per_book:
        for i, s in enumerate(per_book[b][4]):
            place = own.get(orig[(b, i)], 1)
            given = made.get(R._resolve(root, "scripts/%s.luc" % name2path[s[7]]), own.get(s[7], 1))
            if s[7] != orig[(b, i)]:
                assert abs(given - place) <= 0.3 * place + 0.5, (b, s[0], s[7])
            usual, now = usual + place, now + given
            assert now <= 1.3 * usual + 2, (b, s[0])


@needs_game
@pytest.mark.parametrize("skipped", [False, True])
def test_chapter_1_is_shuffled_once_its_lesson_is_skipped(skipped):
    """Through the build's own step, with the options the page starts with."""
    root = os.path.dirname(os.path.abspath(GAME))
    ids = ["randomizer"] + ["skip_intro_tutorial"] * skipped
    mods = MB.resolve_order([MB.load_mod(os.path.join(ROOT, "mods", i)) for i in ids], "ba1")
    was = {"TrojanSpearman", "TrojanWarrior", "WarHound", "TrojanCaptain", "Alexander", "Polydamas"}
    old = {
        r[3]
        for _, o in MB.collect_ops(mods, root, "ba1", {"randomizer": {"level": 10}})
        if o["op"] == "repoint_roster" and "/books/" in o["file"].lower()
        for r in o["repoints"]
    }
    assert len(was & old) >= 5 if skipped else not was & old


@pytest.mark.parametrize("chapter1", [False, True])
@pytest.mark.parametrize("scripts", [pytest.param(GAME, marks=needs_game), pytest.param(GAME2, marks=needs_ba2)])
def test_bosses_anywhere(scripts, chapter1):
    """Mixed in, every enemy still appears once, the survival fights stay, each chapter keeps
    its treasure and its cutscene's art, and the other modes' seeds give what they always did."""
    from bwakit.mods import randomizer as R

    root = os.path.dirname(os.path.abspath(scripts))
    args = (root, "7", 10, R.MIX, chapter1)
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


ALTAR = """def BattleEngine = {};
function BattleEngine:DrawAltar(g, awl) {
	log("altar");
}
function BattleEngine:UpdateEndChapterState() {
	log("update");
}
function BattleEngine:Destructor() {
	log("end");
}
"""


@pytest.mark.parametrize("chapter,companion,scene,first,replay,drawn", [
    (10, True, False, False, False, ["MonkeyKing"]), (1, False, False, False, False, ["altar"]),
    (1, True, True, False, False, []),  # the companion is in its own scene
    (3, True, False, False, False, []),  # so is this one: the chapter's
    (3, True, False, True, False, ["MonkeyKing"]), (7, False, False, True, False, ["altar"]),  # before the story scene
    (3, False, False, False, True, ["altar"]),  # a replay shows its trophy on the altar
])
def test_a_new_companion_takes_the_altars_place(tmp_path, chapter, companion, scene, first, replay, drawn):
    chunk = _chunk(tmp_path, ALTAR)
    X.apply_op(chunk, {"op": "append_script", "source": "NewCompanion.lua"}, RANDOMIZER)
    log, made = [], []

    def new(this, path):
        name = path.split("/")[-1][:-4]
        made.append(name)
        return Table(mAnimId=5, Play=lambda *a: None, Draw=lambda this, g, x, y: log.append(name),
                     Update=lambda this: log.append("moves"))

    manager = Table(GetSelectedChapter=lambda this: Table(mChapterNumber=chapter), mSelectedBook=Table(mCompanionScene=scene, mAwardBeforeScene=first))
    vm = _vm(F.emit_popcap(chunk), log=log.append, gReplayMode=replay, gBookManager=manager, gAppWidth=800,
             PAMAnimator=Table(new=new), sexy=Table(DeletePopAnim=lambda i: log.append(i)))  # fmt: skip
    engine, g = vm.G.get("BattleEngine"), Recorder("g", [])
    for k, v in {"mAltarIsCompanion": companion, "mAltarX": 540, "mPlayerPtr": Table(mLastTreasureName="Monkey King"),
                 "mAltarFadeOutAmt": 0, "mAltarFadeOutLevel": 0}.items():
        engine.set(k, v)
    engine.get("DrawAltar")(engine, g, 0)
    engine.get("DrawAltar")(engine, g, 0)
    assert log == drawn * 2 and len(made) == (drawn == ["MonkeyKing"])
    log.clear()
    assert engine.get("AwardLeaving")(engine) == 0
    engine.set("mAltarFadeOutAmt", -3)
    for level, leaving in ((155, 100), (0, 255)):
        engine.set("mAltarFadeOutLevel", level)
        assert engine.get("AwardLeaving")(engine) == leaving
        engine.get("DrawAltar")(engine, g, 0)
    assert log == drawn * (1 if first else 2) and engine.get("mAltarX") == 540  # gone once the scene plays
    log.clear()
    engine.get("UpdateEndChapterState")(engine)
    engine.get("Destructor")(engine)
    assert log == (["update", "moves", 5, "end"] if made else ["update", "end"])


BOOK = """def Book = {};
def BookManager = {};
def BattleEngine = {};
Book.mCurrentCutScene = nil;
Book.mPlayingCutScene = false;
function Book:GetSelectedChapter() { return {mChapterNumber = 1}; }
function Book:FinishedOffAllEnemies() { self.mCurrentCutScene = OWN; }
function Book:HasVictoryCompleteDialog(chapter, stage, ignore_if_seen) { return DIALOG; }
function Book:OnVictoryComplete(stage) { log("dialog"); }
function Book:ChapterCompleted(chap_num, lex_won, from_options) { log("completed"); }
function BookManager:OnVictoryComplete(stage) { return self.mSelectedBook:OnVictoryComplete(stage); }
function BattleEngine.TreasureDialogDone() { log("curtain"); }
"""


@pytest.mark.parametrize("name,own,dialog,frames", [
    ("Monkey King", None, False, ["ENTER", "CROWNED"]), ("Mother Goose", None, True, ["ESCAPE", "IDLE"]),
    ("Mother Goose", Table(mChapNum=10), True, []), (None, None, True, []),
])
def test_a_companion_arrives_in_its_own_scene(tmp_path, name, own, dialog, frames):
    """It waits while the companion is announced, plays, then hands over to the chapter's dialog."""
    chunk, log, played = _chunk(tmp_path, BOOK), [], []
    for source in ("CompanionArrives.lua", "CompanionWaits.lua"):
        X.apply_op(chunk, {"op": "append_script", "source": source}, RANDOMIZER)
    pam = Table(mAnimId=5, mDone=False, Play=lambda this, f: played.append(f), Update=lambda this: None)
    engine = Table(mAltarIsCompanion=name is not None, mPlayerPtr=Table(mLastTreasureName=name or "Mad Hat"))
    vm = _vm(F.emit_popcap(chunk), log=log.append, gReplayMode=False, gTimedMode=False, gAppWidth=800, OWN=own,
             DIALOG=dialog, gBattleEngine=engine, PAMAnimator=Table(new=lambda this, path, listener: pam),
             convpanel=Table(Active=lambda: "dialog" in log), sexy=Table(DeletePopAnim=log.append))  # fmt: skip
    book, manager = vm.G.get("Book"), vm.G.get("BookManager")
    manager.set("mSelectedBook", book)
    vm.G.set("gBookManager", manager)
    book.get("FinishedOffAllEnemies")(book)
    assert played == ([frames[0], 9999999] if frames else [])
    assert book.get("HasVictoryCompleteDialog")(book, None, 5, True) == (dialog or bool(frames))
    started = manager.get("OnVictoryComplete")(manager, 5)
    if frames:
        assert started is True and log == []
        played[:] = played[2:]
        scene = book.get("mCompanionScene")
        for _ in frames:
            book.get("CompanionSceneStopped")(5, "STOPPED", None, pam)
        assert played[: len(frames)] == frames  # idling repeats
        for _ in range(100):
            book.get("UpdateCompanionScene")(scene)
        assert log == ["dialog" if dialog else "curtain"]
    else:
        assert log == ["dialog"]
    log.clear()
    book.get("ChapterCompleted")(book, 1, True, False)
    assert log == ([5, "completed"] if frames else ["completed"])


@pytest.mark.parametrize("name,award_first", [("Mother Goose", False), ("Monkey King", True), (None, True)])
def test_a_story_scene_waits_for_another_award(tmp_path, name, award_first):
    """Chapter 4.3 keeps Mother Goose's rescue; anything else it gives is shown before that."""
    chunk, log = _chunk(tmp_path, BOOK), []
    X.apply_op(chunk, {"op": "append_script", "source": "CompanionArrives.lua"}, RANDOMIZER)
    own = Table(mChapNum=3, mDrawFunc=None, mPAM=Table(mAnimId=5))
    engine = Table(mAltarIsCompanion=name is not None, mPlayerPtr=Table(mLastTreasureName=name or "Mad Hat"),
                   AwardLeaving=lambda this: leaving)  # fmt: skip
    vm = _vm(F.emit_popcap(chunk), log=log.append, gReplayMode=False, gTimedMode=False, OWN=own, gBattleEngine=engine,
             sexy=Table(SetPopAnimColor=lambda i, color: log.append(color.get("a"))))  # fmt: skip
    book = vm.G.get("Book")
    book.set("mCutScenes", Table(GooseStew=own, Crowned=Table()))
    book.set("DefaultCutSceneDraw", lambda g, scene: log.append("scene"))
    vm.G.set("gBookManager", Table(mSelectedBook=book))
    book.get("FinishedOffAllEnemies")(book)
    assert book.get("mCompanionScene") is False and book.get("mAwardBeforeScene") is award_first
    for leaving in (0, 100, 255):
        own.get("mDrawFunc")(None, own)
    assert log == ([100, "scene", 255, "scene"] if award_first else [255, "scene"] * 3)


BOSS = """def Boss = {};
function Boss:new() {
	return Boss:Init();
}
function Boss:Init() {
	local t = PAMBasedEnemy:Init(12);
	t.mXP = 20;
	t.mName = "Boss";
	return t;
}
"""


@pytest.mark.parametrize("arena", [False, True])
def test_a_balanced_boss_is_itself_in_the_arena(tmp_path, arena):
    def base_init(this, health):
        boss = Table(now=health, most=health)
        boss.set("SetHealth", lambda b, now, most: (b.set("now", now), b.set("most", most)) and None)
        return boss

    rel = "scripts/Boss.luc"
    (tmp_path / "scripts").mkdir()
    (tmp_path / rel).write_bytes(compile_source(BOSS))
    scaling, randomizer = {"id": "a", "_dir": ""}, {"id": "b", "_dir": RANDOMIZER}
    ops = [
        (scaling, {"op": "scale_health", "factor": 3}),  # another mod's: the arena keeps it
        (randomizer, {"op": "read_base_stats"}),
        (randomizer, {"op": "append_script", "source": "ArenaStats.lua", "names": {"CLASS": "Boss"},
                      "base_stats": True}),
        (randomizer, {"op": "scale_health", "factor": 2}),
        (randomizer, {"op": "set_xp", "value": 90}),
    ]  # fmt: skip
    # through the build's own step, which reorders ops
    MB.stage_ops([(m, dict(o, file=rel)) for m, o in ops], MB.GameFiles(str(tmp_path)), str(tmp_path / "out"))
    cls = _vm((tmp_path / "out" / rel).read_bytes(), PAMBasedEnemy=Table(Init=base_init), gTimedMode=arena).G.get("Boss")
    boss = cls.get("new")(cls)
    assert [boss.get(k) for k in ("now", "most", "mXP")] == ([36, 36, 20] if arena else [72, 72, 90])


@pytest.mark.parametrize(
    "scripts", [pytest.param(GAME, marks=needs_game), pytest.param(GAME2, marks=needs_ba2)]
)
@pytest.mark.parametrize("mix", [False, True])
def test_every_rebalanced_arena_boss_keeps_its_arena_stats(scripts, mix):
    from bwakit.mods import randomizer as R

    root = os.path.dirname(os.path.abspath(scripts))
    arena = set()
    for b in range(1, 7):
        f = os.path.join(scripts, "packs", "BossList%d.luc" % b)
        if os.path.exists(f):
            arena |= {R.E._s(v) for p in X.load_chunk(f).protos for t, v in p.consts if t == "str"}
    ops = R.gen_transforms(root, seed="1", level=3, keep_bosses=False, mix_bosses=mix, balance_hp=2, balance_xp=2)
    kept, read, changed = {}, set(), set()
    for o in ops:
        if o["op"] == "read_base_stats":
            assert o["file"] not in changed, "its numbers are read after they change"
            read.add(o["file"])
        elif o.get("base_stats"):
            kept[o["file"]] = o["names"]["CLASS"]
        elif o["op"] in ("scale_health", "set_xp"):
            changed.add(o["file"])
    bosses = {f for f in changed if os.path.basename(f)[:-4] in arena}
    assert len(bosses) > 10 and bosses <= set(kept) == read
    for f, name in kept.items():
        c = X.load_chunk(os.path.join(root, f))
        assert None not in X.base_stats(c), f
        X.function_proto(c, name + ":new")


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
