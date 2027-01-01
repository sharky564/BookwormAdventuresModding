# Bookworm Adventures Mod Builder

A fan-made tool for modding **Bookworm Adventures Deluxe** (BA1) and **Bookworm
Adventures Volume 2** (BA2). It builds a modded copy of the game **from your own
installed files** - pick some mods, click **Build**, and play.

> ⚠️ **This project ships no game code, scripts, art, or the game's own dictionary.**
> You need your own copy of the game installed. *Bookworm Adventures*
> is © PopCap Games / Electronic Arts; this tool is unofficial and unaffiliated.

> This project has been made with extensive use of AI, but the main work has been done
> by me, AI was used more to set up various frameworks and GUIs that I have less
> experience with. AI read over a lot of my work and refactored it to make it less
> buggy, which has been a huge problem with this project.

## Play in one download (no Python)

The easy way - grab the ready-to-run app from the [**Releases**](../../releases) page.
One file, no install, no Python needed:

* **Windows:** download `BookwormModBuilder-windows.exe` and double-click.
* **macOS / Linux:** download `BookwormModBuilder-macos` / `-linux`, then `chmod +x` it and run.

Point it at your game folder, tick some mods, hit Build, and Launch. It opens in its own
window on Windows and macOS, and in your browser on Linux or if the window can't open. Because it's an unsigned community build, Windows may say "Windows protected your
PC"; click **More info -> Run anyway** (details in [BUILDING.md](BUILDING.md)).

These binaries are built automatically for each platform by GitHub Actions, so every release
has a current one.

## Run from source (Python 3.9+)

1. **Install Python 3.9+** (Windows, macOS, or Linux). Nothing else is needed. For
an app window instead of a browser page, also run `pip install pywebview`.
2. **Get the code** and open a terminal in the folder:

```
   git clone https://github.com/sharky564/BookwormAdventuresModding.git
   cd BookwormAdventuresModding
   ```

3. **Run it:**

```
   python bwa_mod_gui.py          # or:  ./run.sh   (Windows:  run.bat)
   ```

Without pywebview, a page opens at `http://127.0.0.1:8765`. Add `--browser` to get the page
even if you have it.

4. **Point it at your game.** In the setup card, browse to (or type the path of) your Bookworm
Adventures folder (the one containing `main.pak` and the game `.exe`). The tool makes
a **separate modded copy** of the install - your original stays untouched - and
unpacks it once (takes a minute).
Have both games? Use the buttons at the top to add the other one and switch between them;
each keeps its own mods and settings.
5. **Pick mods, Build, Play.** Tick the mods you want, tweak their options, hit
**Build**, then **Launch**. **Restore** reverts to vanilla anytime.

Switching mods is just another Build - it always composes from the pristine backup,
never cumulatively, so you can't paint yourself into a corner.

## What you can do (the mods)

|Mod|What it does|BA1|BA2|
|-|-|:-:|:-:|
|**Bug Fixes**|Fixes bugs in the original games; see [the list](#what-bug-fixes-changes).|✅|✅|
|**Custom / Expanded Dictionary**|Swap the word list - bundled ~300k words, or **point at your own `.txt`** (one word per line).|✅|✅|
|**Late-Game Enemy HP Scaling**|Scales late-game enemy HP up by how far ahead their attack power is; `d` dials intensity.|✅|✅|
|**Randomizer**|Shuffles which enemies you fight (and optionally each boss's treasure) from a seed. A **0–10** dial runs from within-chapter up to fully random; optional HP, armor and XP rebalancing keeps moved enemies fair. Moved enemies keep their own sounds. **Bosses can be anywhere** puts bosses in the same pool, so any enemy can end a chapter and get the boss intro; each chapter keeps its treasure and story scenes, and the multi-head fights stay put. BA1's chapter 1 is only shuffled together with **Skip Intro Tutorial**, as its first lesson needs the usual enemies. The treasure shuffle mixes every book's treasures (BA2's companions too), but never gives an upgrade before the treasure it replaces or leaves you unable to fill BA2's treasure screen. New BA2 companions make their usual entrance, unless the chapter ends with a scene of its own.|✅|✅|
|**Enemy Resistance Scaling**|Later enemies take progressively less damage.|✅|✅|
|**Misunderstanding Rack**|Every rack always spells MISUNDERSTANDING (not in mini-games, the arena or BA2's Stuffy prologue). Needs **Skip Intro Tutorial**.|✅|✅|
|**Disable Cutscene Dialog**|Skips the story dialog around fights. BA2 keeps the prologue, two lessons, and the talks on the map.|✅|✅|
|**Skip Intro Tutorial**|Marks the intro tile tutorial done so chapter 1.1 (BA1) or the Stuffy prologue (BA2) is playable without it.|✅|✅|
|**XP & Leveling From The Start**|Turns the level-up bar on from chapter 1.1.|✅|-|
|**Gems / Potions From The Start**|Unlock the special tile mechanics immediately.|✅|-|
|**Scramble From The Start**|Unlocks Scramble immediately. BA2 unlocks it in the prologue already; there this removes the arrow that points at the button until you first scramble.|✅|✅|

BA2 already unlocks gems, potions and XP by default, so those mods are BA1-only.

The builder resolves compatibility for you: mods that touch different things stack
automatically, and a genuine conflict is reported *before* it builds.

## What Bug Fixes changes

**Both games**

- **Quitting right after beating one head of a multi-head boss.** Going back in used to
  give you the next head, with the old head's last bit of health, the same rack, and your
  turn. Now you go back to the start of the turn that beat it. This covers the Hydra, the
  Sphinx and the Codex; the Caterpillar, the Monkey King, the Dance Battle and the Machine.
- **Memory.** Animations the game had finished with stayed in memory every time you left a
  fight and came back. They are now freed as each fight starts.

**Bookworm Adventures**

- **Hephaestus' Hammer** now does its extra half heart of damage.
- **Sphinx.** The first answer is now always on the board, and answering a riddle always deals
  the letters for the next one. The game added the missing letters without checking which tiles
  it replaced, so it could remove one letter of the answer to add another.

**Volume 2**

- **Adventure Replay** starts a multi-head boss at its first head. If you had already beaten that
  boss, it used to start at its last one.
- **Arena.** A word can no longer be sent while Lex is still attacking, to go off by itself
  when he is done or as the next boss starts.
- **Prologue.** Stuffy always shuffles the tiles before the Scramble lesson. About 1 time in
  50 he used to attack instead.
- **Music.** A chapter's two songs were loaded again on every visit without freeing the old
  copies.
- **Monkey King (ant form)** now does his extra half heart of damage.
- **Super Sutra** and **Book of the Dead** now raise all healing on Lex, not just potions.
- **Gumdrop Necklace** (+1) and **Collapsible Iron Rod** (+2) now lengthen a garnet's
  power-down, as they do poison.
- **Collapsible Iron Rod** now adds 2 turns when you poison an enemy that is already
  poisoned, not 1.

Left alone, because it isn't in the scripts or looks intended: neither game can use more
than 2 GB of memory (that is set in the `.exe`), Stuffy's heads in the prologue, and the
songs loaded again at an arena checkpoint, where freeing them would cut the music off.

## Custom dictionaries

The **Custom / Expanded Dictionary** mod takes any plain-text word list - one word per
line. Leave its **Word list file** box blank for the bundled ~300k list, or paste the
full path to your own file. Words are uppercased, filtered to A–Z, de-duplicated,
sorted, and length-gated to **3–16 letters** (the engine's limit), so whatever you feed
it loads cleanly. UTF-8 and UTF-16 files both work. A path that doesn't exist fails the
build rather than quietly using the bundled list. In BA1, the words the story needs
(PLAY for the tutorial; SKY, WALL, FIST, TRUTH, WATER for the Sphinx) are added if your
list lacks them. There's a tiny sample at [`examples/custom-words.txt`](examples/custom-words.txt).

## Command line (optional)

Everything the GUI does is on the CLI too (run from the repo root):

```
python -m modkit.client init  --game "C:\\PathToBookworm Adventures Deluxe"
python -m modkit.client use ba2          # once both games are set up, pick one
python -m modkit.client mods
python -m modkit.client build randomizer dictionary_swap --set randomizer.level=7 --set randomizer.seed=42
python -m modkit.client build dictionary_swap --set dictionary_swap.wordlist=/path/to/mywords.txt
python -m modkit.client launch
python -m modkit.client restore
```

`--set ID.KEY=VALUE` overrides any mod option (repeatable). `build` always composes from
the pristine template, so a new selection is just another `build`.

### Toolkit commands

`python -m bwakit.cli` works on the game's files directly:

|Command|What it does|
|-|-|
|`unpack`, `repack`|Take a `main.pak` apart, or put changed files back into one.|
|`decompile`, `compile`|Turn the game's scripts into source and back, byte for byte ([docs/POPLUA.md](docs/POPLUA.md)).|
|`save show`, `dump`, `diff`|Look at a save file, or compare two.|
|`save set`, `export`, `import`|Change a save: health, position, rack, gems, potions, treasures, any other value. `import` needs Python 3.11.|
|`build`|Build a pak from mods in the catalog.|
|`mod enemy-swap`, `mod enemy-clone`, `mod dialog`|Put a different enemy in a slot, copy an enemy with new health, or reword enemy dialog.|

Add `-h` to any of them for the options.

The save tool can only write plain and gem tiles. Changing the rack with `import` rewrites all
16 tiles, so if any are locked, poisoned or otherwise afflicted, it refuses until you set those
to a gem or `none`. A gem tile that is also afflicted keeps only its gem. Edits that leave the
rack alone keep every tile as it was.

## For developers / modders

* [**ARCHITECTURE.md**](ARCHITECTURE.md) - the composable transform engine, the three mod
kinds, the bytecode-injection rules, and the verification runs.
* [**BUILDING.md**](BUILDING.md) - package the app into a single executable with
PyInstaller so end users don't need Python installed.
* **Releases** are built by `.github/workflows/build.yml`: push a `v*` tag and GitHub
Actions compiles the Windows/macOS/Linux binaries and attaches them to that Release.
* Mods are folders under `mods/<id>/` with a `mod.json`; the core library
(unpack / repack / bytecode / builders) is the vendored `bwakit/` package.
* `python tools/check_mods.py` lints the catalog (`--originals DIR` also builds every mod
against your extracted files); `python -m pytest tests` runs the logic tests.

## Legal & credits

Unofficial, non-commercial fan tool. It contains **no game content** and operates only on
files you already own. *Bookworm Adventures* and *Bookworm Adventures Volume 2* are
trademarks of PopCap Games / Electronic Arts. Tool code is MIT-licensed (see
[LICENSE](LICENSE)). The bundled word list is a large public-domain English word list owned
by @rtrb and can be replaced with your own at any time (see **Custom dictionaries**).



