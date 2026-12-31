"""Smart entry-point dispatcher for both EXEs and source runs.

Modes supported (mirroring original CleanUp! and adding modern flags):
  CleanUpModern.exe                      -> GUI (dark CustomTkinter window)
  CleanUpModern.exe --dry-run ...        -> forwards to CleanUpModernCLI.exe if alongside, else runs CLI
  CleanUpModernCLI.exe                   -> CLI (defaults to safe Preview unless --yes/--auto)
  -demo / --dry-run / --preview          -> Preview mode (nothing deleted)
  -AutoRun / --auto                      -> Silent cleanup, no UI or console prompts
  -help / --help / /?                    -> Help text
"""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
from pathlib import Path

from .procenv import clean_child_env, sanitize_own_environment

ERROR_ALREADY_EXISTS = 183


def _normalize_legacy_args(argv: list[str]) -> list[str]:
    out: list[str] = []
    for a in argv:
        if a in ("-help", "/help", "/?"):
            out.append("--help")
        elif a in ("-demo",):
            out.append("--dry-run")
        elif a in ("-AutoRun", "-autorun"):
            out.append("--auto")
        else:
            out.append(a)
    return out


def _ensure_console_attached() -> bool:
    """For windowed EXEs invoked from cmd/PowerShell with CLI args, attach to parent console."""
    try:
        # ATTACH_PARENT_PROCESS = -1 (0xFFFFFFFF)
        ok = ctypes.windll.kernel32.AttachConsole(ctypes.c_uint32(0xFFFFFFFF))
        if ok:
            # Reopen standard streams to CONOUT$/CONIN$
            try:
                sys.stdout = open("CONOUT$", "w", encoding="utf-8", buffering=1)
                sys.stderr = open("CONOUT$", "w", encoding="utf-8", buffering=1)
            except OSError:
                pass
            return True
    except Exception:
        pass
    return False


def _write_bytes_to_std_handle(data: bytes, stderr: bool = False) -> bool:
    """Write raw bytes to our process's STD_OUTPUT_HANDLE / STD_ERROR_HANDLE via WriteFile.

    Works inside PyInstaller --windowed builds where CRT fds 1/2 are closed and sys.stdout
    is None, as long as the caller redirected our handles (pipes / files).
    """
    if not data:
        return True
    try:
        kernel32 = ctypes.windll.kernel32
        handle_id = ctypes.c_uint32(0xFFFFFFF4 if stderr else 0xFFFFFFF5)  # DWORD(-12) / DWORD(-11)
        h = kernel32.GetStdHandle(handle_id)
        if not h or h == ctypes.c_void_p(-1).value:
            return False
        written = ctypes.c_ulong(0)
        ok = kernel32.WriteFile(ctypes.c_void_p(h), data, len(data), ctypes.byref(written), None)
        return bool(ok)
    except Exception:
        return False


def _emit_captured_output(out_b: bytes, err_b: bytes) -> None:
    """Deliver captured CLI output to caller's pipe/file, or attached interactive console."""
    out_ok = _write_bytes_to_std_handle(out_b, stderr=False)
    err_ok = _write_bytes_to_std_handle(err_b, stderr=True)

    if not out_ok and out_b and sys.stdout is not None:
        try:
            sys.stdout.write(out_b.decode("utf-8", errors="replace"))
            sys.stdout.flush()
            out_ok = True
        except Exception:
            pass
    if not err_ok and err_b and sys.stderr is not None:
        try:
            sys.stderr.write(err_b.decode("utf-8", errors="replace"))
            sys.stderr.flush()
            err_ok = True
        except Exception:
            pass

    if (not out_ok and out_b) or (not err_ok and err_b):
        if _ensure_console_attached():
            try:
                with open("CONOUT$", "wb", buffering=0) as con:
                    if out_b:
                        con.write(out_b)
                    if err_b:
                        con.write(err_b)
                    con.write(b"\r\n")
            except OSError:
                pass


def _forward_to_sibling_cli(sibling: Path, args: list[str]) -> int:
    """Run sibling CleanUpModernCLI.exe without popping a new console window and relay its output."""
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    proc = subprocess.Popen(
        [str(sibling)] + args,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=creationflags,
        env=clean_child_env(),
    )
    out_b, err_b = proc.communicate()
    _emit_captured_output(out_b or b"", err_b or b"")
    return int(proc.returncode)


_MUTEX_HANDLES: list[int] = []


def _try_gui_single_instance() -> bool:
    """Return True if we are the only GUI instance; otherwise focus the existing one and return False."""
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    kernel32.SetLastError(0)
    mutex = kernel32.CreateMutexW(None, False, "Local\\CleanUpModern.GUI.SingleInstance")
    err = ctypes.get_last_error()
    if mutex:
        _MUTEX_HANDLES.append(int(mutex))
    if err == ERROR_ALREADY_EXISTS:
        # Find and bring existing window to front
        try:
            import win32gui
            import win32con

            def _cb(hwnd, _):
                if win32gui.IsWindowVisible(hwnd):
                    title = win32gui.GetWindowText(hwnd)
                    if title.startswith("CleanUp! Modern"):
                        win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
                        try:
                            win32gui.SetForegroundWindow(hwnd)
                        except Exception:
                            pass
                return True

            win32gui.EnumWindows(_cb, None)
        except Exception:
            pass
        ctypes.windll.user32.MessageBoxW(
            None,
            "CleanUp! Modern is already running. Switched to the existing window.",
            "CleanUp! Modern",
            0x40,  # MB_ICONINFORMATION
        )
        return False
    return True


def main(argv: list[str] | None = None) -> int:
    # Remove onefile parent-handoff vars from our live env so UAC relaunches,
    # os.startfile and any third-party spawns never point at our temp _MEI dir.
    sanitize_own_environment()

    raw_args = list(sys.argv[1:] if argv is None else argv)
    args = _normalize_legacy_args(raw_args)

    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
    except Exception:
        pass

    frozen = bool(getattr(sys, "frozen", False))
    exe_stem = Path(sys.executable).stem.lower()
    is_cli_exe = "cli" in exe_stem
    has_cli_args = bool(args)

    # Explicit GUI override flag
    if "--gui" in args:
        args = [a for a in args if a != "--gui"]
        has_cli_args = bool(args)
        force_gui = True
    else:
        force_gui = False

    # Windowed EXE (or pythonw without console) with CLI args:
    # Prefer sibling CleanUpModernCLI.exe so console output works naturally.
    if frozen and not is_cli_exe and has_cli_args and not force_gui:
        sibling = Path(sys.executable).with_name("CleanUpModernCLI.exe")
        if sibling.exists():
            return _forward_to_sibling_cli(sibling, args)
        _ensure_console_attached()

    # CLI execution path
    if is_cli_exe or (has_cli_args and not force_gui):
        from .cli import main as cli_main
        if sys.stdout is None:
            # In-process CLI fallback from a windowed EXE with no sibling CLI
            import io
            buf = io.StringIO()
            err_buf = io.StringIO()
            old_out, old_err = sys.stdout, sys.stderr
            sys.stdout, sys.stderr = buf, err_buf
            try:
                rc = int(cli_main(args))
            finally:
                sys.stdout, sys.stderr = old_out, old_err
            _emit_captured_output(buf.getvalue().encode("utf-8"), err_buf.getvalue().encode("utf-8"))
            return rc
        return int(cli_main(args))

    # Default GUI execution
    if not _try_gui_single_instance():
        return 0

    from .gui import run_gui
    return int(run_gui())
