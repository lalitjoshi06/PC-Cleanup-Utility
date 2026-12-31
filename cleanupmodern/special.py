"""Non-standard cleanup handlers (Recycle Bin, registry MRUs, SQLite databases, custom lists)."""

from __future__ import annotations

import ctypes
import os
import shutil
import subprocess
import time
import winreg
from ctypes import wintypes

from .models import Task, TaskResult
from .safety import (
    get_logical_drives,
    get_process_names_running,
    free_disk_space_bytes,
    to_long_path,
    safe_lstat,
)
from . import sqlite_clean
from .procenv import clean_child_env


_shell32 = ctypes.windll.shell32


class _SHQUERYRBINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("i64Size", ctypes.c_longlong),
        ("i64NumItems", ctypes.c_longlong),
    ]


_shell32.SHQueryRecycleBinW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(_SHQUERYRBINFO)]
_shell32.SHQueryRecycleBinW.restype = ctypes.c_long
_shell32.SHEmptyRecycleBinW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.DWORD]
_shell32.SHEmptyRecycleBinW.restype = ctypes.c_long

SHERB_NOCONFIRMATION = 0x00000001
SHERB_NOPROGRESSUI = 0x00000002
SHERB_NOSOUND = 0x00000004

HKCU = winreg.HKEY_CURRENT_USER
HKLM = winreg.HKEY_LOCAL_MACHINE

HIVE_MAP = {
    "HKCU": HKCU, "HKEY_CURRENT_USER": HKCU,
    "HKLM": HKLM, "HKEY_LOCAL_MACHINE": HKLM,
    "HKCR": winreg.HKEY_CLASSES_ROOT, "HKEY_CLASSES_ROOT": winreg.HKEY_CLASSES_ROOT,
    "HKU": winreg.HKEY_USERS, "HKEY_USERS": winreg.HKEY_USERS,
}


def parse_reg_path(raw: str) -> tuple[int, str] | None:
    s = raw.strip().replace("/", "\\")
    parts = s.split("\\")
    root_name = parts[0].upper()
    hive = HIVE_MAP.get(root_name)
    if hive is None:
        return None
    return hive, "\\".join(parts[1:])


# ---------------------------------------------------------------------------
# Recycle Bin
# ---------------------------------------------------------------------------

def _query_recycle_bin(drive: str) -> tuple[int, int]:
    info = _SHQUERYRBINFO()
    info.cbSize = ctypes.sizeof(_SHQUERYRBINFO)
    hr = _shell32.SHQueryRecycleBinW(drive, ctypes.byref(info))
    if hr >= 0:
        return int(info.i64Size), int(info.i64NumItems)
    return 0, 0


def handle_recycle_bin(task: Task, ctx, result: TaskResult) -> None:
    ctx.check_pause()
    drives = get_logical_drives(include_removable=ctx.settings.include_removable_recycle, include_remote=False)
    for drive in drives:
        if ctx.should_cancel():
            return
        size, items = _query_recycle_bin(drive)
        if ctx.dry_run:
            result.found_bytes += size
            result.found_files += items
            if items or size:
                result.add_note(f"{drive} Recycle Bin: {size:,} bytes, {items:,} item(s)")
        else:
            if items == 0 and size == 0:
                continue
            hr = _shell32.SHEmptyRecycleBinW(None, drive, SHERB_NOCONFIRMATION | SHERB_NOPROGRESSUI | SHERB_NOSOUND)
            after_size, after_items = _query_recycle_bin(drive)
            freed = max(0, size - after_size)
            removed = max(0, items - after_items)
            result.deleted_bytes += freed
            result.deleted_files += removed
            if hr < 0:
                hr_u = hr & 0xFFFFFFFF
                if hr_u == 0x80070005:
                    result.access_denied = True
                result.failed += 1
                result.add_note(f"{drive}: Shell returned 0x{hr_u:08X} (bin may require admin or was busy)")
            elif freed or removed:
                result.add_note(f"{drive}: emptied {removed:,} item(s), recovered {freed:,} bytes")


# ---------------------------------------------------------------------------
# Registry MRU cleaning
# ---------------------------------------------------------------------------

def _clean_mru_key_values(key_handle, result: TaskResult, dry_run: bool, preserve_names: set[str]) -> None:
    # Collect value names first so deletions never shift enumeration indices
    names: list[tuple[str, int, object]] = []
    i = 0
    while True:
        try:
            name, val, vtype = winreg.EnumValue(key_handle, i)
            names.append((name, vtype, val))
            i += 1
        except OSError:
            break

    touched = False
    for name, vtype, val in names:
        lname = name.lower()
        if name in preserve_names or lname in ("mrulist", "mrulistex"):
            continue
        if dry_run:
            result.registry_items += 1
        else:
            try:
                winreg.DeleteValue(key_handle, name)
                result.registry_items += 1
                touched = True
            except PermissionError:
                result.failed += 1
            except OSError:
                result.failed += 1

    # Reset MRU ordering value so Explorer treats the list as empty
    if not dry_run:
        for mru_name in ("MRUList", "MRUListEx"):
            if mru_name in preserve_names:
                continue
            try:
                existing = winreg.QueryValueEx(key_handle, mru_name)
            except OSError:
                continue
            try:
                if mru_name == "MRUListEx":
                    winreg.SetValueEx(key_handle, mru_name, 0, winreg.REG_BINARY, b"\xff\xff\xff\xff")
                else:
                    winreg.SetValueEx(key_handle, mru_name, 0, winreg.REG_SZ, "")
            except OSError:
                pass


def handle_registry_mru(task: Task, ctx, result: TaskResult) -> None:
    ctx.check_pause()
    preserve = set(task.params.get("preserve", []))
    # Each entry: (hive_int, subkey_str, recurse_one_level_bool)
    for hive, subkey, recurse_one_level in task.params.get("keys", []):
        if ctx.should_cancel():
            return
        access = winreg.KEY_READ | winreg.KEY_WRITE
        try:
            with winreg.OpenKey(hive, subkey, 0, access) as k:
                _clean_mru_key_values(k, result, ctx.dry_run, preserve)
                if recurse_one_level:
                    # Enumerate subkey names first
                    subnames: list[str] = []
                    i = 0
                    while True:
                        try:
                            subnames.append(winreg.EnumKey(k, i))
                            i += 1
                        except OSError:
                            break
                    for sn in subnames:
                        if ctx.should_cancel():
                            break
                        try:
                            with winreg.OpenKey(k, sn, 0, access) as sk:
                                _clean_mru_key_values(sk, result, ctx.dry_run, preserve)
                        except PermissionError:
                            result.failed += 1
                        except OSError:
                            pass
        except PermissionError:
            result.access_denied = True
            result.add_note(f"Access denied on {subkey} (run as Administrator)")
        except OSError:
            # Key does not exist - normal on most machines
            pass


def handle_custom_registry(task: Task, ctx, result: TaskResult) -> None:
    ctx.check_pause()
    for raw in ctx.settings.custom_registry_keys:
        if ctx.should_cancel():
            break
        raw = raw.strip()
        if not raw or raw.startswith("#"):
            continue
        parsed = parse_reg_path(raw)
        if not parsed:
            result.add_note(f"Unsupported hive in custom entry: {raw}")
            continue
        hive, sub = parsed
        if not sub:
            result.add_note(f"Refusing to clear an entire root hive: {raw}")
            continue
        try:
            with winreg.OpenKey(hive, sub, 0, winreg.KEY_READ | winreg.KEY_WRITE) as k:
                # Clear all non-internal values under explicitly user-supplied custom key
                names: list[str] = []
                i = 0
                while True:
                    try:
                        n, _, _ = winreg.EnumValue(k, i)
                        names.append(n)
                        i += 1
                    except OSError:
                        break
                for n in names:
                    if ctx.dry_run:
                        result.registry_items += 1
                    else:
                        try:
                            winreg.DeleteValue(k, n)
                            result.registry_items += 1
                        except OSError:
                            result.failed += 1
        except PermissionError:
            result.access_denied = True
            result.add_note(f"Access denied: {raw} (Administrator may be required)")
        except OSError:
            pass


# ---------------------------------------------------------------------------
# Custom directories / files
# ---------------------------------------------------------------------------

def handle_custom_dirs(task: Task, ctx, result: TaskResult) -> None:
    ctx.check_pause()
    dirs_to_clean: list[str] = []
    files_to_clean: list[str] = []
    for raw in ctx.settings.custom_dirs:
        entry = raw.strip().strip('"')
        if not entry or entry.startswith("#"):
            continue
        parent, leaf = os.path.split(entry)
        has_wildcard = any(ch in leaf for ch in "*?[")
        if has_wildcard:
            from .safety import expand_file_patterns
            matched, denied = expand_file_patterns(entry)
            files_to_clean.extend(matched)
            if denied:
                result.access_denied = True
            continue
        st, code = safe_lstat(entry)
        if st is None:
            if code == "denied":
                result.access_denied = True
                result.add_note(f"Access denied: {entry}")
            else:
                result.add_note(f"Custom path not found: {entry}")
            continue
        import stat as statmod
        from .safety import is_reparse_stat
        if is_reparse_stat(st):
            result.add_note(f"Skipped junction/symlink custom path for safety: {entry}")
            continue
        if statmod.S_ISDIR(st.st_mode):
            dirs_to_clean.append(entry)
        else:
            files_to_clean.append(entry)

    if dirs_to_clean:
        ctx.clean_dir_roots(result, dirs_to_clean)
    if files_to_clean and not ctx.should_cancel():
        ctx.clean_specific_files(result, files_to_clean)


# ---------------------------------------------------------------------------
# Browser SQLite databases
# ---------------------------------------------------------------------------

def _count_sqlite_removable(db_path: str, special_kind: str, keep_domains: list[str]) -> tuple[int, str]:
    """Read-only count of records a SQLite task would remove (for accurate Preview badges)."""
    import sqlite3
    from pathlib import Path
    uri = Path(os.path.abspath(db_path)).as_uri() + "?mode=ro"
    try:
        conn = sqlite3.connect(uri, uri=True, timeout=2.0)
        try:
            conn.execute("PRAGMA query_only=ON")
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if special_kind in ("chromium_cookies", "firefox_cookies"):
                tbl = "cookies" if "cookies" in tables else ("moz_cookies" if "moz_cookies" in tables else "")
                col = "host_key" if tbl == "cookies" else "host"
                if not tbl:
                    return 0, ""
                hosts = [r[0] or "" for r in conn.execute(f'SELECT {col} FROM "{tbl}"')]
                keep = clean_domain_list(keep_domains)
                rem = sum(1 for h in hosts if not (keep and sqlite_clean.domain_is_kept(h, keep)))
                kept = len(hosts) - rem
                return rem, f"{rem:,} cookies would be removed, {kept:,} kept (whitelist)"
            if special_kind == "chromium_history":
                n = 0
                for t in ("urls", "visits", "visit_source", "content_annotations", "keyword_search_terms", "segment_usage", "segments", "typed_urls"):
                    if t in tables:
                        n += int(conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0])
                return n, f"~{n:,} history records would be removed (download list, bookmarks, passwords untouched)"
            if special_kind == "chromium_downloads":
                n = int(conn.execute("SELECT COUNT(*) FROM downloads").fetchone()[0]) if "downloads" in tables else 0
                return n, f"{n:,} download list entries would be cleared (files on disk kept)"
            if special_kind == "firefox_history":
                n = int(conn.execute("SELECT COUNT(*) FROM moz_historyvisits").fetchone()[0]) if "moz_historyvisits" in tables else 0
                return n, f"{n:,} browsing visits would be removed (bookmarks preserved)"
        finally:
            conn.close()
    except Exception:
        pass
    return 0, ""


def handle_sqlite_task(task: Task, ctx, result: TaskResult) -> None:
    ctx.check_pause()
    browser_name = task.params.get("browser_name", "Browser")
    running = get_process_names_running(task.processes)
    if running and not ctx.dry_run:
        result.skipped_reason = f"{browser_name} running"
        result.add_note(
            f"{browser_name} is running ({', '.join(running[:3])}). Close it completely (including system tray "
            "background mode) to clean cookies/history safely. In the GUI use the 'Close Apps' prompt or Maintenance tab."
        )
        return

    db_paths = task.params.get("db_paths", [])
    existing = [p for p in db_paths if safe_lstat(p)[0] is not None]

    if ctx.dry_run:
        total_db_size = sum(safe_lstat(p)[0].st_size for p in existing if safe_lstat(p)[0] is not None)
        if running:
            result.add_note(f"{browser_name} is currently running - close it before a real clean so databases can be updated safely.")
        total_records = 0
        described = False
        for p in existing:
            n, desc = _count_sqlite_removable(p, task.special, ctx.settings.keep_cookie_domains)
            total_records += n
            if desc:
                result.add_note(f"{os.path.basename(os.path.dirname(p))}: {desc}")
                described = True
        result.records_found = total_records
        result.found_files = total_records  # backward compat for older UI paths
        result.add_note(
            f"{len(existing)} database(s) found ({total_db_size / 1048576:.1f} MB on disk). "
            "Cleaning deletes only the targeted rows and compacts the database; exact bytes freed are reported after cleaning."
        )
        if not described and not existing:
            result.skipped_reason = "No databases found"
        return

    if task.special == "chromium_cookies":
        mutate = sqlite_clean.chromium_cookies_mutate(ctx.settings.keep_cookie_domains)
    elif task.special == "chromium_history":
        mutate = sqlite_clean.chromium_history_mutate(include_downloads=False)
    elif task.special == "chromium_downloads":
        mutate = sqlite_clean.chromium_downloads_mutate()
    elif task.special == "firefox_cookies":
        mutate = sqlite_clean.firefox_cookies_mutate(ctx.settings.keep_cookie_domains)
    elif task.special == "firefox_history":
        mutate = sqlite_clean.firefox_history_mutate()
    else:
        return

    total_affected = 0
    cleaned_dbs = 0
    for db_path in existing:
        if ctx.should_cancel():
            break
        ctx.check_pause()
        ok, affected, freed, msg = sqlite_clean.edit_sqlite_database(db_path, mutate)
        if ok:
            total_affected += affected
            cleaned_dbs += 1
            result.deleted_bytes += freed
            result.deleted_files += 1  # count compacted DB files for UI; records tracked separately
            result.add_note(f"{os.path.basename(os.path.dirname(db_path))} / {os.path.basename(db_path)}: {msg} (compacted; {freed:,} bytes freed)")
        else:
            result.failed += 1
            result.add_note(f"Failed on {db_path}: {msg}")

    result.records_removed = total_affected
    result.found_files = cleaned_dbs
    if cleaned_dbs == 0 and not existing:
        result.skipped_reason = "No databases found"


# ---------------------------------------------------------------------------
# pnpm store prune (NEVER raw-delete pnpm store due to NTFS hardlinks!)
# ---------------------------------------------------------------------------

def handle_pnpm_prune(task: Task, ctx, result: TaskResult) -> None:
    ctx.check_pause()
    exe = shutil.which("pnpm") or shutil.which("pnpm.cmd")
    if not exe:
        result.skipped_reason = "pnpm not on PATH"
        return
    if ctx.dry_run:
        result.add_note("Will run 'pnpm store prune' to safely remove unreferenced packages from the pnpm store (pnpm store uses hardlinks, so raw folder deletion is intentionally never used).")
        return

    free_before = free_disk_space_bytes(os.path.expanduser("~"))
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        cp = subprocess.run(
            [exe, "store", "prune"],
            capture_output=True, text=True, timeout=300, creationflags=creationflags,
            env=clean_child_env(),
        )
        free_after = free_disk_space_bytes(os.path.expanduser("~"))
        gained = max(0, free_after - free_before)
        result.deleted_bytes += gained
        tail = (cp.stdout or cp.stderr or "").strip().splitlines()[-3:]
        result.add_note("pnpm store prune completed" + (f": {' | '.join(tail)}" if tail else "."))
        if cp.returncode != 0:
            result.failed += 1
    except subprocess.TimeoutExpired:
        result.failed += 1
        result.add_note("pnpm store prune timed out after 5 minutes")
    except OSError as exc:
        result.failed += 1
        result.add_note(f"Could not run pnpm store prune: {exc}")


HANDLERS = {
    "recycle_bin": handle_recycle_bin,
    "registry_mru": handle_registry_mru,
    "custom_registry": handle_custom_registry,
    "custom_dirs": handle_custom_dirs,
    "chromium_cookies": handle_sqlite_task,
    "chromium_history": handle_sqlite_task,
    "chromium_downloads": handle_sqlite_task,
    "firefox_cookies": handle_sqlite_task,
    "firefox_history": handle_sqlite_task,
    "pnpm_prune": handle_pnpm_prune,
}
