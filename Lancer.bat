@echo off
rem PoE2 Compagnon : double-clique pour lancer l'overlay.
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
  echo Premiere installation, une minute...
  py -3 -m venv .venv 2>nul || python -m venv .venv
  ".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -q PySide6-Essentials==6.12.1
)
start "" ".venv\Scripts\pythonw.exe" -m compagnon
