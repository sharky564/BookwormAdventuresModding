@echo off
setlocal
REM Build BookwormModBuilder.exe (single-file, windowed). Run this ON WINDOWS.
REM Prereqs: Python 3 + `pip install pyinstaller pywebview`.
REM The build folder must contain: bwa_mod_gui.py, modkit\, bwakit\, mods\.

REM Run it as a module: the plain "pyinstaller" command can't see bwakit\ here and leaves parts out.
python -m PyInstaller --onefile --windowed --name BookwormModBuilder ^
  --add-data "mods;mods" ^
  --add-data "modkit\static;modkit\static" ^
  --add-data "bwakit\game\data;bwakit\game\data" ^
  --collect-data bwakit ^
  --collect-submodules bwakit ^
  bwa_mod_gui.py

if errorlevel 1 exit /b 1
start "" /wait dist\BookwormModBuilder.exe --check
if errorlevel 1 (echo The app is missing parts. & exit /b 1)

echo.
echo Done. The app is dist\BookwormModBuilder.exe
endlocal
