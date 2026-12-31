"""Proof that decompiling loses nothing: decompile, recompile, compare every byte."""

import os
import pathlib
from concurrent.futures import ProcessPoolExecutor

from .chunk import Proto, undump
from .compiler import compile_source
from .decompiler import decompile


def difference(a, b):
    """First difference between two Protos, as text."""
    a, b = list(a.walk()), list(b.walk())
    for (path, x), (_, y) in zip(a, b):
        for f in Proto.__slots__:
            u, v = getattr(x, f), getattr(y, f)
            if f != "p" and u != v:
                return "%s: %s differs" % (path, f)
    return "%d functions instead of %d" % (len(b), len(a)) if len(a) != len(b) else None


def check(data):
    """None if the .luc bytes survive decompile + compile unchanged, else the reason."""
    try:
        out = compile_source(decompile(data))
        return None if out == data else difference(undump(data), undump(out)) or "bytes differ"
    except Exception as e:  # noqa: BLE001 - reported per file
        return "%s: %s" % (type(e).__name__, e)


def _check_file(path):
    return check(pathlib.Path(path).read_bytes())


def verify_tree(root):
    """{path: None or reason} for every .luc under root."""
    files = sorted(pathlib.Path(root).rglob("*.luc"))
    with ProcessPoolExecutor(min(6, os.cpu_count() or 1)) as pool:
        return dict(zip(files, pool.map(_check_file, files, chunksize=8)))
