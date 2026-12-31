"""bwa <command> -- thin dispatcher over the modding kit.

  bwa unpack <pak> <outdir>                 extract a .pak
  bwa repack <orig> <moddir> <out>          repack a moddir onto a base pak
  bwa mod <name> [opts...]                  run one mod builder (see bwakit.mods.<name>)
  bwa build --base B --src S -o OUT MOD...  compose catalog mods (mods/<id>) in one pass
  bwa decompile <pak|dir|.luc> -o OUT       PopCap Lua bytecode to source (docs/POPLUA.md)
  bwa compile <dir|.lua> -o OUT             source back to bytecode
  bwa save show|dump|diff|set|export|import read and edit save files (bwa save -h)

A build MOD spec is `id[:k=v,k=v]`, e.g.  randomizer:seed=42,level=3  dictionary_swap:wordlist=w.txt
(options are the mod's param_spec keys; `bwa-mod mods` lists them). The mods compose exactly as
the Mod Builder composes them: one stage, checked, one repack.
"""

import argparse
import sys


def main(argv=None):
    argv = argv if argv is not None else sys.argv[1:]
    p = argparse.ArgumentParser(prog="bwa")
    sub = p.add_subparsers(dest="cmd", required=True)
    sp = sub.add_parser("unpack")
    sp.add_argument("pak")
    sp.add_argument("outdir")
    rp = sub.add_parser("repack")
    rp.add_argument("orig")
    rp.add_argument("moddir")
    rp.add_argument("out")
    mp = sub.add_parser("mod")
    mp.add_argument("name")
    mp.add_argument("rest", nargs=argparse.REMAINDER)
    bp = sub.add_parser("build", help="compose catalog mods onto a base pak in one pass")
    bp.add_argument("--base", required=True, help="clean main.pak")
    bp.add_argument("--src", required=True, help="the base pak's extracted files")
    bp.add_argument("-o", "--out", required=True)
    bp.add_argument(
        "mods",
        nargs="+",
        metavar="MOD",
        help="mod spec id[:k=v,k=v], e.g. randomizer:seed=42 dictionary_swap:wordlist=w.txt",
    )
    dp = sub.add_parser("decompile", help="PopCap Lua bytecode -> source")
    dp.add_argument("input", help="a .luc file, a folder of them, or a main.pak")
    dp.add_argument("-o", "--out", required=True, help=".lua file, or folder")
    cp = sub.add_parser("compile", help="PopCap Lua source -> bytecode")
    cp.add_argument("input", help="a .lua file or a folder of them")
    cp.add_argument("-o", "--out", required=True, help=".luc file, or folder")
    cp.add_argument("--chunkname", help="name shown in the game's error messages")
    sub.add_parser("save", add_help=False)
    if argv[:1] == ["save"]:
        from bwakit.game import save

        return save.main(argv[1:])
    a = p.parse_args(argv)

    if a.cmd == "unpack":
        import runpy

        sys.argv = ["popcap_pak", a.pak, "--extract", a.outdir]
        runpy.run_module("bwakit.popcap_pak", run_name="__main__")
    elif a.cmd == "repack":
        from bwakit import popcap_pak_repack as R

        print(R.repack(a.orig, a.moddir, a.out))
    elif a.cmd == "mod":
        from importlib import import_module

        import_module(f"bwakit.mods.{a.name.replace('-', '_')}").cli(a.rest)
    elif a.cmd == "build":
        import os
        from modkit import build as MB

        cat = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "mods")
        alias = {"hp_scaling": "enemy_hp_scaling", "dict_swap": "dictionary_swap"}
        dirs, overrides = [], {}
        for spec in a.mods:
            name, _, optstr = spec.partition(":")
            mid = alias.get(name.replace("-", "_"), name.replace("-", "_"))
            if not os.path.isfile(os.path.join(cat, mid, "mod.json")):
                p.error("no mod %r in %s" % (name, cat))
            dirs.append(os.path.join(cat, mid))
            for kv in optstr.split(",") if optstr else []:
                k, _, v = kv.partition("=")
                if k.strip():
                    overrides.setdefault(mid, {})[k.strip()] = v.strip()
        game = MB.detect_game(a.src)
        r = MB.build(a.base, a.src, dirs, a.out, overrides=overrides,
                     game=game, log=print)
        print("built %s: %s (%d files)" % (a.out, " -> ".join(r["mods"]), len(r["files"])))
    elif a.cmd == "decompile":
        import tempfile

        from bwakit.poplua.__main__ import main as poplua

        if not a.input.lower().endswith(".pak"):
            return int(poplua(["decompile", a.input, "-o", a.out]))
        from bwakit import popcap_pak

        with tempfile.TemporaryDirectory() as tmp:
            popcap_pak.extract(a.input, tmp, only=".luc")
            return int(poplua(["decompile", tmp, "-o", a.out]))
    elif a.cmd == "compile":
        from bwakit.poplua.__main__ import main as poplua

        name = ["--chunkname", a.chunkname] if a.chunkname else []
        return int(poplua(["compile", a.input, "-o", a.out, *name]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
