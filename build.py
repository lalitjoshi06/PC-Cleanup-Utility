"""Build both standalone Windows executables with PyInstaller.

Outputs (in dist/):
  CleanUpModern.exe      - Windowed GUI app (also forwards CLI args to CleanUpModernCLI.exe)
  CleanUpModernCLI.exe   - Console CLI app (synchronous in cmd/PowerShell, Task Scheduler, scripts)

Usage:
  python build.py            # Build both
  python build.py --gui      # Build GUI only
  python build.py --cli      # Build CLI only
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parent


def run_pyinstaller(name: str, windowed: bool, version_file: Path) -> Path:
    exe = Path(sys.executable)
    icon = ROOT / "assets" / "icon.ico"

    argv = [
        str(exe), "-m", "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onefile",
        "--windowed" if windowed else "--console",
        "--name", name,
        "--icon", str(icon),
        "--version-file", str(version_file),
        "--paths", str(ROOT),
        "--collect-all", "customtkinter",
        "--collect-submodules", "cleanupmodern",
        "--hidden-import", "win32timezone",
        "--hidden-import", "psutil",
        "--add-data", f"{ROOT / 'assets'};assets",
        "--distpath", str(ROOT / "dist"),
        "--workpath", str(ROOT / "build" / name),
        "--specpath", str(ROOT / "build"),
        str(ROOT / "run.py"),
    ]
    print(f"\n=== Building {name} ({'GUI / windowed' if windowed else 'CLI / console'}) ===", flush=True)
    cp = subprocess.run(argv, cwd=str(ROOT))
    if cp.returncode != 0:
        raise SystemExit(f"PyInstaller failed for {name} with exit code {cp.returncode}")
    out = ROOT / "dist" / f"{name}.exe"
    if not out.exists():
        raise SystemExit(f"Expected EXE not found: {out}")
    print(f"Built: {out} ({out.stat().st_size / 1048576:.2f} MB)")
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--gui", action="store_true", help="Build GUI EXE only")
    ap.add_argument("--cli", action="store_true", help="Build CLI EXE only")
    args = ap.parse_args()
    do_both = not (args.gui or args.cli)

    if not (ROOT / "assets" / "icon.ico").exists():
        subprocess.run([sys.executable, str(ROOT / "make_icon.py")], check=True)

    if do_both or args.gui:
        run_pyinstaller("CleanUpModern", windowed=True, version_file=ROOT / "version_info_gui.txt")
    if do_both or args.cli:
        run_pyinstaller("CleanUpModernCLI", windowed=False, version_file=ROOT / "version_info_cli.txt")

    quickstart = ROOT / "dist" / "QUICKSTART.txt"
    if (ROOT / "dist" / "CleanUpModern.exe").exists():
        quickstart.write_text(
            "CleanUp! Modern v1.0.0 - Quick Start\n"
            "===================================\n\n"
            "1. CleanUpModern.exe      Double-click to open the modern GUI.\n"
            "                          Click 'Preview / Scan (Demo)' first to see reclaimable space.\n"
            "                          Nothing is deleted until you click 'Clean Up Now' and confirm.\n\n"
            "2. CleanUpModernCLI.exe   Command-line & silent mode. Safe preview by default:\n"
            "     CleanUpModernCLI.exe --list\n"
            "     CleanUpModernCLI.exe --dry-run --preset standard\n"
            "     CleanUpModernCLI.exe --dry-run --preset standard\n"
            "     CleanUpModernCLI.exe --yes --preset standard\n"
            "     CleanUpModernCLI.exe --auto\n\n"
            "3. Original flags preserved:\n"
            "     -demo      -> preview only\n"
            "     -AutoRun   -> silent clean (uses saved GUI selection)\n"
            "     -help      -> help\n\n"
            "4. For Windows Update cache, Windows\\Temp and DISM maintenance, right-click ->\n"
            "   'Run as administrator' (or click 'Run as Admin' inside the GUI).\n\n"
            "Inspired by Windows CleanUp! by Steven R. Gould (stevengould.org).\n",
            encoding="utf-8",
        )
    print("\nBuild complete. Deliverables in:", ROOT / "dist")


if __name__ == "__main__":
    main()
