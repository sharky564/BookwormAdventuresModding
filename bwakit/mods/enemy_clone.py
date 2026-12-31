"""Give a specific enemy custom stats: clone its creature into a new self-contained class and
point a chapter slot at the clone.

A clone spec is `book:chapter:slot=source_creature,new_name[,hp]` (1-based book/chapter/slot).
source_creature is a creature path ("creatures/Book2/Dracula") or a bare name resolved under the
slot's book. The clone .luc is added as scripts/creatures/Book{book}/{new_name}.luc and the
slot (books/ roster and packs/ preload) is repointed to it. Example: 1:1:1=Cerberus,CerberusElite,40
puts a 40-HP Cerberus clone at Book 1, Chapter 1, slot 1. Cloning a boss also clones its
treasure award."""

import argparse

from bwakit.game import encounters, creatures


def gen_ops(src, clones):
    """clones = [(book, chapter, slot, source_creature, new_name, hp), ...] (1-based)."""
    ops, by_book = [], {}
    for book, chap, slot, source_creature, new_name, hp in clones:
        book = int(book)
        sc = (
            source_creature
            if "/" in source_creature
            else f"creatures/Book{book}/{source_creature}"
        )
        data = creatures.clone(
            f"{src}/scripts/{sc}.luc",
            new_name,
            hp=(None if hp is None else int(hp)),
        )
        path = f"creatures/Book{book}/{new_name}"
        ops.append({"op": "replace_file", "file": f"scripts/{path}.luc", "data": data,
                    "add": True, "note": f"{new_name}: clone of {sc}"})
        by_book.setdefault(book, {})[(int(chap), int(slot))] = path
    for b, ch in sorted(by_book.items()):
        ops += encounters.roster_ops(src, b, ch)
    return ops


def _parse_spec(spec):
    loc, _, rest = spec.partition("=")
    b, c, s = (int(x) for x in loc.split(":"))
    parts = rest.split(",")
    hp = int(parts[2]) if len(parts) > 2 and parts[2].strip() else None
    return (b, c, s, parts[0], parts[1], hp)


def cli(args):
    ap = argparse.ArgumentParser(prog="bwa mod enemy-clone")
    ap.add_argument("--src", required=True, help="extracted pak root")
    ap.add_argument("--base", required=True)
    ap.add_argument("-o", "--out", required=True)
    ap.add_argument(
        "clones",
        nargs="+",
        metavar="CLONE",
        help="book:chapter:slot=source_creature,new_name[,hp], e.g. 1:1:1=Cerberus,CerberusElite,40",
    )
    a = ap.parse_args(args)
    from modkit.build import build_ops

    ops = gen_ops(a.src, [_parse_spec(c) for c in a.clones])
    build_ops(a.base, a.src, ops, a.out, owner="enemy-clone")
    print({"clones": len(a.clones), "out": a.out})
