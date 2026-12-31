"""poplua - PopCap's Lua dialect: compiler, decompiler and round-trip verifier.

PopCap's Lua is Lua 5.0.2 plus a C-like surface syntax, an int32 type, 0-based arrays,
classes with implicit `self` scoping, and a dozen extra opcodes. It is not Lua 5.1, and
several of its opcodes have no Lua 5.1 spelling. This package works in the real dialect.
See docs/POPLUA.md for the language reference.
"""

from .chunk import Proto, dump, undump
from .compiler import compile_source
from .decompiler import DecompileError, decompile
from .lexer import PopLuaError

__all__ = ["Proto", "dump", "undump", "compile_source", "decompile", "DecompileError", "PopLuaError"]
