"""Replace enemies at chapter slots (the enemy-swap mod), built on bwakit.game.encounters.

A swap is (book, chapter, slot, creature_path), all 1-based. For example
(1, 1, 4, "creatures/Book2/Djinn") puts the Book-2 Djinn into Book 1, Chapter 1, slot 4 -
bringing its attacks, HP, and animations. The fight roster (books/) and the preload list
(packs/) are both repointed, slot for slot; the build refuses to move a creature that the
chapter's cutscene code names. Exotic cross-book swaps can still hit missing per-chapter
resources (PAM/dialog), so playtest swaps as usual."""

import argparse

from bwakit.game import encounters


def gen_ops(src, swaps):
    """swaps = [(book, chapter, slot, path), ...] 1-based -> composable ops."""
    by_book = {}
    for b, c, s, new in swaps:
        by_book.setdefault(int(b), {})[(int(c), int(s))] = new
    return [op for b, ch in sorted(by_book.items()) for op in encounters.roster_ops(src, b, ch)]


def _parse_spec(spec):
    loc, _, path = spec.partition("=")
    b, c, s = loc.split(":")
    return (int(b), int(c), int(s), path)


def cli(args):
    ap = argparse.ArgumentParser(prog="bwa mod enemy-swap")
    ap.add_argument(
        "--src", required=True, help="extracted pak root (contains scripts/packs/)"
    )
    ap.add_argument(
        "--list",
        type=int,
        metavar="BOOK",
        help="print Book<BOOK>'s roster with slot indices and exit",
    )
    ap.add_argument(
        "--base", help="clean main.pak to repack onto (required unless --list)"
    )
    ap.add_argument("-o", "--out", help="output pak (required unless --list)")
    ap.add_argument(
        "swaps",
        nargs="*",
        metavar="SWAP",
        help="book:chapter:slot=creature_path, e.g. 1:1:4=creatures/Book2/Djinn",
    )
    a = ap.parse_args(args)
    if a.list:
        for ci, ch in enumerate(
            encounters.read_roster(f"{a.src}/scripts/packs/Book{a.list}.luc"), 1
        ):
            print(f"Book {a.list} Chapter {ci}:")
            for si, path in enumerate(ch, 1):
                print(
                    f"  {a.list}:{ci}:{si}  {path}"
                    + ("   <- boss" if si == len(ch) else "")
                )
        return
    if not (a.base and a.out and a.swaps):
        ap.error("--base, -o, and at least one SWAP are required unless --list")
    from modkit.build import build_ops

    swaps = [_parse_spec(s) for s in a.swaps]
    build_ops(a.base, a.src, gen_ops(a.src, swaps), a.out, owner="enemy-swap")
    print({"swaps": len(swaps), "out": a.out})
