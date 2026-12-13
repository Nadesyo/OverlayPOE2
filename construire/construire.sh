#!/bin/bash
# Construit dist/PoE2-Compagnon.exe (un seul fichier, sans console). Lancer depuis le dossier du projet.
set -e
./.venv/Scripts/python.exe -m PyInstaller --noconfirm --clean --onefile --windowed \
  --name PoE2-Compagnon --add-data "$(pwd -W)/compagnon/data;compagnon/data" --paths "$(pwd -W)" \
  --exclude-module tkinter --exclude-module PySide6.QtQml --exclude-module PySide6.QtQuick \
  --exclude-module PySide6.QtNetwork --exclude-module PySide6.QtOpenGL \
  --distpath dist --workpath construire/tmp --specpath construire construire/entree.py
ls -la dist/PoE2-Compagnon.exe
