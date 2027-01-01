"""Seeded randomizer for Bookworm Adventures.

Reorders creatures by repointing the AddEnemy name constants in books/Book{N}.luc (the
roster the engine fights) and, slot for slot, the preload paths in packs/Book{N}.luc: the
engine loads creature scripts from packs/ by position, from the stage it resumes at, so the
two must agree at every level or `Name:new()` crashes on an unloaded creature. Creatures
that books/ code names directly (the cutscene owners: Circe, MamaRoc, WolfMan, ...) and the
multi-phase survival bosses never move. Deterministic: a given (seed, options) always yields
the same ops.

level = the 0-10 shuffle scale (see _REACH_CH). treasures = shuffle boss awards within each
book, as composable repoint_global transforms. Bosses + the Book 1 tutorial stay fixed by default.
"""

import functools
import random
import argparse
import os
import re

from bwakit.bytecode import luc_file as T
from bwakit.game import encounters as E
from bwakit.game.power_table import POWER_TABLE

# Shuffled books per game. BA2's Book 0 is one scripted fight (Stuffy), so it never takes part.
_BOOKS = {"ba1": (1, 2, 3), "ba2": (4, 5, 6)}
_TUTORIAL = (1, 1)  # (book, chapter) of BA1's first lesson: shuffled only if that is skipped
# Multi-phase/survival bosses have bespoke scripting, and art only their own chapter loads;
# moving them desyncs it, so they stay put.
_SURVIVAL = {
    "Hydra", "SphinxPuzzle", "Codex",
    "Caterpillar", "MonkeyKing", "DanceBattle", "TheMachine",
}

# BA2's treasure screen wants two treasures and a companion; see _can_always_equip.
_COMPANIONS = {
    "MotherGoose", "CheshireCat", "MasterWong", "MonkeyKingCompanion", "Herbert", "Skeleskull",
}
# {upgrade: the treasure it replaces}. An upgrade that comes first replaces nothing, and both
# treasures then sit in the same place on the treasure screen.
_UPGRADES = {
    "ArchOfApollo": "ArtemisBow", "AegisOfAthena": "PoseidonsShield",
    "TheseusBoots": "IcarusSandals", "HandOfHercules": "HephaestusHammer",
    "EndlessGemPouch": "JeweledKey", "RobeOfTheShiftingEye": "CloakOfShades",
    "MagicGenieLamp": "SphinxLantern", "TabletOfTheAges": "TomeOfTheAncients",
    "SilverCompass": "MagistratesMap", "FatesCoin": "WanderersCharm",
    "ImmortalWrappings": "GargantuanGirdle", "SlayerTalisman": "WolfbaneNecklace",
    "LookingGlass": "SingingHarp", "BookOfTheDead": "SuperSutra",
    "Enlightenment": "TaoOfLex", "UnpetrifiedWood": "MagicPen",
    "FarmersZodiac": "MacFarmersAlmanac", "FiniteEngine": "BovineBoosters",
    "IronRod": "GumdropNecklace", "MonkeyPaw": "TigerTooth", "Sumoflange": "CelestialKey",
    "TimeHelmet": "MadHat", "TinFoilHat": "EatMeDrinkMe",
    "ChampionCake": "Breakfast",  # the prologue's, so always there first
}


def _books(src):
    from modkit.build import detect_game

    return _BOOKS[detect_game(src)]


# Sounds an enemy's animation plays by name, which its script never mentions.
_ANIMATION_SOUNDS = {
    "Thief9_10_11": ("SOUND_BOOK2_CH2_WARP",),
    "DreadPirateAlRobarts": ("SOUND_BOOK2_CH5_ATTACK6",),
    "Skeletrox": ("SOUND_BOOK6_CH4_DRAGON_ROAR",),
}
# What `keep_bosses` may be besides True (stay) and False (trade places with other bosses):
# every boss but the survival ones joins the enemy pool, so anyone can end a chapter.
MIX = "mix"


# ---- enemy roster -------------------------------------------------------------------


def _book_slots(src, b):
    """Parse one book: (packs_chunk, books_chunk, packs_proto, books_proto, slots, pinned),
    slots = mutable rows [chapter, idx_in_chapter, is_boss, b_pc, b_kidx, p_pc, p_kidx,
    name, path] aligned 1:1 between books/ and packs/; pinned = names books/ code uses."""
    packs = T.parse_full("%s/scripts/packs/Book%d.luc" % (src, b))
    books = T.parse_full("%s/scripts/books/Book%d.luc" % (src, b))
    pproto, bproto, slots = E.book_slots(packs, books)
    return packs, books, pproto, bproto, slots, E.pinned_names(books, bproto, slots)


# ---- 0-10 shuffle scale --------------------------------------------------------------
# 0  = no shuffle
# 1  = within each chapter (strict)
# 2-5 = within each book, locality widening from ~2 chapters (2) to the whole book (5)
# 6-9 = across all books, locality widening from ~1.5 books (6) toward near-global (9)
# 10 = completely random (global)
# Higher = more random. Perturbed-key sort: key = index + Gaussian(sigma); sigma grows with level.
_REACH_CH = {
    2: 2.0,
    3: 4.0,
    4: 7.0,
    5: 12.0,
    6: 15.0,
    7: 25.0,
    8: 40.0,
    9: 70.0,
}  # sigma, in "chapters"


def _eligible(per_book, b, s, mix=False, chapter1=False):
    if s[7] in _SURVIVAL:
        return False
    if s[7] in per_book[b][5] and not mix:  # cutscene owners; see _mix_transforms
        return False
    if (b, s[0]) == _TUTORIAL and not chapter1:
        return False
    return True


def _shuffle_members(per_book, members, seed, level, scopekey, sigma):
    """Reassign creatures among `members` (list of (book, slot_index)) via a perturbed-key
    sort with the given sigma (sigma=None => a full random shuffle). Deterministic in seed."""
    n = len(members)
    if n < 2:
        return
    rng = random.Random("%s:enemies:L%s:%r" % (seed, level, scopekey))
    if sigma is None:
        order = list(range(n))
        rng.shuffle(order)
    else:
        order = sorted(range(n), key=lambda i: i + rng.gauss(0.0, sigma))
    creatures = [per_book[b][4][i][7] for (b, i) in members]
    for j, (b, i) in enumerate(members):
        per_book[b][4][i][7] = creatures[order[j]]


def _assign(src, seed, level, keep_bosses, chapter1=False):
    """Deterministic creature->slot assignment (no file writes). Returns
    (per_book, orig, name2path). `level` is the 0-10 shuffle scale (see _REACH_CH); shared by
    _roster_transforms and the HP/XP balancers so all three use the same permutation."""
    level = int(level)
    if not 0 <= level <= 10:
        raise ValueError("randomizer level must be 0-10, got %d" % level)
    books = _books(src)
    per_book = {b: _book_slots(src, b) for b in books}
    name2path = {s[7]: s[8] for b in books for s in per_book[b][4]}
    orig = {
        (b, i): per_book[b][4][i][7] for b in books for i in range(len(per_book[b][4]))
    }
    if level == 0:
        return per_book, orig, name2path
    mix = keep_bosses == MIX
    tag = ("mix",) if mix else ()  # its own seeds; the other modes keep theirs

    def chap_sigma(members, lvl):
        if lvl in (5, 10):
            return None  # 5 = full random within book, 10 = full random global
        chaps = len({per_book[b][4][i][0] for (b, i) in members}) or 1
        return _REACH_CH[lvl] * (
            len(members) / chaps
        )  # reach(chapters) * avg chapter size(slots)

    def members(boss, scope):
        return [
            (b, i)
            for b in scope
            for i, s in enumerate(per_book[b][4])
            if (mix or s[2] == boss) and _eligible(per_book, b, s, mix, chapter1)
        ]

    # --- non-boss enemies ---
    if level == 1:  # strict within-chapter
        groups = {}
        for b, i in members(False, books):
            groups.setdefault((b, per_book[b][4][i][0]), []).append((b, i))
        for key, mem in groups.items():
            _shuffle_members(per_book, mem, seed, level, tag + key, None)
    elif level <= 5:  # within each book, widening locality
        for b in books:
            mem = members(False, (b,))
            _shuffle_members(per_book, mem, seed, level, tag + ("book", b), chap_sigma(mem, level))
    else:  # across all books
        mem = members(False, books)
        _shuffle_members(per_book, mem, seed, level, tag + ("global",), chap_sigma(mem, level))

    # --- bosses: fixed by default, else shuffled among boss slots in the same scope ---
    if not keep_bosses:
        if level <= 5:
            for b in books:
                _shuffle_members(per_book, members(True, (b,)), seed, level, ("boss", b), None)
        else:
            _shuffle_members(per_book, members(True, books), seed, level, ("boss", "g"), None)
    return per_book, orig, name2path


# ---- power-ratio HP balancing -------------------------------------------------------
# level -> (exponent on power ratio, min, max factor)
_BALANCE = {1: (0.5, 0.5, 2.0), 2: (1.0, 0.34, 3.0), 3: (1.25, 0.25, 4.0)}


def _power(src, b, c, s):
    """Lex's expected damage multiplier at slot (book, chapter 1-10, stage 0-based). BA1's
    POWER_TABLE holds his attack-power BONUS in percent, so the multiplier is 1 + P/100; BA2
    has no measured table, so it uses the per-chapter leveling curve hp_scaling computes."""
    if b not in _BOOKS["ba1"]:
        return 1.0 + _ba2_power(src)[(b, c)] / 100.0
    row = POWER_TABLE[b - 1][c - 1]
    v = row[s] if s < len(row) else (row[-1] if row else 0.0)
    return 1.0 + float(v) / 100.0


@functools.lru_cache(maxsize=4)
def _ba2_power(src):
    from bwakit.mods.hp_scaling import _ba2_power_by_chapter

    return _ba2_power_by_chapter(src)[0]


def _moved(src, seed, level, keep_bosses, chapter1):
    """[(name, (book, chapter, stage) it now fights at, (book, chapter, stage) it came
    from, name that originally sat in its new slot)] for every creature that moved."""
    per_book, orig, name2path = _assign(src, seed, level, keep_bosses, chapter1)
    home = {}
    for b in per_book:
        for i, s in enumerate(per_book[b][4]):
            home[orig[(b, i)]] = (b, s[0], s[1])
    out, seen = [], set()
    for b in per_book:
        for i, s in enumerate(per_book[b][4]):
            nm = s[7]
            if nm != orig[(b, i)] and nm not in seen:
                seen.add(nm)
                out.append((nm, (b, s[0], s[1]), home[nm], orig[(b, i)]))
    return out, name2path


def _balance_transforms(src, seed, level, keep_bosses, chapter1, balance_level):
    """Rescale each MOVED creature's HP, and its armor if it has any, by the ratio of Lex's
    damage where it now sits vs. where it normally sits, shaped by the chosen difficulty.
    Uses the same permutation as the roster shuffle."""
    if balance_level not in _BALANCE:
        return []
    exp, lo, hi = _BALANCE[balance_level]
    moved, name2path = _moved(src, seed, level, keep_bosses, chapter1)
    ops = []
    for nm, now, came, _ in moved:
        factor = max(lo, min(hi, (_power(src, *now) / _power(src, *came)) ** exp))
        if abs(factor - 1.0) < 1e-3:
            continue
        rel = _resolve(src, "scripts/" + name2path[nm] + ".luc")
        ops.append({"file": rel, "op": "scale_health", "factor": round(factor, 4)})
        if any(E._s(v) == "XPDefenseBonus" for p in T.parse_full("%s/%s" % (src, rel)).protos for _, v in p.consts):
            ops += [
                {"op": "repoint_global", "file": rel, "from": "XPDefenseBonus", "to": nm + "Armor"},
                {"op": "append_script", "file": rel, "source": "Armor.lua",
                 "names": {"CLASS": nm, "FACTOR": "%.4f" % factor}},
            ]  # fmt: skip
    return ops


# ---- power-ratio XP balancing -------------------------------------------------------
# Anchor a moved creature's awarded XP to what its NEW slot normally gives (the XP of the
# creature that originally sat there), then nudge it up a little for a creature that's tougher
# than that slot expects / down for an easier one. Deliberately gentle. Mirrors _BALANCE.
_BALANCE_XP = {1: (0.15, 0.90, 1.15), 2: (0.30, 0.80, 1.30), 3: (0.50, 0.70, 1.50)}


def _base_mxp(src, name2path):
    """Each creature's base awarded XP (mXP), read from its own Init script."""
    out = {}
    for nm, path in name2path.items():
        try:
            chunk = T.parse_full("%s/%s" % (src, _resolve(src, "scripts/%s.luc" % path)))
        except OSError:
            continue
        p = chunk.protos[1] if len(chunk.protos) > 1 else chunk
        ki = {i for i, (t, v) in enumerate(p.consts) if E._s(v) == "mXP"}
        for w in p.code:
            if (w & 0x3F) == 9:  # SETTABLE A B C ; self.mXP = RK(C)
                B, C = (w >> 15) & 0x1FF, (w >> 6) & 0x1FF
                if B >= 250 and (B - 250) in ki and C >= 250:
                    cv = p.consts[C - 250][1]
                    if isinstance(cv, (int, float)) and not isinstance(cv, bool):
                        out[nm] = int(cv)
    return out


def _balance_xp_transforms(
    src, seed, level, keep_bosses, chapter1, balance_xp_level
):
    """Emit `set_xp` ops: set each MOVED creature's awarded XP to ~what its new slot normally
    gives, scaled by the power ratio between where it came from and where it now sits (a small
    buff for tougher-than-usual, a small nerf for easier). Same permutation as the shuffle."""
    if balance_xp_level not in _BALANCE_XP:
        return []
    exp, lo, hi = _BALANCE_XP[balance_xp_level]
    moved, name2path = _moved(src, seed, level, keep_bosses, chapter1)
    base = _base_mxp(src, name2path)
    ops = []
    for nm, now, came, was_here in moved:
        # XP this slot normally awards. The first fights give 0, and whoever moves there must
        # too; only Angry Ram works his out in the fight, to Lex's first point or nothing.
        expected = base.get(was_here, 1)
        factor = max(lo, min(hi, (_power(src, *came) / _power(src, *now)) ** exp))
        target = max(1, round(expected * factor)) if expected else 0
        if target == base.get(nm):
            continue
        rel = _resolve(src, "scripts/" + name2path[nm] + ".luc")
        ops.append({"file": rel, "op": "set_xp", "value": int(target)})
    return ops


def _arena_transforms(src, seed, level, keep_bosses, chapter1):
    """Give each moved boss its own health and XP back in the arena, which uses the same
    scripts. Goes before the balancing ops: it records the numbers they change."""
    moved, name2path = _moved(src, seed, level, keep_bosses, chapter1)
    arena = set()
    for b in _books(src):
        chunk = T.parse_full("%s/%s" % (src, _resolve(src, "scripts/packs/BossList%d.luc" % b)))
        arena |= {E._s(v) for p in chunk.protos for t, v in p.consts if t == "str"}
    ops = []
    for nm, *_ in moved:
        if nm in arena:
            rel = _resolve(src, "scripts/" + name2path[nm] + ".luc")
            ops += [
                {"op": "read_base_stats", "file": rel},
                {"op": "append_script", "file": rel, "source": "ArenaStats.lua",
                 "names": {"CLASS": nm}, "base_stats": True},
            ]  # fmt: skip
    return ops


# ---- sounds -------------------------------------------------------------------------
# A fight can only play the sounds its chapter loads (properties/Book{N}.xml) and the common
# ones, so a moved enemy's own sounds are listed again in its new chapter. An id can be
# declared only once, so the copy gets a new one, which the enemy's script then uses. The
# games do the same for their arena (SOUND_1_TM and so on).


def _chapter_sounds(src, b):
    """A book's resource list, and {chapter: {sound id: (folder, its <Sound> attributes)}}."""
    with open("%s/%s" % (src, _resolve(src, "properties/Book%d.xml" % b)), encoding="latin-1", newline="") as f:
        text = f.read()
    out = {}
    for group, body in re.findall(r'<Resources id="Book%dChapter(\d+)">(.*?)</Resources>' % b,
                                  re.sub(r"<!--.*?-->", "", text, flags=re.S), re.S | re.I):  # fmt: skip
        sounds, folder, prefix = out.setdefault(int(group), {}), "", ""
        for tag, attrs in re.findall(r"<(SetDefaults|Sound)\b([^>]*?)/?>", body):
            a = dict(re.findall(r'(\w+)\s*=\s*"([^"]*)"', attrs))
            if tag == "SetDefaults":
                folder, prefix = a.get("path", folder), a.get("idprefix", prefix)
            else:
                sounds[prefix + a.pop("id")] = folder, a
    return text, out


def _sound_transforms(src, seed, level, keep_bosses, chapter1):
    """Load each moved enemy's own sounds in the chapter it moved to."""
    moved, name2path = _moved(src, seed, level, keep_bosses, chapter1)
    lists = {b: _chapter_sounds(src, b) for b in _books(src)}
    ops, added, arena, animated = [], {}, {}, {}
    for nm, now, came, _ in moved:
        if now[:2] == came[:2]:
            continue
        home = lists[came[0]][1].get(came[1], {})
        rel = _resolve(src, "scripts/" + name2path[nm] + ".luc")
        chunk = T.parse_full("%s/%s" % (src, rel))
        used = {E._s(v) for p in (chunk, *chunk.protos) for t, v in p.consts if t == "str"}
        names, heard = {}, set(_ANIMATION_SOUNDS.get(nm, ()))
        for old in sorted((used | heard) & set(home)):
            names[old] = "SOUND_MOVED_%d_%d_%s" % (now[0], now[1], old[len("SOUND_"):])
            added.setdefault(now[:2], {})[names[old]] = home[old]
        if names:
            in_script = {old: new for old, new in names.items() if old in used}
            if in_script:
                ops.append({"op": "rename_consts", "file": rel, "names": in_script})
            animated.update({old: names[old] for old in heard & set(names)})
            arena.setdefault(came[0], {}).update({new: old for old, new in names.items()})
    for b, (text, _) in lists.items():
        for (_, chapter), sounds in sorted(x for x in added.items() if x[0][0] == b):
            lines = []
            for new, (folder, attrs) in sorted(sounds.items()):
                lines += ['\t\t<SetDefaults path="%s" idprefix="SOUND_"/>' % folder,
                          '\t\t<Sound id="%s" %s/>' % (new[len("SOUND_"):], " ".join('%s="%s"' % kv for kv in attrs.items()))]  # fmt: skip
            at = re.search(r'<Resources id="Book%dChapter%d">' % (b, chapter), text, re.I).end()
            at = text.index("</Resources>", at)
            text = text[:at] + "\r\n" + "\r\n".join(lines) + "\r\n\t" + text[at:]
        if text != lists[b][0]:
            rel = _resolve(src, "properties/Book%d.xml" % b)
            ops.append({"op": "replace_file", "file": rel, "data": text.encode("latin-1")})
    if animated:
        pairs = ", ".join('%s = "%s"' % kv for kv in sorted(animated.items()))
        ops.append({"op": "append_script", "file": _resolve(src, "scripts/PAMAnimator.luc"),
                    "source": "AnimationSounds.lua", "names": {"NAMES": pairs}})  # fmt: skip
    # The arena finds a boss's sounds by their old names.
    for b, names in sorted(arena.items()) if keep_bosses is not True else ():
        lines = "".join("gMovedSound(\"%s\", \"%s\");\n" % kv for kv in sorted(names.items()))
        ops.append({"op": "append_script", "file": _resolve(src, "scripts/packs/BossList%d.luc" % b),
                    "source": "ArenaSounds.lua", "names": {"NAMES": lines}})  # fmt: skip
    return ops


# ---- treasure awards ----------------------------------------------------------------


def _treasure_names(src):
    names = set()
    for b in _books(src):
        tp = E.treasure_proto(T.parse_full("%s/scripts/packs/Book%d.luc" % (src, b)))
        if tp:
            names.update(p.split("/")[-1] for _, _, p in E.treasure_slots(tp))
    return names


def _resolve(src, relpath):
    """Resolve `relpath` case-insensitively against `src`, returning the real (pak-case)
    relpath. packs/ preloader strings occasionally differ in case from the stored script
    file (e.g. 'PharoahofOld' vs 'PharoahOfOld.luc'); the engine is case-insensitive but
    extraction/repack on Linux is not, so the substitute must use the real case."""
    cur, real = src, []
    for part in relpath.split("/"):
        try:
            entries = os.listdir(cur)
        except OSError:
            real.append(part)
            cur = os.path.join(cur, part)
            continue
        match = next((e for e in entries if e.lower() == part.lower()), part)
        real.append(match)
        cur = os.path.join(cur, match)
    return "/".join(real)


def _can_always_equip(awards):
    """Whether BA2 can equip what it must after each award. Up to three treasures are all
    equipped, and there is room for one companion; from the fourth on the treasure screen
    wants a companion and two others."""
    for owned in ({"Breakfast"}, set()):  # with and without the prologue
        for new in awards:
            owned = owned - {_UPGRADES.get(new)} | {new}
            companions = len(owned & _COMPANIONS)
            if len(owned) <= 3 and companions > 1:
                return False
            if len(owned) > 3 and not (companions and len(owned) - companions >= 2):
                return False
    return True


@functools.lru_cache(maxsize=2)
def _boss_awards(src):
    """((book, chapter), boss script relpath, the treasure it gives) per chapter, in order."""
    tnames = _treasure_names(src)
    awards = []
    for b in _books(src):
        pchaps = E.chapter_slots(
            E.chapter_scripts_proto(
                T.parse_full("%s/scripts/packs/Book%d.luc" % (src, b))
            )
        )
        for ci, ch in enumerate(pchaps, start=1):
            rel = _resolve(src, "scripts/%s.luc" % ch[-1][2])  # boss creature script
            award = E.boss_treasure(T.parse_full("%s/%s" % (src, rel)), tnames)
            awards.append(((b, ci), rel, award))
    return awards


def _treasure_plan(src, seed):
    """{boss_script_relpath: (old_treasure, new_treasure)} for bosses whose award changed,
    shuffled across the whole game (every book's treasures load when the game starts), with a
    treasure always before its upgrade. The tutorial boss keeps its award (1.2's lesson names
    it)."""
    bosses = [
        (rel, award)
        for at, rel, award in _boss_awards(src)
        if at != _TUTORIAL
    ]
    rng = random.Random("%s:treasures" % seed)
    news = [o for _, o in bosses]
    while True:
        rng.shuffle(news)
        for up, base in _UPGRADES.items():
            if up in news and base in news and news.index(up) < news.index(base):
                i, j = news.index(up), news.index(base)
                news[i], news[j] = base, up
        if not _COMPANIONS & set(news) or _can_always_equip(news):
            break
    return {
        rel: (old, new)
        for (rel, old), new in zip(bosses, news)
        if old and new and new != old
    }


def _roster_transforms(src, seed, level, keep_bosses, chapter1):
    """The roster shuffle as composable ops: one repoint_roster per book for books/ (bare
    AddEnemy names) and one for packs/ (full preload paths, same slots). Each repoint
    carries the value it replaces, so a moved pc fails the build instead of editing a
    stranger."""
    per_book, orig, name2path = _assign(src, seed, level, keep_bosses, chapter1)
    ops = []
    for b in per_book:
        packs, books, pproto, bproto, slots, _ = per_book[b]
        brep, prep = [], []
        for i, s in enumerate(slots):
            nm = s[7]
            if nm != orig[(b, i)]:
                brep.append([s[3], s[4], nm, orig[(b, i)]])
                prep.append([s[5], s[6], name2path[nm], s[8]])
        for chunk, proto, rel, rep in (
            (books, bproto, "scripts/books/Book%d.luc" % b, brep),
            (packs, pproto, "scripts/packs/Book%d.luc" % b, prep),
        ):
            if rep:
                ops.append(
                    {
                        "op": "repoint_roster",
                        "file": _resolve(src, rel),
                        "proto_index": chunk.protos.index(proto),
                        "repoints": rep,
                    }
                )
    return ops


def _mix_transforms(src, seed, level, keep_bosses, chapter1, treasures):
    """What the games tie to a chapter's usual boss and not to its last place: the treasure
    and the art of the story cutscenes. (The boss intro and music go by place already.)"""
    per_book, orig, name2path = _assign(src, seed, level, keep_bosses, chapter1)
    tnames = _treasure_names(src)
    plan = _treasure_plan(src, seed) if treasures else {}
    awards, owners = [], []
    for b in per_book:
        for i, s in enumerate(per_book[b][4]):
            was = orig[(b, i)]
            if s[7] == was:
                continue
            key = "b%dc%d" % (b, s[0])
            if s[2]:
                rel = _resolve(src, "scripts/%s.luc" % name2path[was])
                award = E.boss_treasure(T.parse_full("%s/%s" % (src, rel)), tnames)
                award = plan.get(rel, (None, award))[1]
                if award:
                    awards.append("%s = :%s" % (key, award))
            if was in per_book[b][5] and was not in E.NOT_OWNERS:
                owners.append('%s = "%s"' % (key, name2path[was]))
    ops = [{"op": "append_script", "file": _resolve(src, "scripts/BattleEngine.luc"),
            "source": "BossTreasures.lua", "names": {"TREASURES": ", ".join(awards)}}]  # fmt: skip
    if owners:
        ops.append({"op": "append_script", "file": _resolve(src, "scripts/books/Book.luc"),
                    "source": "Cutscenes.lua", "names": {"OWNERS": ", ".join(owners)}})  # fmt: skip
    return ops


def gen_transforms(
    src,
    *,
    seed="0",
    treasures=False,
    balance_hp=0,
    balance_xp=0,
    level=2,
    keep_bosses=True,
    mix_bosses=False,
    enemies=True,
    mods=(),
    **_,
):
    """Composable transforms (applied in the build's compose pass, so they stack with other
    mods): roster shuffle + optional treasure shuffle + optional HP/XP balancing, all from one
    deterministic permutation. `mods`: the ids in this build. BA1's chapter 1 takes part if
    its lesson is skipped."""
    args = (src, seed, int(level), MIX if mix_bosses else bool(keep_bosses), "skip_intro_tutorial" in mods)
    ops = []
    if enemies:
        ops += _roster_transforms(*args)
        ops += _sound_transforms(*args)
        if mix_bosses and int(level):
            ops += _mix_transforms(*args, treasures)
    if treasures:
        ops += [
            {"op": "repoint_global", "file": rel, "from": old, "to": new}
            for rel, (old, new) in sorted(_treasure_plan(src, seed).items())
        ]
        if _books(src) == _BOOKS["ba2"]:
            ops += [
                {"op": "append_script", "file": _resolve(src, rel), "source": source}
                for rel, source in (
                    ("scripts/BattleEngine.luc", "NewCompanion.lua"),
                    ("scripts/books/Book.luc", "CompanionArrives.lua"),
                    ("scripts/BookManager.luc", "CompanionWaits.lua"),
                )
            ]
    if enemies and (balance_hp or balance_xp):
        ops += _arena_transforms(*args)
    if enemies and balance_hp:
        ops += _balance_transforms(*args, int(balance_hp))
    if enemies and balance_xp:
        ops += _balance_xp_transforms(*args, int(balance_xp))
    return ops


# ---- entry point --------------------------------------------------------------------


def cli(args):
    ap = argparse.ArgumentParser(prog="bwa mod randomizer")
    ap.add_argument(
        "--src", required=True, help="extracted pak root (contains scripts/)"
    )
    ap.add_argument("--base", required=True, help="clean main.pak to repack onto")
    ap.add_argument("-o", "--out", required=True, help="output pak")
    ap.add_argument("--seed", default="1", help="randomizer seed (any text or number)")
    ap.add_argument(
        "--level",
        type=int,
        default=2,
        choices=tuple(range(11)),
        help="0-10 shuffle scale: 0=off, 1=within chapter, 2-5=within book (widening), 6-10=across books (10=fully random)",
    )
    ap.add_argument(
        "--no-enemies", action="store_true", help="don't shuffle enemy order"
    )
    ap.add_argument(
        "--treasures", action="store_true", help="also shuffle treasure awards"
    )
    ap.add_argument(
        "--randomize-bosses",
        action="store_true",
        help="also shuffle each chapter's boss slot (cutscene bosses stay put)",
    )
    ap.add_argument(
        "--mix-bosses",
        action="store_true",
        help="put bosses in the enemy pool, so any enemy can be anywhere (the survival fights stay put)",
    )
    ap.add_argument(
        "--balance-hp",
        type=int,
        default=0,
        choices=(0, 1, 2, 3),
        help="rescale moved-enemy HP by Lex's power ratio: 0=off,1=gentle,2=match,3=harsh",
    )
    ap.add_argument(
        "--balance-xp",
        type=int,
        default=0,
        choices=(0, 1, 2, 3),
        help="rescale moved-enemy XP toward the slot's expected value: 0=off,1=gentle,2=match,3=harsh",
    )
    a = ap.parse_args(args)
    from modkit.build import build_ops

    ops = gen_transforms(
        a.src,
        seed=a.seed,
        treasures=a.treasures,
        balance_hp=a.balance_hp,
        balance_xp=a.balance_xp,
        level=a.level,
        keep_bosses=not a.randomize_bosses,
        mix_bosses=a.mix_bosses,
        enemies=not a.no_enemies,
    )
    r = build_ops(a.base, a.src, ops, a.out, owner="randomizer")
    print({"seed": a.seed, "level": a.level, "transforms": len(ops), "files": len(r["files"]), "out": a.out})
