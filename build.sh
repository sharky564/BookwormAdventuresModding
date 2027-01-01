#!/usr/bin/env bash
# Build a single-file app on the CURRENT OS. PyInstaller does NOT cross-compile, so the
# shippable Windows .exe must be built on Windows (build.bat) -- this script is for
# sanity-testing the bundle on Linux/macOS. The build folder must contain
# bwa_mod_gui.py, modkit/, bwakit/ and mods/.
set -e

# As a module: the plain `pyinstaller` command can't see bwakit/ here and leaves parts out.
python -m PyInstaller --onefile --name BookwormModBuilder \
  --add-data "mods:mods" \
  --add-data "modkit/static:modkit/static" \
  --add-data "bwakit/game/data:bwakit/game/data" \
  --collect-data bwakit \
  --collect-submodules bwakit \
  bwa_mod_gui.py

dist/BookwormModBuilder --check
echo "Done -> dist/BookwormModBuilder"
