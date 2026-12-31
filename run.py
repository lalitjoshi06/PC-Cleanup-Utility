#!/usr/bin/env python3
"""Entry script for running CleanUp! Modern from source or via PyInstaller.

  python run.py                  -> GUI
  python run.py --list           -> CLI: list tasks
  python run.py --dry-run        -> CLI: preview
  python run.py --yes            -> CLI: real clean using saved GUI selection
"""

import sys
from pathlib import Path

# Ensure package importable when running script directly
sys.path.insert(0, str(Path(__file__).resolve().parent))

from cleanupmodern.run_entry import main

if __name__ == "__main__":
    raise SystemExit(main())
