# CleanUp! Modern

A modern Windows 10 / Windows 11 re-imagining of **Windows CleanUp! 4.5.2** by Steven R. Gould (`stevengould.org`), rebuilt from scratch in Python 3.13 with a dark modern **CustomTkinter** GUI, a scriptable CLI, and safe-by-default behavior.

> **Attribution:** CleanUp! Modern is an independent re-implementation inspired by Steven R. Gould's freeware CleanUp!. It is not affiliated with or endorsed by Steven R. Gould or stevengould.org.

---

## Why a remake?

CleanUp! 4.5.2 was last built in **June 2006**. Its target list focused on Internet Explorer 5/6, Windows XP paths, old `index.dat` files and legacy registry MRUs. Modern Windows 10/11 systems accumulate cache in completely different places:

- **Chromium browsers** (Edge, Chrome, Brave, Vivaldi, Arc, Opera/GX) — profile discovery via `Local State` + profile folders (`Default`, `Profile *`), targeting `Cache`, `Code Cache`, `GPUCache`, `DawnGraphiteCache`, `DawnWebGPUCache`, `ShaderCache`, `Media Cache`, Service Worker `CacheStorage`/`ScriptCache`, Crashpad dumps and component caches.
- **Mozilla Firefox** — profile discovery via `profiles.ini` (both `%APPDATA%` data profiles and `%LOCALAPPDATA%` cache profiles): `cache2`, `startupCache`, `shader-cache`, `jumpListCache`.
- **Modern WebView2 / Electron apps** — New Microsoft Teams (`MSTeams_*` `EBWebView\WV2Profile_*` caches, `GrShaderCache`, `Logs`), classic Teams, Discord (Stable/PTB/Canary), Slack, VS Code / Cursor (`Cache`, `CachedData`, `CachedExtensionVSIXs`, `logs`).
- **Developer caches** — pip cache, npm `_cacache` cache & logs, Yarn & NuGet HTTP caches, opt-in NuGet global packages and safe `pnpm store prune`.
- **Windows 10/11 system** — User `%TEMP%`, `Windows\Temp`, Recycle Bins via Shell API (`SHQueryRecycleBinW` / `SHEmptyRecycleBinW`), thumbnail/icon caches, UWP `TempState` & `AC\Temp`, user & system WER, `CrashDumps`, `Minidump`, `MEMORY.DMP` (opt-in), Windows Update `SoftwareDistribution\Download`, Delivery Optimization cache, DirectX / NVIDIA / AMD / Intel shader caches, archived CBS/WindowsUpdate logs, opt-in `*.pf` Prefetch.
- **Privacy & Explorer traces** — Recent Documents shortcuts, Jump Lists, RunMRU, TypedPaths, WordWheelQuery (search history), `ComDlg32` Open/Save MRUs, legacy app MRUs (WinRAR, Paint, WordPad), plus user-defined **Custom directories/patterns** and **Custom registry keys**.

---

## Safety model (built in from day one)

| Guarantee | How it's enforced |
|---|---|
| **Preview / Demo by default** | GUI has a dedicated **Preview / Scan (Demo)** button; CLI without `--yes` or `--auto` previews only. Nothing is deleted during preview. |
| **Bookmarks, passwords & logins safe** | Pure browser cache tasks only touch cache directories — never `Bookmarks`, `Login Data`, `Web Data`, `Local Storage`, `Session Storage`, or `Cookies`. |
| **IndexedDB opt-in only** | IndexedDB can hold offline SharePoint/OneDrive/WhatsApp Web data. It is level 4 (`opt-in`), never selected by Basic/Standard/Thorough. |
| **Surgical cookie & history cleaning** | Opt-in cookie/history tasks copy the SQLite DB (+ WAL/SHM) to a temp folder on the same volume, switch to rollback journal, delete targeted rows in a transaction, `VACUUM`, run `PRAGMA integrity_check`, then atomically `os.replace()` back. Cookies honor the **Cookie Keep-List** (domain + subdomains). Firefox bookmarks are preserved by never deleting bookmarked `moz_places` rows or `moz_places` itself. |
| **Browser running protection** | Real cookie/history runs refuse to touch databases while the owning browser process is running. GUI offers **graceful close** (`WM_CLOSE`, never force-kill) before cleaning. |
| **Junction / symlink protection** | Every walk checks `FILE_ATTRIBUTE_REPARSE_POINT` (`lstat` / `scandir(follow_symlinks=False)`) and never follows or deletes through junctions or symlinks. Root cache folders themselves are preserved (only contents cleaned). |
| **Deep path support** | All filesystem operations use `\\?\` extended-length paths to work beyond MAX_PATH (260 chars). |
| **Locked files handled gracefully** | Files in use are skipped (counted separately from failures) or optionally scheduled for deletion at next boot via `MoveFileExW(..., MOVEFILE_DELAY_UNTIL_REBOOT)`. |
| **pnpm hardlinks respected** | pnpm store folders are never raw-deleted; optional task runs `pnpm store prune`. |
| **No Office/OneDrive corruption** | Never touches `OfficeFileCache` (unsynced OneDrive edits), UWP mail databases, or `AppRepository`. |

---

## Presets

| Preset | What's included |
|---|---|
| **Basic** | Level 1 pure caches only: browser HTTP/code/GPU caches, WinINet, user Temp. |
| **Standard** *(default)* | Levels 1–2: Basic + Service Worker `CacheStorage`, Recycle Bin, thumbnail cache, UWP temp state, crash dumps/WER user, `Windows\Temp`, Teams/Discord caches, pip & npm caches. |
| **Thorough** | Levels 1–3: Standard + Windows Update download cache, Delivery Optimization, GPU shader caches, system WER/Minidump, archived servicing logs, VS Code/OneDrive/Yarn/NuGet HTTP caches, browser Crashpad/component caches. |
| **Custom** | Any combination of checkboxes you choose. Saved to `%APPDATA%\CleanUpModern\settings.json`. |
| **Opt-in (level 4)** | Never auto-ticked by presets: cookies, browsing history, download lists, IndexedDB, Prefetch `*.pf`, `MEMORY.DMP`, Privacy/Explorer MRU lists, Spotify offline cache, NuGet global packages, `pnpm store prune`, Custom paths/registry. |

---

## Running from source

Requires **Windows 10/11** and **Python 3.11+** (tested on Python 3.13).

```powershell
pip install -r requirements.txt

# Launch the GUI
python run.py

# Or via module
python -m cleanupmodern
```

### Optional one-click launch files

Double-click `run_gui.bat` or run `CleanUpModern.exe` once built.

---

## Command-line usage

Build first (see below), then use `CleanUpModernCLI.exe` (console subsystem — synchronous and pipe-friendly in PowerShell/cmd):

```powershell
# List every task ID on this machine
CleanUpModernCLI.exe --list

# Safe preview (dry-run) with a preset (aliases: --preview, -demo)
CleanUpModernCLI.exe --dry-run --preset standard
CleanUpModernCLI.exe -demo --preset basic

# Real cleanup from the command line (requires --yes / --execute)
CleanUpModernCLI.exe --yes --preset thorough

# Run ONLY specific tasks (prefixes supported)
CleanUpModernCLI.exe --dry-run --only browser.edge,app.teams_new,dev.pip_cache

# Include opt-in tasks alongside a preset
CleanUpModernCLI.exe --preset standard --enable browser.edge.cookies,browser.edge.history --yes

# Silent AutoRun using your saved GUI selection (alias: -AutoRun)
CleanUpModernCLI.exe --auto

# Machine-readable JSON output, custom log path, secure overwrite, reboot deferral
CleanUpModernCLI.exe --dry-run --json --no-report
CleanUpModernCLI.exe --yes --min-age 60 --defer-reboot --wipe 1 --log C:\Temp\cleanup.html --format html

# Gracefully close browsers before cleaning, or self-elevate with UAC
CleanUpModernCLI.exe --yes --close-browsers
CleanUpModernCLI.exe --elevate --preset thorough --yes

# Automation
CleanUpModernCLI.exe --autorun on            # Run --auto at user logon (HKCU Run key)
CleanUpModernCLI.exe --autorun off
CleanUpModernCLI.exe --schedule --schedule-time 03:30 --schedule-every daily
CleanUpModernCLI.exe --unschedule
```

### Legacy CleanUp! 4.5.2 switch mapping

| Original flag | Meaning in CleanUp! | CleanUp! Modern equivalent |
|---|---|---|
| `-demo` | Demo mode (show, don't delete) | `-demo`, `--demo` equivalent `--dry-run` / `--preview` |
| `-AutoRun` | Run cleanup automatically without UI | `-AutoRun` / `--auto` (uses saved GUI preset/checkboxes unless `--preset` given) |
| `-help` | Show usage/help | `-help`, `--help`, `/?` |

If you pass CLI flags to `CleanUpModern.exe` (the windowed GUI EXE), it automatically forwards them to `CleanUpModernCLI.exe` sitting next to it so console output works normally.

---

## Building standalone EXEs

```powershell
python build.py
```

Produces two single-file executables in `dist/` (CustomTkinter theme assets and our icon are bundled via `--collect-all customtkinter` and `--add-data assets;assets`):

- `dist/CleanUpModern.exe` — `--windowed` GUI executable (icon, version info, CustomTkinter dark UI).
- `dist/CleanUpModernCLI.exe` — `--console` CLI executable (for PowerShell, cmd, scripts, Task Scheduler).

Keep both files in the same folder so `CleanUpModern.exe --dry-run` and the in-app **Run as Admin** handoff can locate the CLI companion.

---

## GUI tour

- **Summary cards:** Space Reclaimable (or Recovered), Files Found/Deleted, Locked/Deferred counters, and Lifetime Recovered stats.
- **Preset bar:** Basic / Standard / Thorough / Custom segmented control, Select All / Clear All, selected count. Toggling any checkbox switches to `Custom` and saves your selection automatically for `--auto`.
- **Cleanup Items tab:** Filter box, per-category All/None buttons and live category totals after Preview, per-task risk badges (`Safe`, `Cache rebuild`, `Privacy`, `Re-sign-in`, `Heavy`), `[ADMIN]` tags, size badges after scan, and `i` detail popups listing exact target folders/patterns.
- **Activity Log tab:** Timestamped progress, per-task results, explanations for skipped/denied items, and one-click **Open Last Report** / **Open Logs Folder**.
- **Maintenance & Automation tab:** Explicit user-initiated buttons only:
  - DISM `/Online /Cleanup-Image /StartComponentCleanup` (never `/ResetBase`), with live output and Cancel support.
  - Windows Disk Cleanup (`cleanmgr.exe` interactive UI) so you can review categories (including **Clean up system files** for Windows Update / `Windows.old`) yourself.
  - `ipconfig /flushdns`.
  - **Restart Windows Explorer** (prompted automatically after MRU/thumbnail cleaning so Explorer doesn't rewrite in-memory MRUs).
  - Logon AutoRun switch and Windows Scheduled Task creator/remover.
- **Cookie Keep-List & Settings dialogs:** Whitelist domains, minimum file age, secure overwrite (0/1/3 random passes with size cap), `MoveFileEx` reboot deferral, removable Recycle Bin option, custom directories/globs, custom registry keys (with explicit warnings), report format (`html`, `txt`, `csv`, `json`) and folder.

---

## Reports & settings locations

- Settings: `%APPDATA%\CleanUpModern\settings.json`
- Lifetime stats & last run summary: `%LOCALAPPDATA%\CleanUpModern\stats.json`, `last_run.json`
- Default reports: `%LOCALAPPDATA%\CleanUpModern\Logs\CleanUpModern_<Preview|Clean>_YYYYMMDD_HHMMSS.html` (self-contained dark HTML report with summary cards and per-item tables)

---

## Tests

Non-destructive tests run exclusively on temporary fixtures (no real caches, browser profiles, or MRU keys are touched):

```powershell
python -W error tests/test_cleaner.py
python -W error tests/test_hardening.py
python -W error tests/test_procenv.py
```

Covered (36 tests): preview byte accuracy, root preservation, NTFS junction non-following, >260-character deep paths, minimum age filtering, locked file skipping, secure overwrite, Chromium cookie whitelist with WAL frames, Firefox bookmark preservation, browser-running DB protection, isolated HKCU registry MRU cleaning, custom directories/globs, domain matching edge cases, cross-task path deduplication, report writers (`html`/`txt`/`csv`/`json`), pause/resume/cancel, CLI isolated real-clean runs, and subprocess/ShellExecute environment hygiene (`_PYI_*` leakage prevention).

---

## Troubleshooting

### “Failed to load Python DLL … `_MEIxxxxxx\python313.dll`. LoadLibrary: The specified module could not be found.”

PyInstaller `--onefile` executables unpack to a temporary `%TEMP%\_MEIxxxxxx` folder and export `_PYI_*` environment variables so child processes can share that runtime. If a PyInstaller onefile app launches a **long-lived** program (such as `explorer.exe`, a terminal, or a launcher) without cleaning its environment, that program keeps pointing to a `_MEI` folder that gets **deleted as soon as the original app closes**. Afterwards, every PyInstaller onefile EXE launched from it fails at startup with that error.

**CleanUp! Modern prevents this from its side:**
- `procenv.py` scrubs `_PYI_*`, `TCL_LIBRARY`, `TK_LIBRARY` and `_MEI` `PATH` entries from every child process it spawns (including **Restart Explorer**, `cleanmgr`, `schtasks`, `pnpm`, sibling CLI forwarding) and sets PyInstaller's official `PYINSTALLER_RESET_ENVIRONMENT=1`.
- UAC elevation (`ShellExecuteW "runas"`) and **Open Last Report / Open Logs Folder** (`os.startfile`) run inside a sanitized environment context, and `run_entry.main()` scrubs `os.environ` on startup.

**If you hit this error from an already-open third-party terminal/launcher:**
1. **Double-clicking in Windows Explorer** works once Explorer has a clean environment (restart Explorer or reboot to clear an old poisoned shell).
2. In an already-open PowerShell window whose parent process had stale `_PYI_*` variables, run `$env:PYINSTALLER_RESET_ENVIRONMENT = '1'` first — or close and reopen the terminal / launcher app after restarting Explorer.
3. Malwarebytes / IObit / Windows Defender real-time scanning can occasionally slow first-time `_MEI` extraction; if an error persists even from a clean Explorer session, check their quarantine logs.

---

## Project layout

```
CleanUpModern/
  run.py                      # Entry script (source + PyInstaller target)
  build.py                    # Builds both onefile EXEs via PyInstaller
  make_icon.py                # Generates assets/icon.ico + icon.png with Pillow
  requirements.txt
  version_info_gui.txt        # Windows version resource for CleanUpModern.exe
  version_info_cli.txt        # Windows version resource for CleanUpModernCLI.exe
  assets/
    icon.ico
    icon.png
  cleanupmodern/
    __init__.py
    __main__.py               # python -m cleanupmodern
    run_entry.py              # Dispatches GUI vs CLI, legacy flag normalization, single-instance
    config.py                 # Settings & LifetimeStats persistence (atomic JSON writes)
    models.py                 # Task, TaskResult, RunSummary, categories, preset levels
    safety.py                 # Long paths, reparse checks, safe walkers, graceful close, UAC
    procenv.py                # Subprocess/ShellExecute env hygiene (no _PYI_* / _MEI leakage)
    sqlite_clean.py           # Copy-edit-verify-swap SQLite engine & cookie/history mutators
    browsers.py               # Chromium + Opera + Firefox discovery & browser tasks
    tasks.py                  # System, apps/dev & privacy/Explorer catalog + custom tasks
    special.py                # Recycle Bin, registry MRU, SQLite orchestration, custom, pnpm
    engine.py                 # CleanEngine, CleanContext, report writers (HTML/TXT/CSV/JSON)
    cli.py                    # Argparse CLI
    maintenance.py            # DISM, cleanmgr, DNS, Explorer restart, autorun & schtasks
    gui_dialogs.py            # Settings, Cookie Keep-List, Confirm, Info dialogs
    gui.py                    # Main CustomTkinter dark GUI
  tests/
    test_cleaner.py
```
