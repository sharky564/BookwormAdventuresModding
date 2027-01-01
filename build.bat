@echo off
setlocal
REM Build BookwormModBuilder.exe (single-file, windowed). Run this ON WINDOWS.
REM Prereqs: Python 3 + `pip install pyinstaller pywebview`.
REM The build folder must contain: bwa_mod_gui.py, modkit\, bwakit\, mods\.

pyinstaller --onefile --windowed --name BookwormModBuilder ^
  --add-data "mods;mods" ^
  --add-data "modkit\static;modkit\static" ^
  --add-data "bwakit\game\data;bwakit\game\data" ^
  --collect-data bwakit ^
  --collect-submodules bwakit ^
  bwa_mod_gui.py

echo.
echo Done. The app is dist\BookwormModBuilder.exe
endlocal
