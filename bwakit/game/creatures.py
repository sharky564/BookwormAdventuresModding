"""Copy a creature under a new name, with its own health.

A clone is the creature's script, decompiled, edited and compiled again (bwakit.poplua). The
class is renamed to match the clone's script name and its dialog is dropped: the dialog file
defines its functions on the original class. The art is shared with the original."""

import re

from bwakit.poplua import compile_source, decompile

# `dofile(".../dialog/X.lua");` (or require) and the matching `InitXDialog(t);`
_DIALOG = re.compile(
    r"^[ \t]*(?:dofile|require)\(\"[^\"\n]*/dialog/[^\"\n]*\"\);[^\n]*\n"
    r"|^[ \t]*Init\w*Dialog\(\w+\);[^\n]*\n",
    re.M,
)
# strings and comments: left alone when renaming (the engine compares names as strings,
# e.g. mBossSequenceName == "Hydra")
_LITERAL = re.compile(r'("(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\'|//[^\n]*|/\*.*?\*/)', re.S)
_CHUNKNAME = re.compile(r"// chunkname: [^\n]*\s*\Z")


def _rename_code(source, old, new):
    """Rename identifier `old` to `new` outside strings and comments, in any case: PopCap's
    names ignore it."""
    parts = _LITERAL.split(source)  # odd indices are the literals
    pat = re.compile(rf"\b{re.escape(old)}\b", re.I)
    return "".join(p if i % 2 else pat.sub(new, p) for i, p in enumerate(parts))


def class_name(source):
    """The creature's class (the `def Name = {` at the top of the script)."""
    m = re.search(r"^def (\w+)\s*=\s*\{", source, re.M)
    return m.group(1) if m else None


def clone_source(source, new_name, *, hp=None):
    """A creature's source as a self-contained clone named `new_name`."""
    old = class_name(source)
    if not old:
        raise ValueError("could not find the creature's class name in its source")
    s = _CHUNKNAME.sub("", _DIALOG.sub("", source))
    s = _rename_code(_rename_code(s, old + "_mt", new_name + "_mt"), old, new_name)
    if hp is not None:
        s, n = re.subn(r"(\bt = \w+:Init\()[\d.]+(\))", rf"\g<1>{int(hp)}\g<2>", s)
        if not n:
            raise ValueError("could not find where %s sets its health" % old)
    return s


def clone(orig_luc, new_name, *, hp=None):
    """.luc bytes for a clone of the creature script `orig_luc`."""
    with open(orig_luc, "rb") as f:
        src = clone_source(decompile(f.read()), new_name, hp=hp)
    return compile_source(src, "@scripts\\creatures\\%s.lua" % new_name)
