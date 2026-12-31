"""Read, compare and edit Bookworm Adventures save files (.bwa), both games.

  bwa save show  SAVE                       position, health, rack, potions, treasures
  bwa save dump  SAVE [PATH] [--short]      every value, as path = value
  bwa save diff  A B                        values that differ
  bwa save set   SAVE PATH=VALUE... [-o OUT]     e.g. Health=20 Treasures.0.mEnabled=true
  bwa save export SAVE -o FILE.toml         an editable summary
  bwa save import SAVE FILE.toml [-o OUT]   put the edited summary back

`set` and `import` change SAVE itself unless -o is given; the original stays as SAVE.bak. Quit
the game first: it writes the save when it closes.

A save is a Lua table. Each record is a name, a u32 type and a value, one after another to the
end of the file:

  0 int     u32                            3 string  u16 length, text
  1 float   u16 length, "%f" text          4 table   the entries below
  2 bool    u8                             5 nil     nothing

A table entry is: u8 1 if another entry follows, u8 key type (0 int, 1 string), the key, then
type and value as above. An empty table is written as {[1] = nil}.
"""

import argparse
import copy
import os
import re
import shutil
import struct


class Float(str):
    """A float as the save holds it: decimal text."""


EMPTY = {1: None}


def parse(data):
    """The save's bytes as a dict: int, Float, bool, str, dict or None values."""
    off = 0

    def num(fmt):
        nonlocal off
        v = struct.unpack_from(fmt, data, off)[0]
        off += struct.calcsize(fmt)
        return v

    def text():
        nonlocal off
        n = num("<H")
        s = data[off : off + n]
        if len(s) != n:
            raise ValueError("truncated text at offset %d" % off)
        off += n
        return s.decode("latin-1")

    def value():
        t = num("<I")
        if t == 0:
            return num("<i")
        if t == 1:
            return Float(text())
        if t == 2:
            return bool(num("<B"))
        if t == 3:
            return text()
        if t == 5:
            return None
        if t != 4:
            raise ValueError("unknown value type %d at offset %d" % (t, off - 4))
        out, more = {}, True
        while more:
            more = num("<B")
            key = text() if num("<B") else num("<i")
            out[key] = value()
        return out

    save = {}
    try:
        while off < len(data):
            name = text()
            save[name] = value()
    except struct.error:
        raise ValueError("truncated save") from None
    return save


def dump(save):
    """A parsed save back to bytes; an unedited one comes back identical."""
    out = bytearray()

    def text(s):
        b = s.encode("latin-1")
        out.extend(struct.pack("<H", len(b)) + b)

    def value(v):
        if v is None:
            out.extend(struct.pack("<I", 5))
        elif isinstance(v, bool):
            out.extend(struct.pack("<IB", 2, v))
        elif isinstance(v, int):
            out.extend(struct.pack("<Ii", 0, v))
        elif isinstance(v, str):
            out.extend(struct.pack("<I", 1 if isinstance(v, Float) else 3))
            text(v)
        else:
            v = v or EMPTY
            out.extend(struct.pack("<I", 4))
            for i, (k, x) in enumerate(v.items()):
                out.extend((i < len(v) - 1, isinstance(k, str)))
                text(k) if isinstance(k, str) else out.extend(struct.pack("<i", k))
                value(x)

    for name, v in save.items():
        text(name)
        value(v)
    return bytes(out)


def load(path):
    with open(path, "rb") as f:
        return parse(f.read())


def store(save, path):
    """Write a save; the first time it replaces a file, that file is kept as PATH.bak."""
    data = dump(save)
    if parse(data) != save:
        raise ValueError("the edited save doesn't read back the same")
    if os.path.exists(path) and not os.path.exists(path + ".bak"):
        shutil.copy2(path, path + ".bak")
    with open(path, "wb") as f:
        f.write(data)


# ---- rack, potions, treasures --------------------------------------------------------------

GEMS = ("amethyst", "emerald", "garnet", "sapphire", "ruby", "crystal", "diamond")
POTIONS = {"health": "HealthItem", "purify": "PurifyItem", "powerup": "AttackItem"}


def _items(save, key):
    return [v for v in (save.get(key) or {}).values() if v is not None]


def rack(save):
    """(letters, gems): the 16 tiles from the top left, or ([], []) outside a fight."""
    tiles = [t for row in _items(save, "GridState") for t in row.values() if t]
    gems = []
    for t in tiles:
        names = [a["mClassName"][:-4].lower() for a in _items(t, "mAttributes")]
        gems.append(names[0] if names else "none")
    return [t["mLetter"] for t in tiles], gems


def set_rack(save, letters, gems=None):
    """Replace all 16 tiles. Without `gems` the new tiles are plain."""
    letters, gems = list(letters), list(gems or ["none"] * 16)
    if len(letters) != 16 or len(gems) != 16:
        raise ValueError("a rack needs 16 letters and 16 gems")
    if not all(len(c) == 1 and "A" <= c.upper() <= "Z" for c in letters):
        raise ValueError("rack letters must be A to Z")
    if set(gems) - {"none", *GEMS}:
        raise ValueError("gems are: none, " + ", ".join(GEMS))
    grid = {}
    for i, (c, g) in enumerate(zip(letters, gems)):
        tile = {"mLetter": c.upper()}
        if g != "none":
            tile["mAttributes"] = {0: {"mClassName": g.capitalize() + "Tile"}}
        grid.setdefault(i // 4, {})[i % 4] = tile
    save["GridState"] = grid


def potions(save):
    have = [p["mClassName"] for p in _items(save, "Items")]
    return {k: have.count(c) for k, c in POTIONS.items()}


def set_potions(save, kind, n):
    """Have `n` potions of a kind. New ones are copies, so the save must hold one already."""
    items, cls = _items(save, "Items"), POTIONS[kind]
    mine = [p for p in items if p["mClassName"] == cls]
    if n > len(mine) and not mine:
        raise ValueError("the save has no %s potion to copy" % kind)
    keep = [p for p in items if p["mClassName"] != cls] + mine[: max(n, 0)]
    keep += [copy.deepcopy(mine[0]) for _ in range(n - len(mine))]
    save["Items"] = dict(enumerate(keep)) or dict(EMPTY)


def treasures(save):
    return {t["mScript"]: t["mEnabled"] for t in _items(save, "Treasures")}


def set_treasures(save, want):
    """Hold exactly the treasures in {script name: equipped}."""
    old = {t["mScript"]: t for t in _items(save, "Treasures")}
    new = [dict(old.get(n, {"mScript": n}), mEnabled=bool(on)) for n, on in want.items()]
    save["Treasures"] = dict(enumerate(new)) or dict(EMPTY)


# ---- paths ---------------------------------------------------------------------------------


def flatten(v, path="", short=False):
    """Yield (path, value) for every value that isn't a table."""
    if not isinstance(v, dict):
        yield path, v
        return
    for k, x in v.items():
        if not (short and k == "mPAM"):  # animation state, most of a big save
            yield from flatten(x, "%s.%s" % (path, k) if path else str(k), short)


def lookup(save, path):
    """(table, key) for a dotted path such as Treasures.0.mEnabled."""
    table, keys = save, path.split(".")
    for i, k in enumerate(keys):
        if isinstance(table, dict) and k not in table and k.lstrip("-").isdigit():
            k = int(k)
        if not isinstance(table, dict) or k not in table:
            raise ValueError("no %s in this save" % ".".join(keys[: i + 1]))
        if i == len(keys) - 1:
            return table, k
        table = table[k]


def _like(old, new, name):
    """`new` (command-line text or a TOML value) in the type `old` has."""
    try:
        if isinstance(old, bool):
            return {"true": True, "1": True, "false": False, "0": False}[str(new).lower()]
        if isinstance(old, int):
            n = int(str(new))
            struct.pack("<i", n)
            return n
        if isinstance(old, Float):
            return Float("%f" % float(new))
        if isinstance(old, str):
            return str(new)
    except (KeyError, ValueError, struct.error):
        pass
    raise ValueError("%s can't be set to %r (it holds %r)" % (name, new, old))


# ---- summary file --------------------------------------------------------------------------


def _q(s):
    return '"%s"' % s.replace("\\", "\\\\").replace('"', '\\"')


def to_toml(save):
    def lit(v):
        if isinstance(v, bool):
            return "true" if v else "false"
        return v if isinstance(v, Float) else _q(v) if isinstance(v, str) else str(v)

    def key(k):
        return k if re.fullmatch(r"[A-Za-z0-9_-]+", k) else _q(k)

    letters, gems = rack(save)
    out = ["# Edit, then: bwa save import SAVE THIS_FILE", "# Books, chapters and stages count from 1."]
    if letters:
        out += ["", "[rack]", "letters = " + _q("".join(letters)),
                "# none, " + ", ".join(GEMS),
                "gems = [%s]" % ", ".join(map(_q, gems))]  # fmt: skip
    out += ["", "[potions]"] + ["%s = %d" % kv for kv in potions(save).items()]
    out += ["", "# true = equipped, up to three. Add or remove lines to add or remove treasures.", "[treasures]"]
    out += ["%s = %s" % (key(n), lit(on)) for n, on in treasures(save).items()]
    out += ["", "[fields]"]
    out += ["%s = %s" % (key(k), lit(v)) for k, v in save.items() if v is not None and not isinstance(v, dict)]
    return "\n".join(out) + "\n"


def from_toml(save, text):
    """Apply an edited summary to `save`. Parts it leaves out, or doesn't change, stay as is."""
    import tomllib  # Python 3.11+

    doc = tomllib.loads(text)
    if set(doc) - {"rack", "potions", "treasures", "fields"}:
        raise ValueError("unknown section: " + ", ".join(sorted(set(doc) - {"rack", "potions", "treasures", "fields"})))
    if "rack" in doc:
        letters, gems = rack(save)
        new = list(doc["rack"].get("letters", letters)), doc["rack"].get("gems", gems)
        if new != (letters, gems):
            set_rack(save, *new)
    for kind, n in doc.get("potions", {}).items():
        if kind not in POTIONS:
            raise ValueError("potions are: " + ", ".join(POTIONS))
        if n != potions(save)[kind]:
            set_potions(save, kind, n)
    if "treasures" in doc and doc["treasures"] != treasures(save):
        set_treasures(save, doc["treasures"])
    for name, v in doc.get("fields", {}).items():
        if name not in save or isinstance(save[name], dict):
            raise ValueError("no field %s in this save" % name)
        save[name] = _like(save[name], v, name)


def summary(save):
    g = lambda *ks: ".".join(str(save.get(k, "?")) for k in ks)  # noqa: E731
    letters, gems = rack(save)
    out = [
        "At:        %s (book.chapter.stage)" % g("CurrentBook", "CurrentChapter", "CurrentStage"),
        "Farthest:  %s" % g("FarthestBook", "FarthestChapter", "FarthestStage"),
        "Health:    %s of %s" % (save.get("Health", "?"), save.get("MaxHealth", "?")),
        "Level:     %s" % save.get("XPLevel", "?"),
        "Total:     %s kills, %s words, %s letters"
        % tuple(save.get(k, "?") for k in ("TotalKills", "TotalWordsSpelled", "TotalLettersSpelled")),
        "Potions:   " + ", ".join("%d %s" % (n, k) for k, n in potions(save).items()),
        "Treasures: " + (", ".join(n + (" (equipped)" if on else "") for n, on in treasures(save).items()) or "none"),
        "Rack:      " + ("".join(letters) or "none"),
    ]
    found = ["%s %s" % (c, g) for c, g in zip(letters, gems) if g != "none"]
    if found:
        out.append("Gems:      " + ", ".join(found))
    return "\n".join(out)


def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="bwa save", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = {c: sub.add_parser(c) for c in ("show", "dump", "diff", "set", "export", "import")}
    for q in p.values():
        q.add_argument("save")
    p["dump"].add_argument("path", nargs="?")
    p["dump"].add_argument("--short", action="store_true", help="leave out animation state")
    p["diff"].add_argument("other")
    p["set"].add_argument("changes", nargs="+", metavar="PATH=VALUE")
    p["import"].add_argument("toml")
    for c in ("set", "import"):
        p[c].add_argument("-o", "--out", help="write here instead of changing the save")
    p["export"].add_argument("-o", "--out", required=True)
    a = ap.parse_args(argv)
    try:
        save = load(a.save)
        if a.cmd == "show":
            print(summary(save))
        elif a.cmd == "dump":
            part = save
            if a.path:
                table, k = lookup(save, a.path)
                part = table[k]
            for path, v in flatten(part, a.path or "", a.short):
                print("%s = %s" % (path, v if isinstance(v, Float) else repr(v)))
        elif a.cmd == "diff":
            x, y = dict(flatten(save)), dict(flatten(load(a.other)))
            for k in [*x, *(k for k in y if k not in x)]:
                if k not in x or k not in y or x[k] != y[k]:
                    print("%s: %s -> %s" % (k, x.get(k, "(absent)"), y.get(k, "(absent)")))
        elif a.cmd == "export":
            with open(a.out, "w", encoding="utf-8") as f:
                f.write(to_toml(save))
            print("wrote", a.out)
        else:
            if a.cmd == "set":
                for c in a.changes:
                    path, eq, v = c.partition("=")
                    if not eq:
                        raise ValueError("%s: write PATH=VALUE" % c)
                    table, k = lookup(save, path)
                    table[k] = _like(table[k], v, path)
            else:
                with open(a.toml, encoding="utf-8") as f:
                    from_toml(save, f.read())
            store(save, a.out or a.save)
            print("wrote", a.out or a.save)
    except (OSError, ValueError) as e:
        ap.exit(1, "bwa save: %s\n" % e)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
