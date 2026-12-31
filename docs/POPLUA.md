# PopCap Lua: compiler and decompiler

`bwakit.poplua` reads and writes PopCap's own Lua dialect. It needs only Python: no `luac`, no
Java, and no original `.luc` as a reference. `bwa decompile` and `bwa compile` run the same code;
`bwa decompile` also takes a whole `main.pak`.

```
python -m bwakit.poplua decompile scripts/ -o src/     # .luc -> .lua
python -m bwakit.poplua compile   src/     -o out/     # .lua -> .luc
python -m bwakit.poplua verify    scripts/             # every byte must survive both steps
```

`compile` takes the chunk name (the file name in the game's error messages) from the
`// chunkname:` comment `decompile` leaves on the last line. Use `--chunkname` for new files.

## What has been checked

- **PopCap's own source compiles to PopCap's own bytes.** Volume 2 ships 8 `.lua` files next to
  their `.luc`; all 8 match byte for byte. Its `App.lua` also matches the first game's `App.luc`.
- **Every script survives the round trip.** All 621 scripts in Deluxe's `main.pak` and all 454 in
  Volume 2's decompile and recompile to identical files, including names and line numbers.
- **`__POS` can hold a different path.** The first game's `DProps_Editor.luc` stores the build
  machine's full path there, not the chunk name. The decompiler shows that one as a plain table.
- **Not covered by PopCap's source:** `continue`, `repeat`, `^`, minus on a variable, file-level
  `const`, outer local variables in inner functions, assignment to undeclared globals outside
  methods, and `then`/`do`/`end`/`elseif`. These
  are ported from the compiler inside the game's exe and checked by round trip only. No shipped
  script uses `^`.
- **New code runs in the game.** A rewritten `BattleEngine:SetupIntroText`, compiled here and put
  into BA1's `main.pak`, loads and changes what enemies say when they appear.

The first game's `drm/` folder holds `.luc` files in another format, which is not supported.

## The language

It is Lua 5.0.2 with changes, not Lua 5.1.

| PopCap | Meaning |
|---|---|
| `//`, `/* */` | Comments. `--` is **not** a comment: it is decrement. No `[[ ]]` strings. |
| `{ }` | Blocks. `then`/`do`/`end` also work. One statement needs no braces. |
| `for (i < n)` | `i` from 0 to `n - 1` |
| `for (i = a, b, step)`, `for (k, v in t)` | A table can be looped over without `pairs` |
| `*t` | Size of a table (`#t` in 5.1). Arrays start at 0. |
| `int(x)` | Convert to integer |
| `1` and `1.0` | Different types: integer and double |
| `x++`, `x += 1`, `continue` | As in C |
| `&&`, `\|\|`, `!`, `!=` | Same as `and`, `or`, `not`, `~=` |
| `def x = 1;`, `const x = 1;` | Declare a global. In a method, declare `self.x`. |
| `class A : B (args) { ... }` | Class with parent `B`; the body is `A:Init(args)` |
| `super:m()` | Parent's method, on the current `self` |

### Names inside methods

In a method, a bare name is looked up on `self` before the globals. These four calls differ:

| Source | Function comes from | `self` it receives |
|---|---|---|
| `m(1)` | `self`, then globals | `self`, if found there |
| `:m(1)` | globals only | none |
| `T@obj:m(1)` | `T` | `obj` |
| `T:m(1)` | `T` | `T` |

Stock Lua syntax can write only the last one directly.
