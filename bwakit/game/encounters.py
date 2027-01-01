"""Per-chapter enemy roster: read and edit the creature lists in packs/Book{N}.luc.

Each chapter is an ordered list of creature script paths (e.g. "creatures/Book1/Medusa");
the last entry is the chapter boss. Replacing an enemy means pointing a slot at a different
creature path, which swaps in that creature's attacks, HP, animations, and behavior. Built
on the same constant-repoint primitive as the stat mods (bwakit.bytecode.edit)."""

from bwakit.bytecode import luc_file as T
from bwakit.bytecode.edit import repoint_loadk

_NEWTABLE, _LOADK = 10, 1
_PREFIX = "creatures/"
_TREASURES = "treasures/"


def _s(v):
    if isinstance(v, bytes):
        return v.rstrip(b"\x00").decode("latin-1", "replace")
    return v.rstrip("\x00") if isinstance(v, str) else v


def _list_proto(chunk, prefix):
    """The proto whose constants hold the most `prefix` path strings."""

    def walk(p):
        yield p
        for s in p.protos:
            yield from walk(s)

    best = None
    for p in walk(chunk):
        n = sum(
            1 for c in p.consts if isinstance(c[1], (str, bytes)) and prefix in _s(c[1])
        )
        if n and (best is None or n > best[1]):
            best = (p, n)
    return best[0] if best else None


def chapter_scripts_proto(chunk):
    """The proto whose constants hold the per-chapter creature table (nested)."""
    return _list_proto(chunk, _PREFIX)


def treasure_proto(chunk):
    """The proto holding the per-chapter treasure-award list (a flat list)."""
    return _list_proto(chunk, _TREASURES)


def _slots(proto):
    """Per-chapter list of (pc, kidx, path) for each creature-loading LOADK, in order."""
    chapters, cur, seen_outer = [], None, False
    for pc, w in enumerate(proto.code):
        op = w & 0x3F
        if op == _NEWTABLE:
            if not seen_outer:
                seen_outer = True  # the outer container table
                continue
            cur = []
            chapters.append(cur)
        elif op == _LOADK and cur is not None:
            kidx = (w >> 6) & 0x3FFFF
            path = _s(proto.consts[kidx][1])
            if isinstance(path, str) and path.startswith(_PREFIX):
                cur.append((pc, kidx, path))
    return [ch for ch in chapters if ch]  # drop the trailing `local temp = {}` table


def read_roster(pack_luc):
    """Return chapters as lists of creature paths (chapter 1 == index 0)."""
    return [
        [p for _, _, p in ch]
        for ch in _slots(chapter_scripts_proto(T.parse_full(pack_luc)))
    ]


def repoint_path(proto, pc, kidx, new_path):
    """Repoint the LOADK at `pc` (loading const `kidx`) to `new_path`, preserving the
    original constant's str/bytes form and trailing NUL. Appends a fresh constant and
    repoints only this LOADK, so shared constants are never disturbed. Returns old path."""
    ctype, oldval = proto.consts[kidx]
    old = _s(oldval)
    if isinstance(oldval, bytes):
        newval = new_path.encode("latin-1") + b"\x00"
    else:
        newval = new_path + ("\x00" if str(oldval).endswith("\x00") else "")
    repoint_loadk(proto, pc, (ctype, newval))
    return old


def chapter_slots(proto):
    """Public view of the per-chapter creature slots: list of [(pc, kidx, path), ...]."""
    return _slots(proto)


def treasure_slots(proto):
    """Flat ordered list of (pc, kidx, path) for each treasure-loading LOADK."""
    out = []
    for pc, w in enumerate(proto.code):
        if (w & 0x3F) == _LOADK:
            kidx = (w >> 6) & 0x3FFFF
            path = _s(proto.consts[kidx][1])
            if isinstance(path, str) and path.startswith(_TREASURES):
                out.append((pc, kidx, path))
    return out


def set_slot(proto, chapter0, slot0, new_path):
    """Repoint the creature at 0-based (chapter, slot) to `new_path`. Returns the old path."""
    pc, kidx, old = _slots(proto)[chapter0][slot0]
    return repoint_path(proto, pc, kidx, new_path)


# --- books/Book{N}.luc : the actual fight roster -------------------------------------
# packs/Book{N}.luc only *preloads* creature scripts per chapter; the roster the engine
# actually fights is built by the AddEnemy("Name", ...) calls in books/Book{N}.luc, where
# each creature is a bare class NAME (not a "creatures/..." path) held as a string constant.
# These helpers find and repoint those name constants so the roster can be reordered.


def book_roster_proto(chunk, names):
    """The proto whose constants hold the most creature-name strings from `names`
    (the AddEnemy arguments live together in one proto of books/Book{N}.luc)."""

    def walk(p):
        yield p
        for s in p.protos:
            yield from walk(s)

    names = {n.lower() for n in names}  # BA2 fights "BookBurner" but preloads "Bookburner"
    best = None
    for p in walk(chunk):
        n = sum(
            1 for c in p.consts if isinstance(c[1], (str, bytes)) and _s(c[1]).lower() in names
        )
        if n and (best is None or n > best[1]):
            best = (p, n)
    return best[0] if best else None


def book_roster_slots(proto, names):
    """Ordered [(pc, kidx, chapter, name), ...] for each AddEnemy(chapter, "Name", ...)
    creature argument, in code order (== chapter-major roster order).

    An AddEnemy name is compiled as two consecutive constant loads -- LOADK <chapter int>
    then LOADK "Name" -- so a creature-name LOADK is a roster entry iff the LOADK right
    before it loads a small integer (the chapter). This excludes other creature-name uses
    such as AddCutScene("MaladinWave", "MysteriousAssassin", ...), where the preceding
    constant is a string, not the chapter number."""
    names = {n.lower() for n in names}
    out = []
    code = proto.code
    for pc in range(1, len(code)):
        w = code[pc]
        if (w & 0x3F) != _LOADK:
            continue
        kidx = (w >> 6) & 0x3FFFF
        name = _s(proto.consts[kidx][1])
        if not (isinstance(name, str) and name.lower() in names):
            continue
        pw = code[pc - 1]
        if (pw & 0x3F) != _LOADK:
            continue
        cval = proto.consts[(pw >> 6) & 0x3FFFF][1]
        if isinstance(cval, bool) or not isinstance(cval, (int, float)):
            continue
        if 1 <= cval <= 30 and float(cval).is_integer():
            out.append((pc, kidx, int(cval), name))
    return out


# --- treasure awards : creatures award a treasure via `mTreasure = <Class>:new()` -----
# The treasure class is loaded with a global-load op (PopCap has two: 5 and 42, GETGLOBAL
# and GETGLOBAL_MEM); both carry the global name in Bx. Swapping which class a boss loads
# changes which treasure it drops. Same append+repoint discipline, on the Bx constant.
_GLOBAL_OPS = (5, 42)


def _walk(p):
    yield p
    for s in p.protos:
        yield from _walk(s)


def boss_treasure(chunk, treasure_names):
    """The treasure class this script awards (first global-load whose name is in
    `treasure_names`), or None."""
    for p in _walk(chunk):
        for w in p.code:
            if (w & 0x3F) in _GLOBAL_OPS:
                nm = _s(p.consts[(w >> 6) & 0x3FFFF][1])
                if isinstance(nm, str) and nm in treasure_names:
                    return nm
    return None


def repoint_global(chunk, from_name, to_name):
    """Repoint every global-load of `from_name` to load `to_name`, preserving the
    constant's str/bytes form and trailing NUL. Returns the count repointed (handles the
    multi-phase bosses that load their treasure class in more than one method)."""
    from bwakit.bytecode.edit import repoint_getglobal

    n = 0
    for p in _walk(chunk):
        for pc, w in enumerate(p.code):
            if (w & 0x3F) not in _GLOBAL_OPS:
                continue
            kidx = (w >> 6) & 0x3FFFF
            ctype, oldval = p.consts[kidx]
            if _s(oldval) != from_name:
                continue
            if isinstance(oldval, bytes):
                newval = to_name.encode("latin-1") + (
                    b"\x00" if oldval.endswith(b"\x00") else b""
                )
            else:
                newval = to_name + ("\x00" if str(oldval).endswith("\x00") else "")
            repoint_getglobal(p, pc, (ctype, newval))
            n += 1
    return n


# --- the books/ <-> packs/ invariant -------------------------------------------------
# The engine fights books/' AddEnemy roster but loads scripts from packs/, by position from
# the stage it resumes at. So the two must agree slot by slot, and a creature that books/
# code names directly (a cutscene owner: Circe, MamaRoc, WolfMan...) must stay in its chapter.


def book_slots(packs, books):
    """Align one book's packs/ preload list with its books/ roster. Returns (pproto,
    bproto, rows), rows = [chapter, idx, is_boss, b_pc, b_kidx, p_pc, p_kidx, name, path].
    Raises ValueError where the two disagree."""
    pproto = chapter_scripts_proto(packs)
    pchaps = chapter_slots(pproto)
    names = {p.split("/")[-1] for ch in pchaps for _, _, p in ch}
    bproto = book_roster_proto(books, names)
    broster = book_roster_slots(bproto, names) if bproto else []
    flat = sum(len(ch) for ch in pchaps)
    if len(broster) != flat:
        raise ValueError(
            "books/ fights %d creatures but packs/ preloads %d" % (len(broster), flat)
        )
    rows, bi = [], 0
    for ci, pch in enumerate(pchaps, start=1):
        for j, (p_pc, p_kidx, path) in enumerate(pch):
            b_pc, b_kidx, bchap, bname = broster[bi]
            bi += 1
            if bname.lower() != path.split("/")[-1].lower() or bchap != ci:
                raise ValueError(
                    "chapter %d slot %d fights %s (books/ chapter %d) but preloads %s"
                    % (ci, j + 1, bname, bchap, path)
                )
            rows.append([ci, j, j == len(pch) - 1, b_pc, b_kidx, p_pc, p_kidx, bname, path])
    return pproto, bproto, rows


def pinned_names(books, bproto, rows):
    """Creatures that books/ code references by name outside the AddEnemy roster."""
    names = {r[7] for r in rows}
    roster = {r[3] for r in rows}
    out = set()
    for p in _walk(books):
        for pc, w in enumerate(p.code):
            op = w & 0x3F
            if p is bproto and pc in roster:
                continue
            if op in T.POPCAP_IABX:
                ks = [(w >> 6) & 0x3FFFF]
            else:
                ks = [f - 250 for f in ((w >> 15) & 0x1FF, (w >> 6) & 0x1FF) if f >= 250]
            for k in ks:
                if k < len(p.consts) and _s(p.consts[k][1]) in names:
                    out.add(_s(p.consts[k][1]))
    return out


# Pinned by name only: volume 2's "Cat" scene belongs to the Caterpillar, not to Cat.
NOT_OWNERS = {"Cat"}


def _loads_owner(chunk, book, chapter, path):
    """Whether Book.luc also loads `path` in that chapter (the randomizer's Cutscenes.lua)."""
    want = {"b%dc%d" % (book, chapter), path}
    return any(want <= {_s(v) for t, v in p.consts if t == "str"} for p in _walk(chunk))


def check_rosters(load, vanilla, books=(1, 2, 3)):
    """Raise ValueError unless every book's composed rosters keep the invariant above.
    load(rel) / vanilla(rel) parse a script from the composed / original files."""
    shared = None
    for b in books:
        rel_p, rel_b = "scripts/packs/Book%d.luc" % b, "scripts/books/Book%d.luc" % b
        vbooks = vanilla(rel_b)
        _, vbproto, vrows = book_slots(vanilla(rel_p), vbooks)
        home = {r[7]: r[0] for r in vrows}
        paths = {r[7]: r[8] for r in vrows}
        try:
            _, _, rows = book_slots(load(rel_p), load(rel_b))
        except ValueError as e:
            raise ValueError("Book %d: %s" % (b, e))
        fights = {(r[7], r[0]) for r in rows}
        for name in sorted(pinned_names(vbooks, vbproto, vrows)):
            if (name, home[name]) not in fights and name not in NOT_OWNERS:
                shared = shared or load("scripts/books/Book.luc")
                if _loads_owner(shared, b, home[name], paths[name]):
                    continue
                raise ValueError(
                    "Book %d: %s left chapter %d, but that chapter's cutscene code "
                    "names it -- the game would crash there" % (b, name, home[name])
                )


def roster_ops(src, book, changes):
    """repoint_roster ops putting creature paths into 1-based (chapter, slot)s of one book:
    books/ gets the bare class name, packs/ the path, slot for slot. `changes` maps
    (chapter, slot) -> path like "creatures/Book2/Djinn"."""
    packs = T.parse_full("%s/scripts/packs/Book%d.luc" % (src, book))
    books = T.parse_full("%s/scripts/books/Book%d.luc" % (src, book))
    pproto, bproto, rows = book_slots(packs, books)
    by = {(r[0], r[1] + 1): r for r in rows}
    brep, prep = [], []
    for (c, s), path in sorted(changes.items()):
        r = by.get((c, s))
        if r is None:
            raise ValueError("Book %d has no chapter %d slot %d" % (book, c, s))
        brep.append([r[3], r[4], path.split("/")[-1], r[7]])
        prep.append([r[5], r[6], path, r[8]])
    return [
        {"op": "repoint_roster", "file": "scripts/books/Book%d.luc" % book,
         "proto_index": books.protos.index(bproto), "repoints": brep},
        {"op": "repoint_roster", "file": "scripts/packs/Book%d.luc" % book,
         "proto_index": packs.protos.index(pproto), "repoints": prep},
    ]
