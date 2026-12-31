"""Environment hygiene for subprocesses, UAC elevation and shell launches.

PyInstaller --onefile bootloaders export ``_PYI_*`` variables (plus ``TCL_LIBRARY``,
``TK_LIBRARY`` and ``_MEI...`` PATH entries) so their inner Python process can find
the temporary runtime directory (``%TEMP%\\_MEIxxxxxx``). Those variables are only
meant to be read by that specific parent->child bootloader hand-off.

If a frozen process passes its own environment to a long-lived child (for example
``explorer.exe`` when restarting the shell, ``cleanmgr.exe``, PowerShell, or an
elevated copy of itself via ``ShellExecuteW`` / ``os.startfile``), that child keeps
pointing to the parent's temporary ``_MEI`` folder. As soon as the parent exits,
Windows deletes that folder -- and any PyInstaller onefile program subsequently
launched from that child fails before Python even starts with:

    Failed to load Python DLL '...\\_MEIxxxxxx\\python313.dll'.
    LoadLibrary: The specified module could not be found.

``PYINSTALLER_RESET_ENVIRONMENT=1`` is PyInstaller's official switch telling a child
bootloader to ignore inherited parent-onefile state. Combining it with removing
``_PYI_*`` / ``TCL_*`` / ``TK_*`` and stale ``_MEI`` PATH entries prevents both
leaking state to other programs and inheriting a poisoned environment from a
long-lived grandparent process.
"""

from __future__ import annotations

import os
import re
import sys
from contextlib import contextmanager
from typing import Iterator, Mapping

_MEI_DIR_RE = re.compile(r"^_MEI[0-9A-Fa-f]+$")


def _is_mei_entry(entry: str) -> bool:
    """True if a PATH entry lives inside a PyInstaller ``_MEI<hex>`` temp folder."""
    if not entry:
        return False
    norm = entry.replace("/", "\\")
    for part in norm.split("\\"):
        if _MEI_DIR_RE.match(part):
            return True
    return False


def _strip_mei_path(path_value: str, keep_root: str | None = None) -> str:
    """Remove ``_MEI`` folders from a PATH string, optionally keeping our own live one."""
    keep_norm = os.path.normcase(os.path.normpath(keep_root)) if keep_root else None
    out: list[str] = []
    for raw in (path_value or "").split(";"):
        item = raw.strip()
        if not item:
            continue
        if _is_mei_entry(item):
            if keep_norm:
                item_norm = os.path.normcase(os.path.normpath(item))
                if item_norm == keep_norm or item_norm.startswith(keep_norm + os.sep):
                    out.append(item)
                    continue
            continue
        out.append(item)
    return ";".join(out)


def clean_child_env(base: Mapping[str, str] | None = None) -> dict[str, str]:
    """Return a sanitized environment mapping safe to pass to subprocess.Popen/run."""
    src = dict(os.environ if base is None else base)
    result: dict[str, str] = {}
    seen_upper: set[str] = set()

    # Deduplicate case-insensitively on Windows so PATH/PATH collisions never occur.
    for key in sorted(src.keys(), key=lambda k: (k.upper() != "PATH", k != "Path", k)):
        upper = key.upper()
        if upper in seen_upper:
            continue
        seen_upper.add(upper)
        if upper.startswith("_PYI_") or upper in ("TCL_LIBRARY", "TK_LIBRARY"):
            continue
        val = str(src[key])
        if upper == "PATH":
            val = _strip_mei_path(val, keep_root=None)
            key = "Path"
        result[key] = val

    result["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    return result


def _find_path_key(env: Mapping[str, str]) -> str:
    for k in env.keys():
        if k.upper() == "PATH":
            return k
    return "Path"


def sanitize_own_environment() -> None:
    """Scrub our live process environment so ShellExecute/startfile/3rd-party spawns are safe.

    Safe to call once Python is running: PyInstaller's bootloader has already set
    ``sys._MEIPASS`` and loaded Python. ``TCL_LIBRARY``/``TK_LIBRARY`` are left in our
    own environment until Tk initializes (they are stripped from child envs instead).
    """
    for key in list(os.environ.keys()):
        if key.upper().startswith("_PYI_"):
            try:
                del os.environ[key]
            except KeyError:
                pass
    os.environ["PYINSTALLER_RESET_ENVIRONMENT"] = "1"

    path_key = _find_path_key(os.environ)
    keep_root = getattr(sys, "_MEIPASS", None) if getattr(sys, "frozen", False) else None
    os.environ[path_key] = _strip_mei_path(os.environ.get(path_key, ""), keep_root=keep_root)


@contextmanager
def clean_env_for_shell() -> Iterator[None]:
    """Temporarily sanitize ``os.environ`` around ShellExecuteW / os.startfile calls."""
    saved = dict(os.environ)
    try:
        for key in list(os.environ.keys()):
            upper = key.upper()
            if upper.startswith("_PYI_") or upper in ("TCL_LIBRARY", "TK_LIBRARY"):
                try:
                    del os.environ[key]
                except KeyError:
                    pass
        os.environ["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
        path_key = _find_path_key(os.environ)
        os.environ[path_key] = _strip_mei_path(os.environ.get(path_key, ""), keep_root=None)
        yield
    finally:
        for key in list(os.environ.keys()):
            if key not in saved:
                try:
                    del os.environ[key]
                except KeyError:
                    pass
        for key, value in saved.items():
            os.environ[key] = value


def startfile(path: str | os.PathLike) -> None:
    """``os.startfile`` wrapper that never leaks ``_PYI_*`` / Tcl env into Explorer/apps."""
    startfn = getattr(os, "startfile", None)
    if startfn is None:
        raise OSError("os.startfile is only available on Windows")
    with clean_env_for_shell():
        startfn(str(path))
