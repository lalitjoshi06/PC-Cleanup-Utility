"""Browser discovery (Chromium family, Opera, Arc, Firefox) and task construction.

Discovery is live - reads Local State profile lists for Chromium-based browsers and profiles.ini
plus Profiles directories for Firefox, so multi-profile setups are fully supported.
"""

from __future__ import annotations

import configparser
import json
import os
from dataclasses import dataclass, field
from pathlib import Path

from .models import Task
from .safety import is_real_dir_no_reparse, safe_lstat, to_long_path


@dataclass
class ChromiumBrowser:
    key: str
    name: str
    user_data: str                       # env pattern for User Data root
    processes: list[str]
    cache_profile_subdirs: list[str] = field(default_factory=lambda: [
        "Cache",
        "Code Cache",
        "GPUCache",
        "DawnGraphiteCache",
        "DawnWebGPUCache",
        "ShaderCache",
        "GrShaderCache",
        "Media Cache",
    ])
    sw_cache_subdirs: list[str] = field(default_factory=lambda: [
        r"Service Worker\CacheStorage",
        r"Service Worker\ScriptCache",
    ])
    extra_cache_subdirs: list[str] = field(default_factory=lambda: [
        r"Crashpad\reports",
        r"Crashpad\pending",
        "BrowserMetrics",
        "component_crx_cache",
    ])
    # Opera keeps profile data in Roaming and pure cache in Local; override below.
    profile_dir_overrides: list[str] = field(default_factory=list)
    local_cache_dirs: list[str] = field(default_factory=list)


CHROMIUM_BROWSERS: list[ChromiumBrowser] = [
    ChromiumBrowser(
        key="edge",
        name="Microsoft Edge",
        user_data=r"%LOCALAPPDATA%\Microsoft\Edge\User Data",
        processes=["msedge.exe"],
    ),
    ChromiumBrowser(
        key="chrome",
        name="Google Chrome",
        user_data=r"%LOCALAPPDATA%\Google\Chrome\User Data",
        processes=["chrome.exe"],
    ),
    ChromiumBrowser(
        key="brave",
        name="Brave Browser",
        user_data=r"%LOCALAPPDATA%\BraveSoftware\Brave-Browser\User Data",
        processes=["brave.exe"],
    ),
    ChromiumBrowser(
        key="vivaldi",
        name="Vivaldi",
        user_data=r"%LOCALAPPDATA%\Vivaldi\User Data",
        processes=["vivaldi.exe"],
    ),
    ChromiumBrowser(
        key="arc",
        name="Arc Browser",
        user_data=r"%LOCALAPPDATA%\Arc\User Data",
        processes=["Arc.exe"],
    ),
    ChromiumBrowser(
        key="opera",
        name="Opera",
        user_data=r"%APPDATA%\Opera Software\Opera Stable",
        processes=["opera.exe"],
        profile_dir_overrides=[
            r"%APPDATA%\Opera Software\Opera Stable",
            r"%APPDATA%\Opera Software\Opera GX Stable",
        ],
        local_cache_dirs=[
            r"%LOCALAPPDATA%\Opera Software\Opera Stable",
            r"%LOCALAPPDATA%\Opera Software\Opera GX Stable",
        ],
    ),
]


def _expand_dir(pattern: str) -> str:
    return os.path.normpath(os.path.expandvars(os.path.expanduser(pattern)))


def chromium_profile_dirs(spec: ChromiumBrowser) -> tuple[list[str], list[str]]:
    """Return (data_profile_dirs, local_cache_roots) for a Chromium browser."""
    if spec.profile_dir_overrides:
        profiles: list[str] = []
        for p in spec.profile_dir_overrides:
            ep = _expand_dir(p)
            if is_real_dir_no_reparse(ep) and ep not in profiles:
                profiles.append(ep)
        local_roots = [_expand_dir(d) for d in spec.local_cache_dirs]
        local_roots = [d for d in local_roots if is_real_dir_no_reparse(d)]
        return profiles, local_roots

    ud = _expand_dir(spec.user_data)
    profiles: list[str] = []
    local_roots: list[str] = [ud] if is_real_dir_no_reparse(ud) else []

    found: dict[str, str] = {}
    # Read Local State for authoritative profile directory names
    ls_path = os.path.join(ud, "Local State")
    if safe_lstat(ls_path)[0] is not None:
        try:
            with open(to_long_path(ls_path), "r", encoding="utf-8") as f:
                ls = json.load(f)
            info_cache = (ls.get("profile", {}) or {}).get("info_cache", {}) or {}
            if isinstance(info_cache, dict):
                for name in info_cache.keys():
                    cand = os.path.join(ud, str(name))
                    if is_real_dir_no_reparse(cand):
                        found[os.path.normcase(cand)] = cand
        except (OSError, ValueError):
            pass

    # Also scan Default / Profile * / Guest Profile (in case Local State missing or out of date)
    if is_real_dir_no_reparse(ud):
        try:
            with os.scandir(to_long_path(ud)) as it:
                for e in it:
                    try:
                        if e.name == "Default" or e.name.startswith("Profile ") or e.name.startswith("Guest Profile"):
                            st = e.stat(follow_symlinks=False)
                            from .safety import is_reparse_stat
                            if is_reparse_stat(st) or not e.is_dir(follow_symlinks=False):
                                continue
                            found.setdefault(os.path.normcase(e.path), os.path.normpath(e.path))
                    except OSError:
                        continue
        except OSError:
            pass

    profiles = sorted(found.values(), key=lambda s: s.lower())
    return profiles, local_roots


def firefox_profile_dirs() -> tuple[list[str], list[str]]:
    """Return (roaming_profile_dirs, local_cache_dirs) for Firefox profiles.

    Modern Firefox stores profile data (places/cookies) in %APPDATA% and caches in %LOCALAPPDATA%.
    """
    roaming_base = _expand_dir(r"%APPDATA%\Mozilla\Firefox")
    local_base = _expand_dir(r"%LOCALAPPDATA%\Mozilla\Firefox")
    ini_path = os.path.join(roaming_base, "profiles.ini")

    rel_names: list[str] = []
    abs_roaming: list[str] = []
    if safe_lstat(ini_path)[0] is not None:
        try:
            cp = configparser.ConfigParser(interpolation=None)
            cp.read(ini_path, encoding="utf-8")
            for section in cp.sections():
                if section.lower().startswith("profile") and cp.has_option(section, "path"):
                    p = cp.get(section, "path").strip()
                    is_rel = cp.get(section, "IsRelative", fallback="1").strip() != "0"
                    full = os.path.normpath(os.path.join(roaming_base, p)) if is_rel else os.path.normpath(p)
                    if is_rel:
                        rel_names.append(p.replace("/", "\\"))
                    if is_real_dir_no_reparse(full) and full not in abs_roaming:
                        abs_roaming.append(full)
        except (OSError, configparser.Error):
            pass

    # Fallback / supplement: scan Profiles folders directly
    for base in (os.path.join(roaming_base, "Profiles"), os.path.join(local_base, "Profiles")):
        if not is_real_dir_no_reparse(base):
            continue
        try:
            with os.scandir(to_long_path(base)) as it:
                for e in it:
                    try:
                        st = e.stat(follow_symlinks=False)
                        from .safety import is_reparse_stat
                        if is_reparse_stat(st) or not e.is_dir(follow_symlinks=False):
                            continue
                        p = os.path.normpath(e.path)
                        if os.path.normcase(base).startswith(os.path.normcase(roaming_base)):
                            if p not in abs_roaming and is_real_dir_no_reparse(p):
                                abs_roaming.append(p)
                        rel = os.path.join("Profiles", e.name)
                        if rel not in rel_names:
                            rel_names.append(rel)
                    except OSError:
                        continue
        except OSError:
            pass

    # Only include Firefox profiles (heuristic: directory looks like a firefox profile OR has places/extensions)
    roaming_out: list[str] = []
    local_out: list[str] = []
    for p in abs_roaming:
        if any(is_real_dir_no_reparse(os.path.join(p, sub)) for sub in ("bookmarkbackups", "storage", "extensions")) or \
           safe_lstat(os.path.join(p, "prefs.js"))[0] is not None or safe_lstat(os.path.join(p, "places.sqlite"))[0] is not None:
            roaming_out.append(p)
    for rel in rel_names:
        lp = os.path.normpath(os.path.join(local_base, rel))
        if is_real_dir_no_reparse(lp):
            # Verify looks like a firefox local profile
            if safe_lstat(os.path.join(lp, "cache2"))[0] is not None or safe_lstat(os.path.join(lp, "startupCache"))[0] is not None or "Profiles" in lp:
                local_out.append(lp)
    return sorted(set(roaming_out)), sorted(set(local_out))


def build_browser_tasks() -> list[Task]:
    tasks: list[Task] = []

    for spec in CHROMIUM_BROWSERS:
        profiles, local_roots = chromium_profile_dirs(spec)
        if not profiles and not local_roots:
            continue

        pure_dirs: list[str] = []
        sw_dirs: list[str] = []
        extra_dirs: list[str] = []

        cache_roots = list(local_roots)
        # Standard Chromium caches live in profile dirs too (local_roots for Opera is Local cache root)
        for p in profiles:
            if p not in cache_roots and not spec.profile_dir_overrides:
                cache_roots.append(p)
        for cr in cache_roots:
            for sub in spec.cache_profile_subdirs:
                pure_dirs.append(os.path.join(cr, sub))
            for sub in spec.sw_cache_subdirs:
                sw_dirs.append(os.path.join(cr, sub))

        for lr in local_roots:
            for sub in spec.extra_cache_subdirs:
                extra_dirs.append(os.path.join(lr, sub))
        # Also User Data root-level cache dirs
        if not spec.profile_dir_overrides:
            ud = _expand_dir(spec.user_data)
            for sub in spec.extra_cache_subdirs:
                p = os.path.join(ud, sub)
                if p not in extra_dirs:
                    extra_dirs.append(p)

        cookie_files: list[str] = []
        history_files: list[str] = []
        for p in profiles:
            c1 = os.path.join(p, "Network", "Cookies")
            c2 = os.path.join(p, "Cookies")
            # Prefer Network\Cookies on modern Chromium, fallback to root Cookies
            if safe_lstat(c1)[0] is not None:
                cookie_files.append(c1)
            elif safe_lstat(c2)[0] is not None:
                cookie_files.append(c2)
            h = os.path.join(p, "History")
            if safe_lstat(h)[0] is not None and h not in history_files:
                history_files.append(h)
        # Deduplicate cookie files
        cookie_files = list(dict.fromkeys(cookie_files))

        tasks.append(Task(
            id=f"browser.{spec.key}.cache",
            category="Browsers",
            name=f"{spec.name} - Cache",
            description=f"HTTP cache, compiled JavaScript code cache, GPU/shader caches and media cache ({len(profiles)} profile(s)). Pure cache: websites simply reload content on next visit. Bookmarks, passwords, cookies and logins are NOT touched.",
            level=1,
            risk="Cache rebuild",
            dirs=pure_dirs,
            processes=spec.processes,
            params={"browser_name": spec.name},
        ))
        tasks.append(Task(
            id=f"browser.{spec.key}.site_cache",
            category="Browsers",
            name=f"{spec.name} - Site & Service Worker cache",
            description="Offline caches stored by websites & web apps (Service Worker CacheStorage and script cache). Often the largest part of modern browser cache (can be hundreds of MB to GB). Does NOT log you out.",
            level=2,
            risk="Cache rebuild",
            dirs=sw_dirs,
            processes=spec.processes,
            params={"browser_name": spec.name},
        ))
        tasks.append(Task(
            id=f"browser.{spec.key}.extra_cache",
            category="Browsers",
            name=f"{spec.name} - Crash reports & component cache",
            description="Crashpad crash dump files, browser performance metrics and downloaded component installer cache. Regenerated automatically.",
            level=3,
            risk="Safe",
            dirs=extra_dirs,
            processes=spec.processes,
            params={"browser_name": spec.name},
        ))
        if cookie_files:
            tasks.append(Task(
                id=f"browser.{spec.key}.cookies",
                category="Browsers",
                name=f"{spec.name} - Cookies (opt-in)",
                description="Deletes site cookies via safe database copy. You will be SIGNED OUT of websites except domains in your Cookie Keep-List. Browser must be closed. Bookmarks & passwords untouched.",
                level=4,
                risk="Re-sign-in",
                special="chromium_cookies",
                params={"db_paths": cookie_files, "browser_name": spec.name},
                processes=spec.processes,
            ))
        tasks.append(Task(
            id=f"browser.{spec.key}.history",
            category="Browsers",
            name=f"{spec.name} - Browsing history (opt-in)",
            description="Clears browsing history/URL entries from the History database via surgical SQLite rows. Download list, bookmarks, saved passwords and cookies are NOT deleted. Browser must be closed.",
            level=4,
            risk="Privacy",
            special="chromium_history",
            params={"db_paths": history_files, "browser_name": spec.name},
            processes=spec.processes,
        ))
        if history_files:
            tasks.append(Task(
                id=f"browser.{spec.key}.dl_history",
                category="Browsers",
                name=f"{spec.name} - Download history list (opt-in)",
                description="Clears only the list of downloads in your browser (Ctrl+J list). Downloaded files on your disk are NOT touched. Browser must be closed.",
                level=4,
                risk="Privacy",
                special="chromium_downloads",
                params={"db_paths": history_files, "browser_name": spec.name},
                processes=spec.processes,
            ))
        # IndexedDB - strictly opt-in
        idb_dirs = [os.path.join(p, "IndexedDB") for p in profiles]
        tasks.append(Task(
            id=f"browser.{spec.key}.indexeddb",
            category="Browsers",
            name=f"{spec.name} - Web app local storage (IndexedDB, opt-in)",
            description="WARNING: IndexedDB holds local data for web apps (e.g. WhatsApp Web messages, offline SharePoint/OneDrive files, web email drafts). Clearing it can remove offline app data until re-synced from cloud. Does NOT affect bookmarks or passwords. Browser must be fully closed (including tray/background).",
            level=4,
            risk="Heavy",
            dirs=idb_dirs,
            processes=spec.processes,
            params={"browser_name": spec.name, "skip_if_running": True},
        ))

    # Firefox
    ff_roaming, ff_local = firefox_profile_dirs()
    if ff_roaming or ff_local:
        ff_cache_dirs: list[str] = []
        for p in ff_local + ff_roaming:
            for sub in ("cache2", "startupCache", "shader-cache", "jumpListCache"):
                ff_cache_dirs.append(os.path.join(p, sub))
        tasks.append(Task(
            id="browser.firefox.cache",
            category="Browsers",
            name="Mozilla Firefox - Cache",
            description="Clears Firefox page cache (cache2), startup cache, shader cache and jump list cache across all Firefox profiles (stored in both Local and Roaming AppData). Cookies, logins and bookmarks untouched.",
            level=1,
            risk="Cache rebuild",
            dirs=ff_cache_dirs,
            processes=["firefox.exe"],
            params={"browser_name": "Firefox"},
        ))

        places_dbs = [os.path.join(p, "places.sqlite") for p in ff_roaming]
        cookie_dbs = [os.path.join(p, "cookies.sqlite") for p in ff_roaming]
        tasks.append(Task(
            id="browser.firefox.cookies",
            category="Browsers",
            name="Mozilla Firefox - Cookies (opt-in)",
            description="Clears Firefox cookies via safe database copy. Signs you out of sites not in your Cookie Keep-List. Browser must be closed. Bookmarks & saved logins untouched.",
            level=4,
            risk="Re-sign-in",
            special="firefox_cookies",
            params={"db_paths": cookie_dbs, "browser_name": "Firefox"},
            processes=["firefox.exe"],
        ))
        tasks.append(Task(
            id="browser.firefox.history",
            category="Browsers",
            name="Mozilla Firefox - Browsing history (opt-in)",
            description="Removes browsing visits and non-bookmarked URLs from places.sqlite WITHOUT deleting bookmarks (bookmarks also live in places.sqlite, which is why we surgically edit rows rather than deleting the file). Browser must be closed.",
            level=4,
            risk="Privacy",
            special="firefox_history",
            params={"db_paths": places_dbs, "browser_name": "Firefox"},
            processes=["firefox.exe"],
        ))

    # Legacy / shared WinINet cache (still used by Office, legacy Edge IE-mode & Windows components)
    tasks.append(Task(
        id="browser.wininet.cache",
        category="Browsers",
        name="Windows WinINet cache (Office / legacy IE mode)",
        description="Shared Windows internet cache (%LOCALAPPDATA%\\Microsoft\\Windows\\INetCache) still used by Office embedded browsers, WebView/IE compatibility mode and legacy apps.",
        level=1,
        risk="Cache rebuild",
        dirs=[r"%LOCALAPPDATA%\Microsoft\Windows\INetCache"],
        processes=[],
    ))
    return tasks
