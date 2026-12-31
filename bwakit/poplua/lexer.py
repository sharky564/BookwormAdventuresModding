"""Tokens of PopCap's dialect (ported from the game's own lexer, FUN_004e4d40 in BA1.exe).

Differences from stock Lua that bite: `//` and `/* */` are the comments, `--` is NOT a comment
(it is the decrement operator), and there are no [[long strings]].
"""

import re

KEYWORDS = frozenset(
    "and break continue do else elseif end false const def class super cobj Table for function "
    "if in local nil not or repeat return then true until int __POS while".split()
)
NAME, NUMBER, INTEGER, STRING, EOS = "<name>", "<number>", "<int>", "<string>", "<eof>"

_ALIASES = {"&&": "and", "||": "or", "!": "not", "!=": "~="}
_TOKEN = re.compile(
    rb"""(?P<nl>\n)|(?P<ws>[ \t\r\f\v]+)|(?P<lc>//[^\n]*)|(?P<bc>/\*)
      |(?P<name>[A-Za-z_][A-Za-z0-9_]*)
      |(?P<hex>0[xX][0-9a-fA-F]*)
      |(?P<num>(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]*)?)
      |(?P<str>["'])
      |(?P<op>\.\.\.|\.\.|==|>=|<=|~=|!=|&&|\|\||[^\s\x00-\x1f])""",
    re.X,
)
_ESC = {b"a": 7, b"b": 8, b"f": 12, b"n": 10, b"r": 13, b"t": 9, b"v": 11}


class PopLuaError(ValueError):
    def __init__(self, msg, line, source="?"):
        super().__init__("%s:%d: %s" % (source, line, msg))
        self.line = line


def tokenize(src, name="?"):
    """List of (kind, value, line). Operators and keywords are their own kind. Lines are those
    of the token's end, as the parser sees them. The EOS token carries the last line."""
    out, pos, line, n = [], 0, 1, len(src)
    while pos < n:
        m = _TOKEN.match(src, pos)
        if not m:
            raise PopLuaError("invalid control char (0x%02x)" % src[pos], line, name)
        kind, text, pos = m.lastgroup, m.group(), m.end()
        if kind == "nl":
            line += 1
        elif kind in ("ws", "lc"):
            pass
        elif kind == "bc":
            end = src.find(b"*/", pos)
            if end < 0:
                raise PopLuaError("unfinished comment", line, name)
            line += src.count(b"\n", pos, end)
            pos = end + 2
        elif kind == "name":
            t = text.decode("ascii")
            out.append((t, None, line) if t in KEYWORDS else (NAME, text, line))
        elif kind == "hex":
            if len(text) == 2:
                raise PopLuaError("malformed number", line, name)
            v = min(int(text, 16), 0xFFFFFFFF)
            out.append((INTEGER, v - (1 << 32) if v >> 31 else v, line))
        elif kind == "num":
            if text.isdigit():
                out.append((INTEGER, min(int(text), 0x7FFFFFFF), line))
            else:
                try:
                    out.append((NUMBER, float(text), line))
                except ValueError:
                    raise PopLuaError("malformed number near '%s'" % text.decode(), line, name)
        elif kind == "str":
            s, pos, line = _string(src, pos, text, line, name)
            out.append((STRING, s, line))
        else:
            t = text.decode("latin-1")
            out.append((_ALIASES.get(t, t), None, line))
    out.append((EOS, None, line))
    return out


def _string(src, pos, quote, line, name):
    buf = bytearray()
    while True:
        c = src[pos : pos + 1]
        if c == quote:
            return bytes(buf), pos + 1, line
        if c in (b"", b"\n"):
            raise PopLuaError("unfinished string", line, name)
        pos += 1
        if c != b"\\":
            buf += c
            continue
        c = src[pos : pos + 1]
        if c == b"\n":
            buf += c
            line += 1
            pos += 1
        elif c in _ESC:
            buf.append(_ESC[c])
            pos += 1
        elif c.isdigit():
            m = re.compile(rb"[0-9]{1,3}").match(src, pos)
            if int(m.group()) > 255:
                raise PopLuaError("escape sequence too large", line, name)
            buf.append(int(m.group()))
            pos = m.end()
        else:
            buf += c  # \\ \" \' and any other character stand for themselves
            pos += 1
