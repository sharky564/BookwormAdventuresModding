"""python -m bwakit.poplua decompile|compile|verify

decompile  .luc file or folder -> PopCap-dialect .lua
compile    .lua file or folder -> .luc
verify     decompile and recompile every .luc in a folder; every byte must come back
"""

import argparse
import pathlib
import sys

from .compiler import compile_source
from .decompiler import DecompileError, decompile
from .lexer import PopLuaError
from .verify import verify_tree


def convert(src, out, old, new, fn):
    files = sorted(src.rglob("*" + old)) if src.is_dir() else [src]
    bad = 0
    for f in files:
        dst = out / f.relative_to(src).with_suffix(new) if src.is_dir() else out
        if dst.resolve() == f.resolve():
            sys.exit("refusing to overwrite the input: %s" % f)
        try:
            data = fn(f.read_bytes())
        except (DecompileError, PopLuaError, ValueError) as e:
            print("%s: %s" % (f, e), file=sys.stderr)
            bad += 1
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(data)
    print("%d converted, %d failed" % (len(files) - bad, bad))
    return bad


def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="python -m bwakit.poplua", description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )  # fmt: skip
    ap.add_argument("command", choices=["decompile", "compile", "verify"])
    ap.add_argument("input", type=pathlib.Path)
    ap.add_argument("-o", "--output", type=pathlib.Path)
    ap.add_argument("--chunkname", help="name shown in the game's error messages (compile)")
    a = ap.parse_args(argv)
    if not a.input.exists():
        ap.error("%s does not exist" % a.input)
    if a.command == "verify":
        result = verify_tree(a.input)
        bad = {f: why for f, why in result.items() if why}
        for f, why in bad.items():
            print("%s: %s" % (f, why))
        print("%d of %d files identical" % (len(result) - len(bad), len(result)))
        return bool(bad) or not result
    if not a.output:
        ap.error("-o is required")
    if a.command == "decompile":
        fn = lambda b: decompile(b).encode("latin-1")  # noqa: E731
        return bool(convert(a.input, a.output, ".luc", ".lua", fn))
    fn = lambda b: compile_source(b, a.chunkname)  # noqa: E731
    return bool(convert(a.input, a.output, ".lua", ".luc", fn))


if __name__ == "__main__":
    sys.exit(main())
