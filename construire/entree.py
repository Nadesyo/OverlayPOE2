"""Point d'entrée du .exe (PyInstaller)."""
import sys

from compagnon.app import main

sys.exit(main())
