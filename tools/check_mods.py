#!/usr/bin/env python3
"""Lint the mod catalog; with --originals, also build every mod against real game files.

  python tools/check_mods.py                         # static checks (CI: no game files)
  python tools/check_mods.py --originals DIR
        # + stage each mod alone, then all of a game's mods together (minus declared
        #   conflicts), into a temp dir: every target resolves, every function/marker
        #   matches once, every expect holds, and the composed rosters pass the game checks.

Exits non-zero on the first kind of problem it finds, listing every instance.
"""

import argparse
import importlib
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from modkit import build as MB  # noqa: E402

GAMES = {"ba1", "ba2"}
# op -> fields it needs, besides "file" and "op"
OPS = {
    "append_bound_method": ("class", "method", "source"),
    "append_script": ("source",),
    "inject_self_call": ("method", "args", "ret"),
    "inject_global_call": ("global", "method", "args"),
    "inject_self_global_calls": ("calls",),
    "force_return_false": (),
    "patch_compare_const": ("opcode", "operand", "from", "to"),
    "patch_compare_all": ("opcode", "operand", "from", "to"),
    "repoint_global": ("from", "to"),
    "replace_file": ("source",),
    "scale_health": ("factor",),
    "set_xp": ("value",),
}
NEEDS_TARGET = {
    "inject_self_call",
    "inject_global_call",
    "inject_self_global_calls",
    "force_return_false",
    "patch_compare_const",
}


def static_problems(cat_dir):
    out, mods = [], []
    for d in sorted(os.listdir(cat_dir)):
        mdir = os.path.join(cat_dir, d)
        if not os.path.isfile(os.path.join(mdir, "mod.json")):
            continue
        try:
            m = MB.load_mod(mdir)
        except ValueError as e:
            out.append(str(e))
            continue
        mods.append(m)
        mid = m.get("id")
        if mid != d:
            out.append("%s: id %r doesn't match its folder" % (d, mid))
        for k in ("id", "name"):
            if not m.get(k):
                out.append("%s: missing %r" % (d, k))
        if not set(MB.mod_games(m)) <= GAMES:
            out.append("%s: unknown game in %s" % (d, MB.mod_games(m)))
        spec_keys = [p.get("key") for p in m.get("param_spec", [])]
        dup = set(spec_keys) & set(m.get("params", {}))
        if dup:
            out.append("%s: %s set in both params and param_spec (param_spec is the default)" % (d, sorted(dup)))
        try:
            MB.mod_params(m)
        except ValueError as e:
            out.append("%s: param_spec default: %s" % (d, e))
        if m.get("builder"):
            try:
                if not hasattr(importlib.import_module(m["builder"]), "gen_transforms"):
                    out.append("%s: builder %s has no gen_transforms" % (d, m["builder"]))
            except ImportError as e:
                out.append("%s: builder %s doesn't import: %s" % (d, m["builder"], e))
        for game in MB.mod_games(m):
            for i, t in enumerate(MB.mod_transforms(m, game)):
                where = "%s transform %d (%s)" % (d, i, t.get("op"))
                if t.get("op") not in OPS:
                    out.append("%s: unknown op" % where)
                    continue
                for f in ("file",) + OPS[t["op"]]:
                    if f not in t:
                        out.append("%s: missing %r" % (where, f))
                if t["op"] in NEEDS_TARGET and not (t.get("function") or t.get("markers")):
                    out.append("%s: needs a 'function' or 'markers' target" % where)
                if "source" in t and not os.path.isfile(os.path.join(mdir, t["source"])):
                    out.append("%s: source %s is missing" % (where, t["source"]))
        for r in m.get("requires", []) + m.get("conflicts", []):
            if not os.path.isfile(os.path.join(cat_dir, r, "mod.json")):
                out.append("%s: requires/conflicts names unknown mod %r" % (d, r))
    return out, mods


def deep_problems(mods, originals):
    game = MB.detect_game(originals)
    files = MB.GameFiles(originals)
    mine = [m for m in mods if game in MB.mod_games(m)]
    out = []

    def stage(sel):
        ordered = MB.resolve_order(sel, game)
        with tempfile.TemporaryDirectory() as tmp:
            owners = MB.stage_ops(MB.collect_ops(ordered, originals, game, files=files), files, tmp)
            MB.check_composed(tmp, files, game, owners)

    for m in mine:
        if m.get("requires"):
            continue  # staged with its requirements in the combined pass
        try:
            stage([m])
        except Exception as e:  # noqa: BLE001 - report every mod, not just the first
            out.append("%s alone: %s" % (m["id"], e))
    combo, ids = [], set()
    for m in sorted(mine, key=lambda m: (m.get("apply_order", 100), m["id"])):
        if not (set(m.get("conflicts", [])) & ids):
            combo.append(m)
            ids.add(m["id"])
    try:
        stage(combo)
    except Exception as e:  # noqa: BLE001
        out.append("all together (%s): %s" % (", ".join(sorted(ids)), e))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--catalog", default=os.path.join(ROOT, "mods"))
    ap.add_argument("--originals", help="extracted game files: also build every mod")
    a = ap.parse_args(argv)
    problems, mods = static_problems(a.catalog)
    if not problems and a.originals:
        problems = deep_problems(mods, a.originals)
    for p in problems:
        print("x", p)
    print("%d mod(s), %d problem(s)" % (len(mods), len(problems)))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
