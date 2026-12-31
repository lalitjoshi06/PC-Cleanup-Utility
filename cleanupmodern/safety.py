r"""Windows-specific safety primitives.

Key rules enforced throughout CleanUp! Modern:
  * Never follow directory junctions, symbolic links, or other NTFS reparse points.
  * Use \\?\ extended-length paths so deep cache trees (>260 chars) work reliably.
  * Never delete a configured root cache folder itself - only its contents.
  * Distinguish access-denied (run as Administrator) from an empty/missing folder.
  * Skip files still in use by applications instead of corrupting them.
"""

from __future__ import annotations

import ctypes
import fnmatch
import os
import time
from ctypes import wintypes
from pathlib import Path
from typing import Callable, Iterator

import psutil

from . import APP_SLUG
from .procenv import clean_env_for_shell

FILE_ATTRIBUTE_REPARSE_POINT = 0x400
MOVEFILE_DELAY_UNTIL_REBOOT = 0x4
DRIVE_FIXED = 3
DRIVE_REMOVABLE = 2
DRIVE_REMOTE = 4

_kernel32 = ctypes.windll.kernel32
_shell32 = ctypes.windll.shell32
_kernel32.MoveFileExW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD]
_kernel32.MoveFileExW.restype = wintypes.BOOL
_kernel32.GetDriveTypeW.argtypes = [wintypes.LPCWSTR]
_kernel32.GetDriveTypeW.restype = wintypes.UINT
_kernel32.GetDiskFreeSpaceExW.argtypes = [
    wintypes.LPCWSTR,
    ctypes.POINTER(ctypes.c_ulonglong),
    ctypes.POINTER(ctypes.c_ulonglong),
    ctypes.POINTER(ctypes.c_ulonglong),
]
_kernel32.GetDiskFreeSpaceExW.restype = wintypes.BOOL


def resource_path(relative: str) -> str:
    """Resolve bundled resource path both in source runs and inside PyInstaller onefile EXEs."""
    import sys
    base = getattr(sys, "_MEIPASS", None)
    if base:
        p = os.path.join(base, relative)
        if os.path.exists(p):
            return p
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(here, relative)


def is_admin() -> bool:
    try:
        return bool(_shell32.IsUserAnAdmin())
    except Exception:
        return False


def norm_path(path: str) -> str:
    expanded = os.path.expanduser(os.path.expandvars(path.strip().strip('"')))
    return os.path.normpath(os.path.abspath(expanded))


def to_long_path(path: str) -> str:
    r"""Convert a normal path to an extended-length path (\\?\...)."""
    p = norm_path(path)
    if p.startswith("\\\\?\\"):
        return p
    if p.startswith("\\\\"):
        return "\\\\?\\UNC\\" + p.lstrip("\\")
    return "\\\\?\\" + p


def display_path(path: str) -> str:
    if path.startswith("\\\\?\\UNC\\"):
        return "\\\\" + path[8:]
    if path.startswith("\\\\?\\"):
        return path[4:]
    return path


def is_reparse_stat(st: os.stat_result) -> bool:
    attrs = getattr(st, "st_file_attributes", 0)
    return bool(attrs & FILE_ATTRIBUTE_REPARSE_POINT)


def safe_lstat(path: str) -> tuple[os.stat_result | None, str]:
    """Return (stat_result, '') or (None, status) where status is 'missing' or 'denied' or error text.

    Unlike os.path.exists(), this distinguishes permission-denied folders from non-existent ones.
    """
    lp = to_long_path(path)
    try:
        return os.lstat(lp), ""
    except PermissionError:
        return None, "denied"
    except FileNotFoundError:
        return None, "missing"
    except OSError as exc:
        if getattr(exc, "winerror", None) in (2, 3):
            return None, "missing"
        if getattr(exc, "winerror", None) == 5:
            return None, "denied"
        return None, str(exc)


def is_real_dir_no_reparse(path: str) -> bool:
    st, _ = safe_lstat(path)
    if st is None:
        return False
    import stat as statmod
    if is_reparse_stat(st):
        return False
    return statmod.S_ISDIR(st.st_mode)


def expand_dir_roots(pattern: str) -> tuple[list[str], bool]:
    """Expand a directory pattern (may contain * or ? components) WITHOUT crossing reparse points.

    Returns (list_of_existing_dir_roots, had_access_denied).
    """
    expanded = norm_path(pattern)
    had_denied = False

    # Only normalise/split after full expansion; preserve drive root.
    drive, tail = os.path.splitdrive(expanded)
    comps = [c for c in tail.split(os.sep) if c]
    if drive and expanded.startswith("\\\\"):
        # UNC share root: \\server\share
        parts = expanded.split("\\")
        base = "\\".join(parts[:4]) + "\\"
        comps = [c for c in parts[4:] if c]
        current = [base]
    elif drive:
        current = [drive + "\\"]
    else:
        current = [os.getcwd()]

    n = len(comps)
    for idx, comp in enumerate(comps):
        is_last = idx == n - 1
        next_list: list[str] = []
        if "*" in comp or "?" in comp or "[" in comp:
            for base in current:
                try:
                    with os.scandir(to_long_path(base)) as it:
                        entries = list(it)
                except PermissionError:
                    had_denied = True
                    continue
                except OSError:
                    continue
                for e in entries:
                    try:
                        if not fnmatch.fnmatch(os.path.normcase(e.name), os.path.normcase(comp)):
                            continue
                        st = e.stat(follow_symlinks=False)
                        if is_reparse_stat(st):
                            continue
                        import stat as statmod
                        if not statmod.S_ISDIR(st.st_mode):
                            continue
                        next_list.append(os.path.join(base, e.name))
                    except OSError:
                        continue
        else:
            for base in current:
                candidate = os.path.join(base, comp)
                if is_last:
                    if is_real_dir_no_reparse(candidate):
                        next_list.append(candidate)
                    else:
                        # Distinguish denied for caller info
                        _, st_code = safe_lstat(candidate)
                        if st_code == "denied":
                            had_denied = True
                else:
                    next_list.append(candidate)
        current = next_list

    # Deduplicate (case-insensitive) and remove roots nested inside another matched root
    uniq: dict[str, str] = {}
    for r in current:
        key = norm_path(r).lower().rstrip("\\")
        uniq.setdefault(key, norm_path(r))
    ordered = sorted(uniq.values(), key=len)
    filtered: list[str] = []
    for r in ordered:
        rl = r.lower().rstrip("\\") + "\\"
        nested = False
        for kept in filtered:
            kl = kept.lower().rstrip("\\") + "\\"
            if rl.startswith(kl):
                nested = True
                break
        if not nested:
            filtered.append(r)
    return filtered, had_denied


def expand_file_patterns(pattern: str) -> tuple[list[str], bool]:
    """Expand an exact file path or non-recursive glob pattern (files only, never reparse points)."""
    expanded = norm_path(pattern)
    had_denied = False
    parent, leaf = os.path.split(expanded)
    if not parent:
        return [], False

    out: list[str] = []
    if not any(ch in leaf for ch in "*?["):
        st, code = safe_lstat(expanded)
        if st is not None and not is_reparse_stat(st) and os.path.isfile(to_long_path(expanded)):
            out.append(expanded)
        elif code == "denied":
            had_denied = True
        return out, had_denied

    try:
        with os.scandir(to_long_path(parent)) as it:
            for e in it:
                try:
                    if not fnmatch.fnmatch(os.path.normcase(e.name), os.path.normcase(leaf)):
                        continue
                    st = e.stat(follow_symlinks=False)
                    if is_reparse_stat(st) or e.is_dir(follow_symlinks=False):
                        continue
                    out.append(os.path.join(parent, e.name))
                except OSError:
                    continue
    except PermissionError:
        had_denied = True
    except OSError:
        pass
    return out, had_denied


def walk_files_in_dir(
    root: str,
    *,
    min_age_sec: float = 0.0,
    cancel_cb: Callable[[], bool] | None = None,
    stats: dict | None = None,
) -> Iterator[tuple[str, int]]:
    """Yield (long_file_path, size) for regular files under root without following reparse points.

    Never yields the root directory itself. Updates optional stats dict with skipped/denied counters.
    """
    stack: list[str] = [to_long_path(root)]
    now = time.time()
    while stack:
        if cancel_cb and cancel_cb():
            return
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                entries = list(it)
        except PermissionError:
            if stats is not None:
                stats["denied"] = stats.get("denied", 0) + 1
            continue
        except OSError:
            continue

        for e in entries:
            if cancel_cb and cancel_cb():
                return
            try:
                st = e.stat(follow_symlinks=False)
            except OSError:
                if stats is not None:
                    stats["vanished"] = stats.get("vanished", 0) + 1
                continue
            if is_reparse_stat(st):
                if stats is not None:
                    stats["reparse"] = stats.get("reparse", 0) + 1
                continue
            import stat as statmod
            if statmod.S_ISDIR(st.st_mode):
                stack.append(e.path)
            elif statmod.S_ISREG(st.st_mode):
                if min_age_sec > 0 and (now - st.st_mtime) < min_age_sec:
                    if stats is not None:
                        stats["recent"] = stats.get("recent", 0) + 1
                    continue
                yield e.path, st.st_size


def list_subdirs_for_removal(root: str) -> list[str]:
    """Collect non-root subdirectories inside root (deepest first), skipping reparse points."""
    found: list[str] = []
    stack = [(to_long_path(root), 0)]
    while stack:
        cur, depth = stack.pop()
        if depth > 64:
            continue
        try:
            with os.scandir(cur) as it:
                entries = list(it)
        except OSError:
            continue
        for e in entries:
            try:
                st = e.stat(follow_symlinks=False)
                if is_reparse_stat(st):
                    continue
                import stat as statmod
                if statmod.S_ISDIR(st.st_mode):
                    found.append(e.path)
                    stack.append((e.path, depth + 1))
            except OSError:
                continue
    # Deepest paths first so children are removed before parents
    found.sort(key=len, reverse=True)
    return found


def secure_overwrite_file(lp: str, size: int, passes: int) -> bool:
    """Overwrite file content with random bytes before deletion (HDD best-effort).

    Uses os.O_WRONLY (no truncation before writing) so clusters get overwritten.
    """
    if size <= 0 or passes <= 0:
        return True
    try:
        fd = os.open(lp, os.O_WRONLY | os.O_BINARY if hasattr(os, "O_BINARY") else os.O_WRONLY)
        try:
            chunk_size = 1024 * 1024
            for p in range(passes):
                os.lseek(fd, 0, os.SEEK_SET)
                remaining = size
                while remaining > 0:
                    n = min(chunk_size, remaining)
                    buf = os.urandom(n)
                    written = os.write(fd, buf)
                    remaining -= written
                try:
                    os.fsync(fd)
                except OSError:
                    pass
        finally:
            os.close(fd)
        return True
    except OSError:
        return False


def schedule_reboot_delete(lp: str) -> bool:
    """Ask Windows Session Manager to delete a file at next boot before drivers load (admin required)."""
    try:
        return bool(_kernel32.MoveFileExW(lp, None, MOVEFILE_DELAY_UNTIL_REBOOT))
    except Exception:
        return False


def free_disk_space_bytes(path: str = "C:\\") -> int:
    free_avail = ctypes.c_ulonglong(0)
    total = ctypes.c_ulonglong(0)
    total_free = ctypes.c_ulonglong(0)
    try:
        ok = _kernel32.GetDiskFreeSpaceExW(norm_path(path), ctypes.byref(free_avail), ctypes.byref(total), ctypes.byref(total_free))
        return int(free_avail.value) if ok else 0
    except Exception:
        return 0


def get_logical_drives(include_removable: bool = False, include_remote: bool = False) -> list[str]:
    drives: list[str] = []
    bitmask = _kernel32.GetLogicalDrives()
    for i in range(26):
        if bitmask & (1 << i):
            letter = chr(ord("A") + i)
            root = f"{letter}:\\"
            dt = _kernel32.GetDriveTypeW(root)
            if dt == DRIVE_FIXED:
                drives.append(root)
            elif dt == DRIVE_REMOVABLE and include_removable:
                drives.append(root)
            elif dt == DRIVE_REMOTE and include_remote:
                drives.append(root)
    return drives


def get_process_names_running(target_names: list[str]) -> list[str]:
    """Return sorted list of matching process names currently running (case-insensitive)."""
    if not target_names:
        return []
    wanted = {n.lower() for n in target_names}
    found: set[str] = set()
    for p in psutil.process_iter(["name"]):
        try:
            n = p.info.get("name")
            if n and n.lower() in wanted:
                found.add(n)
        except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
            continue
    return sorted(found)


def _pids_for_names(target_names: list[str]) -> set[int]:
    wanted = {n.lower() for n in target_names}
    pids: set[int] = set()
    for p in psutil.process_iter(["name"]):
        try:
            n = p.info.get("name")
            if n and n.lower() in wanted and p.pid != os.getpid():
                pids.add(p.pid)
        except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
            continue
    return pids


def close_processes_gracefully(target_names: list[str], timeout_sec: float = 12.0) -> tuple[list[str], bool]:
    """Post WM_CLOSE to top-level windows of target processes (graceful close, like clicking X).

    Returns (still_running_names, any_closed).
    Never force-kills processes.
    """
    import win32gui
    import win32con
    import win32process

    pids = _pids_for_names(target_names)
    if not pids:
        return [], False

    def _cb(hwnd, _):
        try:
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            if pid in pids and win32gui.IsWindowVisible(hwnd):
                win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
        except Exception:
            pass
        return True

    try:
        win32gui.EnumWindows(_cb, None)
    except Exception:
        pass

    deadline = time.time() + max(1.0, timeout_sec)
    while time.time() < deadline:
        still = get_process_names_running(target_names)
        if not still:
            return [], True
        time.sleep(0.25)
    still = get_process_names_running(target_names)
    return still, True


def elevate_current_process(extra_args: list[str] | None = None) -> bool:
    """Relaunch this executable (or source script) with UAC elevation (ShellExecute 'runas')."""
    import sys
    params_list = list(extra_args) if extra_args is not None else list(sys.argv[1:])
    if not getattr(sys, "frozen", False):
        script_arg = sys.argv[0] if sys.argv and sys.argv[0] else str(Path(__file__).resolve().parent.parent / "run.py")
        if script_arg.lower().endswith(".py") or script_arg.lower().endswith(".pyw"):
            params_list = [os.path.abspath(script_arg)] + params_list
        else:
            params_list = [str(Path(__file__).resolve().parent.parent / "run.py")] + params_list
    params = subprocess_list_to_cmdline(params_list)
    cwd = os.getcwd()
    try:
        with clean_env_for_shell():
            rc = _shell32.ShellExecuteW(None, "runas", sys.executable, params, cwd, 1)
        return rc > 32
    except Exception:
        return False


def subprocess_list_to_cmdline(args: list[str]) -> str:
    """Quote argument list safely for a single Windows command-line string."""
    out: list[str] = []
    for a in args:
        if not a:
            out.append('""')
            continue
        if " " not in a and "\t" not in a and '"' not in a:
            out.append(a)
            continue
        # Standard Windows argv quoting
        res = '"'
        backslashes = 0
        for ch in a:
            if ch == "\\":
                backslashes += 1
            elif ch == '"':
                res += "\\" * (backslashes * 2 + 1) + '"'
                backslashes = 0
            else:
                res += "\\" * backslashes + ch
                backslashes = 0
        res += "\\" * (backslashes * 2) + '"'
        out.append(res)
    return " ".join(out)


def cli_command_base(prefer_windowless: bool = True) -> list[str]:
    """Return argv prefix for invoking our CLI in Run keys / Scheduled Tasks.

    Frozen: prefers CleanUpModernCLI.exe next to the running EXE, falls back to sys.executable.
    Source: [pythonw.exe, run.py] (or python.exe when prefer_windowless=False).
    """
    import sys
    if getattr(sys, "frozen", False):
        exe = Path(sys.executable)
        cli_candidate = exe.with_name("CleanUpModernCLI.exe")
        if cli_candidate.exists():
            return [str(cli_candidate)]
        return [str(exe)]
    py = Path(sys.executable)
    pyw = py.with_name("pythonw.exe")
    script = Path(__file__).resolve().parent.parent / "run.py"
    if prefer_windowless and pyw.exists():
        return [str(pyw), str(script)]
    return [str(py), str(script)]
