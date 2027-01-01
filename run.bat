@echo off
REM Launch the mod builder (app window, or the browser without pywebview). Requires Python 3.9+.
cd /d "%~dp0"
python bwa_mod_gui.py %*
