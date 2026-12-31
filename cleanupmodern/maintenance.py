"""Explicit, user-initiated Windows maintenance helpers and automation setup.

Nothing in this module runs automatically as part of a normal cleanup task.
Each action requires a deliberate click in the GUI Maintenance tab (with confirmation)
or an explicit CLI flag (--schedule, --unschedule, --autorun).
"""

from __future__ import annotations

import ctypes
import os
import subprocess
import tempfile
import time
import winreg
from datetime import datetime
from pathlib import Path
from typing import Callable

from . import APP_SLUG
from .safety import is_admin, cli_command_base
from .procenv import clean_child_env


CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE_NAME = APP_SLUG
DEFAULT_TASK_NAME = "CleanUpModern-AutoClean"


def run_command_streaming(
    argv: list[str],
    on_line: Callable[[str], None] | None = None,
    timeout_sec: int = 1800,
    cancel_check: Callable[[], bool] | None = None,
) -> tuple[int, str]:
    """Run a command without a console window and stream decoded output lines.

    Returns (returncode, tail_text). Never uses shell=True.
    """
    tail: list[str] = []
    try:
        proc = subprocess.Popen(
            argv,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            creationflags=CREATE_NO_WINDOW,
            env=clean_child_env(),
        )
    except OSError as exc:
        msg = f"Failed to start {argv[0]}: {exc}"
        if on_line:
            on_line(msg)
        return -1, msg

    start = time.time()
    assert proc.stdout is not None
    stdout_pipe = proc.stdout
    # Read incrementally; use a reader thread to avoid pipe deadlock on Windows
    import threading
    import queue

    q: queue.Queue[str | None] = queue.Queue()

    def _reader():
        try:
            for raw in iter(stdout_pipe.readline, b""):
                if not raw:
                    break
                text = raw.decode("utf-8", errors="replace").rstrip("\r\n")
                q.put(text)
        except Exception:
            pass
        finally:
            q.put(None)

    t = threading.Thread(target=_reader, daemon=True)
    t.start()

    try:
        finished_stream = False
        while True:
            if cancel_check and cancel_check():
                try:
                    proc.terminate()
                except OSError:
                    pass
                try:
                    proc.wait(timeout=3)
                except Exception:
                    try:
                        proc.kill()
                    except OSError:
                        pass
                    try:
                        proc.wait(timeout=2)
                    except Exception:
                        pass
                if on_line:
                    on_line("[Cancelled by user]")
                return -2, "\n".join(tail[-10:])

            if time.time() - start > timeout_sec:
                try:
                    proc.kill()
                    proc.wait(timeout=5)
                except Exception:
                    pass
                if on_line:
                    on_line(f"[Timed out after {timeout_sec // 60} minutes]")
                return -3, "\n".join(tail[-10:])

            try:
                item = q.get(timeout=0.2)
                if item is None:
                    finished_stream = True
                else:
                    tail.append(item)
                    if len(tail) > 40:
                        tail.pop(0)
                    if on_line:
                        on_line(item)
            except queue.Empty:
                pass

            if finished_stream and proc.poll() is not None:
                break

        rc = proc.wait()
        t.join(timeout=2)
        return rc, "\n".join(tail[-10:])
    finally:
        t.join(timeout=1.5)
        try:
            stdout_pipe.close()
        except OSError:
            pass


def dism_component_cleanup(on_line: Callable[[str], None] | None = None, cancel_check=None) -> tuple[int, str]:
    """Run DISM StartComponentCleanup (without /ResetBase so updates stay uninstallable)."""
    argv = ["dism.exe", "/Online", "/Cleanup-Image", "/StartComponentCleanup"]
    if on_line:
        on_line("Starting DISM component store cleanup (this can take 5-20 minutes)...")
        if not is_admin():
            on_line("NOTE: DISM requires Administrator rights. Please run CleanUp! Modern as Administrator.")
    return run_command_streaming(argv, on_line, timeout_sec=2400, cancel_check=cancel_check)


def flush_dns(on_line: Callable[[str], None] | None = None) -> tuple[int, str]:
    return run_command_streaming(["ipconfig.exe", "/flushdns"], on_line, timeout_sec=30)


def launch_disk_cleanup(system_files: bool = False) -> tuple[bool, str]:
    """Launch Windows Disk Cleanup (cleanmgr.exe) for interactive system cleanup (Windows.old, updates).

    We launch the interactive Disk Cleanup UI so you can pick categories yourself.
    For deep system categories, Windows may prompt for elevation via cleanmgr's own UI flow.
    """
    try:
        env = clean_child_env()
        if system_files and not is_admin():
            # Open normal Disk Cleanup UI; user can choose "Clean up system files" there (triggers UAC).
            subprocess.Popen(["cleanmgr.exe"], creationflags=0, env=env)
            return True, "Launched Windows Disk Cleanup. Click 'Clean up system files' inside it for Windows Update / previous installation cleanup."
        subprocess.Popen(["cleanmgr.exe"], creationflags=0, env=env)
        return True, "Launched Windows Disk Cleanup (cleanmgr.exe). Review categories before confirming; for system cleanup choose 'Clean up system files'."
    except OSError as exc:
        return False, f"Could not start cleanmgr.exe: {exc}"


def restart_explorer() -> tuple[bool, str]:
    """Gracefully restart Windows Explorer so MRU lists and thumbnail/icon caches refresh.

    Critical: Explorer is a long-lived shell that parents every desktop double-click
    and Start Menu launch. It must receive a clean environment (never our PyInstaller
    _PYI_* / _MEI / TCL_LIBRARY variables), otherwise every PyInstaller app launched
    from the desktop breaks once our temp folder is deleted.
    """
    env = clean_child_env()
    no_win = CREATE_NO_WINDOW
    try:
        # Ask Explorer to exit cleanly first; do not force-kill unless it is still running.
        subprocess.run(["taskkill.exe", "/IM", "explorer.exe"], capture_output=True, timeout=10, creationflags=no_win, env=env)
        time.sleep(1.5)
        cp = subprocess.run(["tasklist.exe", "/FI", "IMAGENAME eq explorer.exe", "/NH"], capture_output=True, text=True, timeout=10, creationflags=no_win, env=env)
        still_running = "explorer.exe" in (cp.stdout or "").lower()
        if still_running:
            # Last resort: Explorer did not exit cleanly.
            subprocess.run(["taskkill.exe", "/F", "/IM", "explorer.exe"], capture_output=True, timeout=10, creationflags=no_win, env=env)
            time.sleep(0.5)
            cp2 = subprocess.run(["tasklist.exe", "/FI", "IMAGENAME eq explorer.exe", "/NH"], capture_output=True, text=True, timeout=10, creationflags=no_win, env=env)
            still_running = "explorer.exe" in (cp2.stdout or "").lower()

        if not still_running:
            subprocess.Popen(["explorer.exe"], creationflags=0, env=clean_child_env())
        return True, "Windows Explorer restarted. Taskbar and File Explorer windows will refresh."
    except Exception as exc:
        try:
            cp = subprocess.run(["tasklist.exe", "/FI", "IMAGENAME eq explorer.exe", "/NH"], capture_output=True, text=True, timeout=10, creationflags=no_win, env=clean_child_env())
            if "explorer.exe" not in (cp.stdout or "").lower():
                subprocess.Popen(["explorer.exe"], creationflags=0, env=clean_child_env())
        except Exception:
            pass
        return False, f"Explorer restart encountered an issue: {exc}"


def _format_autorun_cmd(extra: list[str]) -> str:
    base = cli_command_base(prefer_windowless=True)
    return subprocess.list2cmdline(base + extra)


def get_autorun_state() -> tuple[bool, str]:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_QUERY_VALUE) as k:
            val, _ = winreg.QueryValueEx(k, RUN_VALUE_NAME)
            return True, str(val)
    except OSError:
        return False, ""


def set_autorun(enabled: bool, preset: str | None = None) -> tuple[bool, str]:
    """Add or remove per-user Run key for silent AutoRun at logon (modern version of -AutoRun)."""
    try:
        extra = ["--auto"]
        if preset:
            extra += ["--preset", preset]
        cmd = _format_autorun_cmd(extra)
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE | winreg.KEY_QUERY_VALUE) as k:
            if enabled:
                winreg.SetValueEx(k, RUN_VALUE_NAME, 0, winreg.REG_SZ, cmd)
            else:
                try:
                    winreg.DeleteValue(k, RUN_VALUE_NAME)
                except FileNotFoundError:
                    pass
        return True, ("Enabled logon AutoRun: " + cmd) if enabled else "Disabled logon AutoRun."
    except OSError as exc:
        return False, f"Registry error: {exc}"


def build_task_xml(command: str, arguments: str, time_str: str, every: str) -> str:
    """Build Task Scheduler 2.0 XML (UTF-16 import) - avoids all /TR quote-escaping pitfalls."""
    from xml.sax.saxutils import escape
    if every.lower() == "weekly":
        sched_block = (
            "<ScheduleByWeek><DaysOfWeek>"
            "<Monday /><Tuesday /><Wednesday /><Thursday /><Friday /><Saturday /><Sunday />"
            "</DaysOfWeek><WeeksInterval>1</WeeksInterval></ScheduleByWeek>"
        )
    else:
        sched_block = "<ScheduleByDay><DaysInterval>1</DaysInterval></ScheduleByDay>"

    run_level = "HighestAvailable" if is_admin() else "LeastPrivilege"
    start_boundary = f"{datetime.now().strftime('%Y-%m-%d')}T{escape(time_str)}:00"
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>CleanUp! Modern automatic disk cleanup (--auto uses saved GUI preset/selection).</Description>
    <Author>CleanUp! Modern</Author>
  </RegistrationInfo>
  <Triggers>
    <CalendarTrigger>
      <StartBoundary>{start_boundary}</StartBoundary>
      <Enabled>true</Enabled>
      {sched_block}
    </CalendarTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>{run_level}</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <IdleSettings><StopOnIdleEnd>false</StopOnIdleEnd><RestartOnIdle>false</RestartOnIdle></IdleSettings>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
    <RunOnlyIfIdle>false</RunOnlyIfIdle>
    <WakeToRun>false</WakeToRun>
    <ExecutionTimeLimit>PT2H</ExecutionTimeLimit>
    <Priority>7</Priority>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{escape(command)}</Command>
      <Arguments>{escape(arguments)}</Arguments>
    </Exec>
  </Actions>
</Task>
"""


def manage_scheduled_task(
    create: bool,
    task_name: str = DEFAULT_TASK_NAME,
    time_str: str = "03:30",
    every: str = "daily",
) -> tuple[bool, str]:
    """Create/update or remove a Scheduled Task that runs CleanUp! Modern --auto via XML."""
    if not create:
        cp = subprocess.run(
            ["schtasks.exe", "/Delete", "/TN", task_name, "/F"],
            capture_output=True, text=True, timeout=30, creationflags=CREATE_NO_WINDOW,
            env=clean_child_env(),
        )
        ok = cp.returncode == 0
        msg = (cp.stdout or cp.stderr).strip()
        return ok, msg or ("Removed scheduled task." if ok else "Could not remove scheduled task.")

    every_norm = "weekly" if str(every).lower().startswith("w") else "daily"
    base = cli_command_base(prefer_windowless=False)
    command = base[0]
    args_str = subprocess.list2cmdline(base[1:] + ["--auto"])
    xml_text = build_task_xml(command, args_str, time_str, every_norm)

    xml_path = Path(tempfile.gettempdir()) / f"cum_task_{os.getpid()}.xml"
    try:
        xml_path.write_text(xml_text, encoding="utf-16")
        cmd = ["schtasks.exe", "/Create", "/TN", task_name, "/XML", str(xml_path), "/F"]
        cp = subprocess.run(cmd, capture_output=True, text=True, timeout=30, creationflags=CREATE_NO_WINDOW, env=clean_child_env())
        ok = cp.returncode == 0
        msg = (cp.stdout or cp.stderr).strip()
        if ok:
            msg = f"Scheduled task '{task_name}' saved: runs {command} --auto ({every_norm} at {time_str})."
        elif not msg:
            msg = f"schtasks failed with exit code {cp.returncode}."
        return ok, msg
    except OSError as exc:
        return False, f"Could not create scheduled task XML: {exc}"
    finally:
        try:
            xml_path.unlink(missing_ok=True)
        except OSError:
            pass
