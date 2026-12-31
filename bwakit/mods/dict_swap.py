"""Dictionary swap, as a builder.

Front-codes a plain word list into the data/compressed.txt the engine loads at startup. Pass
your own file via `wordlist` (one word per line) to play with any dictionary you like; leave it
empty for the bundled default (bwakit/game/data/words.txt, ~300k words). The encoder uppercases,
keeps A-Z only, dedups, sorts, and applies the game's 3..16 length gate, so the output is always
loadable. BA1 and BA2 use the same format/path.
"""

import os
import codecs
import argparse

from bwakit.game import bwa_dictionary as D

_DEFAULT_WORDS = os.path.normpath(
    os.path.join(os.path.dirname(__file__), "..", "game", "data", "words.txt")
)
# Words the story can't go on without: the game only accepts dictionary words, so a list
# without these leaves a softlock. BA1: the 1.1 tutorial makes you spell PLAY, and the
# Sphinx (2.4) only dies to its riddle answers.
REQUIRED = {"ba1": ("PLAY", "SKY", "WALL", "FIST", "TRUTH", "WATER")}


def resolve_wordlist(wordlist):
    """The user's path (quotes, ~ and env vars tolerated), or the bundled default when
    blank. A path that doesn't exist is an error, not a silent fallback."""
    w = str(wordlist).strip() if wordlist else ""
    while len(w) >= 2 and w[0] == w[-1] and w[0] in ("'", '"'):
        w = w[1:-1].strip()
    if w:
        w = os.path.expandvars(os.path.expanduser(w))
        if not os.path.isfile(w):
            raise FileNotFoundError("word list not found: %s" % w)
        return w
    if not os.path.exists(_DEFAULT_WORDS):
        raise FileNotFoundError(
            "The bundled default word list is missing from this build (%s). This build "
            "didn't include bwakit's data files -- rebuild the exe, or supply your own "
            "word list path in the wordlist option." % _DEFAULT_WORDS
        )
    return _DEFAULT_WORDS


def read_words(path):
    """Words from a text file in UTF-8 or UTF-16 (BOM-detected, as Notepad saves them)."""
    raw = open(path, "rb").read()
    if raw.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        text = raw.decode("utf-16")
    else:
        text = raw.decode("utf-8-sig", errors="replace")
    return text.split()


def gen_transforms(src, *, wordlist="", gate=True, game="ba1", **_):
    """One replace_file op carrying the encoded dictionary."""
    path = resolve_wordlist(wordlist)
    words = read_words(path)
    have = {w.upper() for w in words}
    added = [w for w in REQUIRED.get(game, ()) if w not in have]
    blob, kept = D.encode_compressed(words + added, gate=gate)
    if len(kept) <= len(added):
        raise ValueError(
            "no usable words in %s (the game takes 3-16 letters, A-Z only)" % path
        )
    note = "%s words from %s" % (len(kept) - len(added), os.path.basename(path))
    if added:
        note += "; added %s so the story can be finished" % ", ".join(added)
    return [{"op": "replace_file", "file": "data/compressed.txt", "data": blob, "note": note}]


def cli(args):
    ap = argparse.ArgumentParser(prog="bwa mod dict-swap")
    ap.add_argument(
        "--wordlist",
        default=None,
        help="plain-text word list (one word per line); omit for the bundled ~300k default",
    )
    ap.add_argument("--src", required=True, help="extracted pak root")
    ap.add_argument(
        "--base",
        required=True,
        help="pak to repack onto (clean, or another mod's output)",
    )
    ap.add_argument("-o", "--out", required=True)
    ap.add_argument(
        "--no-gate", action="store_true", help="skip the engine's 3..16 length gate"
    )
    ap.add_argument("--game", choices=("ba1", "ba2"), default="ba1")
    a = ap.parse_args(args)
    from modkit.build import build_ops

    ops = gen_transforms(a.src, wordlist=a.wordlist, gate=not a.no_gate, game=a.game)
    build_ops(a.base, a.src, ops, a.out, game=a.game, owner="dict-swap")
    print(ops[0]["note"], "->", a.out)
