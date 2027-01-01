"""modkit.build - compose selected mods onto a verified template main.pak.

Verify the template hash, resolve mods into a deterministic order, then collect every op:
each mod's declarative `transforms` plus whatever its builder generates from its params
(`gen_transforms`). Every target must exist in the game files (matched case-insensitively,
rewritten to the pak's spelling) unless the op says `"add": true`. Ops on one script compose
in memory; `replace_file` claims its file exclusively. The composed rosters are checked
(books/ and packs/ agree slot by slot, cutscene owners stay home) before one repack. Inputs
are the user's own de-XOR'd files plus the recipes - no .luc is prebuilt.
"""

import os
import json
import shutil
import hashlib
import tempfile
import importlib

from . import transform as X


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_mod(mod_dir):
    path = os.path.join(mod_dir, "mod.json")
    try:
        with open(path, encoding="utf-8") as f:
            m = json.load(f)
    except ValueError as e:
        raise ValueError("%s is not valid JSON: %s" % (path, e))
    m["_dir"] = mod_dir
    return m


def mod_games(mod):
    """Games a mod supports. Defaults to ['ba1'] for older mods without the field."""
    g = mod.get("games", ["ba1"])
    return g if isinstance(g, list) else [g]


def detect_game(originals_dir):
    """Identify which game an unpacked install is, from its book layout. Bookworm Adventures
    Deluxe (ba1) has scripts/books/Book1.luc; Volume 2 (ba2) numbers its books 0/4/5/6, so it
    has Book0.luc and no Book1.luc. Falls back to 'ba1'."""
    books = os.path.join(originals_dir, "scripts", "books")
    if os.path.exists(os.path.join(books, "Book1.luc")):
        return "ba1"
    if os.path.exists(os.path.join(books, "Book0.luc")):
        return "ba2"
    return "ba1"


def mod_transforms(mod, game):
    """The transform list to apply for `game`. `transforms` may be a flat list (applies to
    every game the mod declares -- valid only when the markers/structure are identical, e.g.
    the dictionary swap) or a dict keyed by game id (when BA1 and BA2 need different markers,
    e.g. disable_dialog). Unknown games yield an empty list."""
    t = mod.get("transforms", [])
    if isinstance(t, dict):
        return t.get(game, [])
    return t


def resolve_order(mods, game="ba1"):
    """Validate game support + requires/conflicts and return mods sorted by (apply_order, id)."""
    ids = {m["id"] for m in mods}
    for m in mods:
        if game not in mod_games(m):
            raise ValueError(
                "%s does not support game %r (supports %s)"
                % (m["id"], game, ", ".join(mod_games(m)))
            )
        for req in m.get("requires", []):
            if req not in ids:
                raise ValueError(
                    "%s requires %s, which is not selected" % (m["id"], req)
                )
        for con in m.get("conflicts", []):
            if con in ids:
                raise ValueError("%s conflicts with %s; both selected" % (m["id"], con))
    return sorted(mods, key=lambda m: (m.get("apply_order", 100), m["id"]))


# ---- params: param_spec is the single source of defaults ------------------------------


def _coerce(spec, v):
    t = spec.get("type", "text")
    if t == "bool":
        if isinstance(v, bool):
            return v
        s = str(v).strip().lower()
        if s in ("1", "true", "yes", "on"):
            return True
        if s in ("0", "false", "no", "off", ""):
            return False
        raise ValueError("expected true or false")
    if t in ("int", "float"):
        try:
            f = float(v)
        except (TypeError, ValueError):
            f = None
        if isinstance(v, bool) or f is None or (t == "int" and f != int(f)):
            raise ValueError("expected a whole number" if t == "int" else "expected a number")
        v = int(f) if t == "int" else f
    else:
        v = "" if v is None else str(v)
    if "min" in spec and v < spec["min"] or "max" in spec and v > spec["max"]:
        raise ValueError("must be between %s and %s" % (spec.get("min"), spec.get("max")))
    if "choices" in spec and v not in spec["choices"]:
        raise ValueError("must be one of %s" % ", ".join(map(str, spec["choices"])))
    return v


def mod_params(mod, overrides=None):
    """A builder's params: each param_spec default, any extra `params` (knobs with no UI),
    then `overrides` (from the CLI or the page, often strings) checked against param_spec.
    Raises ValueError naming the mod and option on an unknown key or a bad value."""
    spec = {p["key"]: p for p in mod.get("param_spec", [])}
    params = {k: v for k, v in mod.get("params", {}).items() if k not in spec}
    raw = {k: p.get("default") for k, p in spec.items()}
    for k, v in (overrides or {}).items():
        if k not in spec:
            raise ValueError(
                "%s has no option %r (options: %s)"
                % (mod["id"], k, ", ".join(spec) or "none")
            )
        raw[k] = v
    for k, v in raw.items():
        try:
            params[k] = _coerce(spec[k], v)
        except (TypeError, ValueError) as e:
            raise ValueError("%s.%s = %r: %s" % (mod["id"], k, v, e))
    return params


# ---- target paths ---------------------------------------------------------------------


class GameFiles:
    """The extracted game files, looked up case-insensitively: the pak's names don't always
    match the scripts' spelling (packs/ says 'PharoahofOld', the file is PharoahOfOld.luc),
    and Windows would quietly accept either while the repack keys on the exact name."""

    def __init__(self, root):
        self.root = root
        self.index = {}
        for d, _, files in os.walk(root):
            for f in files:
                rel = os.path.relpath(os.path.join(d, f), root).replace(os.sep, "/")
                self.index[rel.lower()] = rel

    def real(self, rel):
        return self.index.get(rel.replace("\\", "/").lower())

    def path(self, rel):
        return os.path.join(self.root, rel)


def collect_ops(mods, originals_dir, game, overrides=None, files=None):
    """[(mod, op)] for the ordered mods: declarative transforms, then whatever each builder
    generates. Every op's `file` is rewritten to the pak's own spelling; a file the game
    doesn't have is an error unless the op adds it (`replace_file` with `"add": true`)."""
    files = files or GameFiles(originals_dir)
    out = []
    for m in mods:
        ops = [dict(t) for t in mod_transforms(m, game)]
        if m.get("builder"):
            gen = getattr(importlib.import_module(m["builder"]), "gen_transforms", None)
            if gen is None:
                raise ValueError("%s's builder %s has no gen_transforms" % (m["id"], m["builder"]))
            params = mod_params(m, (overrides or {}).get(m["id"]))
            ops += gen(originals_dir, game=game, mods=[x["id"] for x in mods], **params)
        for op in ops:
            real = files.real(op["file"])
            if real is None:
                if not (op["op"] == "replace_file" and op.get("add")):
                    raise ValueError(
                        "%s targets %s, which isn't in the game files (a typo? a new file "
                        "needs replace_file with \"add\": true)" % (m["id"], op["file"])
                    )
                real = op["file"].replace("\\", "/")
            op["file"] = real
            out.append((m, op))
    return out


def _load_staged(stage, files):
    def load(rel):
        real = files.real(rel) or rel
        p = os.path.join(stage, real)
        return X.load_chunk(p if os.path.exists(p) else files.path(real))

    return load


def stage_ops(ops, files, stage, log=None):
    """Write every op's result under `stage`. Returns {relpath: [mod ids]}. Ops on one
    script apply in mod order, except that ops which keep the code layout (repoints, patches,
    scaling) go before ops that splice code in, so their pcs still hold."""
    log = log or (lambda m: None)
    owners, exclusive, by_file, shown = {}, {}, {}, {}
    for m, op in ops:
        key = op["file"].lower()
        shown[key] = op["file"]
        if op.get("note"):
            log("%s: %s" % (m["id"], op["note"]))
        if op["op"] == "replace_file":
            if key in owners:
                raise ValueError(
                    "file conflict on %s: %s and %s both modify it"
                    % (op["file"], ", ".join(owners[key]), m["id"])
                )
            exclusive[key] = m["id"]
        elif key in exclusive:
            raise ValueError(
                "file conflict on %s: %s replaces it, so %s can't edit it"
                % (op["file"], exclusive[key], m["id"])
            )
        else:
            by_file.setdefault(op["file"], []).append((m, op))
        if m["id"] not in owners.setdefault(key, []):
            owners[key].append(m["id"])
        if op["op"] == "replace_file":
            dst = os.path.join(stage, op["file"])
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            if "data" in op:
                with open(dst, "wb") as f:
                    f.write(op["data"])
            else:
                shutil.copy2(os.path.join(m["_dir"], op["source"]), dst)
    for rel, fops in by_file.items():
        chunk = X.load_chunk(files.path(rel))
        ctx = {}
        for m, op in sorted(fops, key=lambda mo: mo[1]["op"] in X.SPLICING_OPS):
            try:
                X.apply_op(chunk, op, m["_dir"], ctx)
            except (ValueError, AssertionError, KeyError, IndexError, TypeError) as e:
                raise ValueError("%s: %s on %s: %s" % (m["id"], op["op"], rel, e)) from e
        dst = os.path.join(stage, rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        X.save_chunk(chunk, dst)
    return {shown[k]: v for k, v in owners.items()}


def check_composed(stage, files, game, touched):
    """Game-model checks on the composed scripts; raises ValueError on a violation."""
    books = [
        b
        for b in {"ba1": (1, 2, 3), "ba2": (4, 5, 6)}.get(game, ())
        if any(
            r.lower() in ("scripts/books/book%d.luc" % b, "scripts/packs/book%d.luc" % b)
            for r in touched
        )
    ]
    if books:
        from bwakit.game import encounters as E

        E.check_rosters(
            _load_staged(stage, files), lambda rel: X.load_chunk(files.path(files.real(rel))), books
        )


def build(
    template_pak,
    originals_dir,
    mod_dirs,
    out_pak,
    known_hashes=None,
    work_dir=None,
    overrides=None,
    game="ba1",
    log=None,
    extra_ops=(),
):
    """Apply the mods in `mod_dirs` onto `template_pak`, writing `out_pak`.

    originals_dir : directory of de-XOR'd original files.
    known_hashes  : optional iterable of accepted template sha256 hex digests.
    game          : 'ba1' (Bookworm Adventures Deluxe) or 'ba2' (Volume 2). Selects which mod
                    variants apply; the caller supplies the matching template_pak/originals_dir.
    overrides     : {mod id: {param: value}}; only selected mods' entries are read.
    extra_ops     : [(pseudo-mod dict, op)] applied after the mods (the bwakit tool CLIs).
    Returns: out, mods (ordered ids), moddir, sha256, verified, files, applied.
    """
    digest = sha256(template_pak)
    verified = (known_hashes is None) or (digest in set(known_hashes))
    if known_hashes is not None and not verified:
        raise ValueError("template hash %s is not a recognized game version" % digest)

    mods = resolve_order([load_mod(d) for d in mod_dirs], game)
    files = GameFiles(originals_dir)
    ops = collect_ops(mods, originals_dir, game, overrides, files)
    for m, op in extra_ops:
        real = files.real(op["file"])
        if real is None and not op.get("add"):
            raise ValueError("%s isn't in the game files" % op["file"])
        ops.append((m, dict(op, file=real or op["file"])))

    if work_dir:
        if os.path.isdir(work_dir):
            shutil.rmtree(work_dir)
        os.makedirs(work_dir)
        stage = work_dir
    else:
        stage = tempfile.mkdtemp(prefix="bwamod_")

    owners = stage_ops(ops, files, stage, log)
    check_composed(stage, files, game, owners)

    from bwakit import popcap_pak_repack as R

    R.repack(template_pak, stage, out_pak)

    return {
        "out": out_pak,
        "mods": [m["id"] for m in mods],
        "moddir": stage,
        "sha256": digest,
        "verified": verified,
        "files": sorted(owners),
        "applied": [(m["id"], op["op"], op["file"]) for m, op in ops],
    }


def build_ops(template_pak, originals_dir, ops, out_pak, *, game="ba1", owner="cli"):
    """Compose a bare list of ops (no mod folders) onto the template: what the bwakit tool
    CLIs (`bwa mod hp-scaling`, `bwa mod enemy-swap`, ...) use."""
    me = {"id": owner, "_dir": os.getcwd()}
    return build(
        template_pak, originals_dir, [], out_pak, game=game,
        extra_ops=[(me, op) for op in ops],
    )
