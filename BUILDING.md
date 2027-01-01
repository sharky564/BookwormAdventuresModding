# Packaging the Mod Builder into a single executable

The app bundles into one file with [PyInstaller](https://pyinstaller.org). **PyInstaller
does not cross-compile**, so build the Windows `.exe` *on Windows*. (`build.sh` builds
for the current OS - handy for a Linux/macOS sanity check of the bundle.)

## 1. The build folder is the repo root

Everything needed is already here - `bwakit/` is vendored alongside `modkit/`:

```
BookwormAdventuresModding/
  bwa_mod_gui.py        # entry point
  modkit/               # engine + CLI + web UI
  bwakit/               # the unpack/compile/repack/bytecode toolkit (vendored)
  mods/                 # the mod catalog
  build.bat             # the build command
```

The engine calls `bwakit` in-process (no Python subprocess is spawned), so it freezes
cleanly. Just build from inside this folder.

## 2. Build

```
pip install pyinstaller pywebview
build.bat            # Windows      -> dist\BookwormModBuilder.exe
./build.sh           # current OS   (sanity check)
```

The flags bundle `mods/`, `modkit/static/`, and all of `bwakit` (code + its data files)
into one file; `--windowed` means no console window appears. `pywebview` gives the app its own
window; a build without it opens the browser instead. Both scripts finish by running the app
with `--check`, which fails if the bundle lacks a module that a mod needs.

## 3. Run

Double-click `BookwormModBuilder.exe`. It starts a local web server on `127.0.0.1`
(falling back to a free port if the default is busy) and shows the mod builder in a window.
Closing the window stops it. Without Microsoft's WebView2 (part of Windows 11 and most
Windows 10 PCs) it opens your browser instead. First run: point it at your game folder; then pick mods and Build.

## 4. Distributing it (SmartScreen / antivirus)

An unsigned executable downloaded from the internet trips Windows SmartScreen ("Windows
protected your PC") and may alarm antivirus - expected for any unsigned hobby build, not
a sign of malware. Ship a short note with the download:

> This is an unsigned community tool. Windows may warn you because it isn't code-signed
> (signing certificates cost money). The full source is at https://github.com/sharky564/BookwormAdventuresModding
> - read it or build it yourself with BUILDING.md. Click **More info → Run anyway** to launch.

Code-signing with an OV/EV certificate removes the warning but isn't free; for a hobby
mod tool the note above is the usual approach.
