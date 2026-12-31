"""Full catalog of cleanup tasks for Windows 10/11, modern apps, developer tools and Explorer traces."""

from __future__ import annotations

import os

from .models import Task
from .browsers import build_browser_tasks
from .config import Settings


def _join_many(roots: list[str], subs: list[str]) -> list[str]:
    out: list[str] = []
    for r in roots:
        for s in subs:
            out.append(os.path.join(r, s))
    return out


def build_all_tasks(settings: Settings) -> list[Task]:
    tasks: list[Task] = []
    tasks.extend(build_browser_tasks())

    # -----------------------------------------------------------------------
    # Windows System
    # -----------------------------------------------------------------------
    tasks.append(Task(
        id="win.user_temp",
        category="Windows System",
        name="User temporary files (%TEMP%)",
        description="Files in your user Temp folder (%LOCALAPPDATA%\\Temp). Files currently open by running programs are automatically skipped. Set 'Minimum file age' in Settings to protect very recent temp files.",
        level=1,
        risk="Safe",
        dirs=[r"%TEMP%", r"%LOCALAPPDATA%\Temp"],
    ))
    tasks.append(Task(
        id="win.system_temp",
        category="Windows System",
        name="System temporary files (Windows\\Temp)",
        description="Files in %WINDIR%\\Temp. Files in use by services/installers are skipped. Requires Administrator for full access.",
        level=2,
        risk="Safe",
        requires_admin=True,
        dirs=[r"%WINDIR%\Temp"],
    ))
    tasks.append(Task(
        id="win.recycle_bin",
        category="Windows System",
        name="Recycle Bin (all fixed drives)",
        description="Empties the Recycle Bin using the Windows Shell API without confirmation pop-ups. Empties the entire bin (not filtered by minimum file age). Removable drives excluded unless enabled in Settings.",
        level=2,
        risk="Safe",
        special="recycle_bin",
    ))
    tasks.append(Task(
        id="win.thumb_icon_cache",
        category="Windows System",
        name="Thumbnail & icon cache",
        description="Windows Explorer thumbnail and icon databases (thumbcache_*.db, iconcache_*.db). They rebuild automatically as you browse folders. Explorer keeps some locked - enable 'Schedule locked files for restart' or use 'Restart Explorer' after cleaning.",
        level=2,
        risk="Cache rebuild",
        files=[
            r"%LOCALAPPDATA%\Microsoft\Windows\Explorer\thumbcache_*.db",
            r"%LOCALAPPDATA%\Microsoft\Windows\Explorer\iconcache_*.db",
        ],
        defer_reboot_default=True,
    ))
    tasks.append(Task(
        id="win.uwp_temp",
        category="Windows System",
        name="Store / UWP app temporary state",
        description="Windows designated temp folders for Store-packaged apps (%LOCALAPPDATA%\\Packages\\*\\TempState and AC\\Temp). Only Windows-designated temp folders are touched - app settings, accounts and data are left alone.",
        level=2,
        risk="Safe",
        dirs=[
            r"%LOCALAPPDATA%\Packages\*\TempState",
            r"%LOCALAPPDATA%\Packages\*\AC\Temp",
        ],
    ))
    tasks.append(Task(
        id="win.user_crash_dumps",
        category="Windows System",
        name="User crash dumps & error reports (WER)",
        description="Application crash dump files (%LOCALAPPDATA%\\CrashDumps) and Windows Error Reporting user report queues/archives.",
        level=2,
        risk="Safe",
        dirs=[
            r"%LOCALAPPDATA%\CrashDumps",
            r"%LOCALAPPDATA%\Microsoft\Windows\WER\ReportQueue",
            r"%LOCALAPPDATA%\Microsoft\Windows\WER\ReportArchive",
        ],
    ))
    tasks.append(Task(
        id="win.wu_download",
        category="Windows System",
        name="Windows Update download cache",
        description="Downloaded Windows Update packages (%WINDIR%\\SoftwareDistribution\\Download). Windows re-downloads updates when needed. Files actively being downloaded are locked and skipped. Requires Administrator.",
        level=3,
        risk="Safe",
        requires_admin=True,
        dirs=[r"%WINDIR%\SoftwareDistribution\Download"],
    ))
    tasks.append(Task(
        id="win.delivery_opt",
        category="Windows System",
        name="Delivery Optimization cache",
        description="Windows peer-to-peer update cache used to share updates with other PCs on your network. Requires Administrator.",
        level=3,
        risk="Safe",
        requires_admin=True,
        dirs=[
            r"%WINDIR%\ServiceProfiles\NetworkService\AppData\Local\Microsoft\Windows\DeliveryOptimization\Cache",
            r"%PROGRAMDATA%\Microsoft\Windows\DeliveryOptimization\Cache",
        ],
    ))
    tasks.append(Task(
        id="win.shader_cache",
        category="Windows System",
        name="DirectX & GPU shader caches",
        description="Shader caches for DirectX (D3DSCache) and GPUs (NVIDIA DX/GL/Compute cache, AMD Dx/Vk cache, Intel ShaderCache, NV_Cache). Shaders recompile on next game/3D app launch (may cause a brief one-time stutter).",
        level=3,
        risk="Cache rebuild",
        dirs=[
            r"%LOCALAPPDATA%\D3DSCache",
            r"%LOCALAPPDATA%\NVIDIA\DXCache",
            r"%LOCALAPPDATA%\NVIDIA\GLCache",
            r"%LOCALAPPDATA%\NVIDIA\ComputeCache",
            r"%PROGRAMDATA%\NVIDIA Corporation\NV_Cache",
            r"%PROGRAMDATA%\NVIDIA\NV_Cache",
            r"%LOCALAPPDATA%\AMD\DxCache",
            r"%LOCALAPPDATA%\AMD\GLCache",
            r"%LOCALAPPDATA%\AMD\VkCache",
            r"%LOCALAPPDATA%\AMD\DxcCache",
            r"%LOCALAPPDATA%\Intel\ShaderCache",
        ],
    ))
    tasks.append(Task(
        id="win.system_wer_minidump",
        category="Windows System",
        name="System crash dumps & Windows Error Reporting",
        description="Kernel minidumps (%WINDIR%\\Minidump) and system-level Windows Error Reporting queues/archives/temp. Keep only if you actively debug BSODs with WinDbg. Requires Administrator.",
        level=3,
        risk="Safe",
        requires_admin=True,
        dirs=[
            r"%WINDIR%\Minidump",
            r"%PROGRAMDATA%\Microsoft\Windows\WER\ReportQueue",
            r"%PROGRAMDATA%\Microsoft\Windows\WER\ReportArchive",
            r"%PROGRAMDATA%\Microsoft\Windows\WER\Temp",
        ],
    ))
    tasks.append(Task(
        id="win.windows_logs",
        category="Windows System",
        name="Archived update & servicing logs",
        description="Archived CBS servicing logs (CbsPersist_*.log/.cab), Windows Update ETL trace logs and Setup compatibility logs. Active logs locked by Windows are skipped automatically. Requires Administrator.",
        level=3,
        risk="Safe",
        requires_admin=True,
        files=[
            r"%WINDIR%\Logs\CBS\CbsPersist_*",
            r"%WINDIR%\Logs\CBS\*.cab",
            r"%WINDIR%\Panther\*.etl",
        ],
        dirs=[
            r"%WINDIR%\Logs\WindowsUpdate",
        ],
    ))
    tasks.append(Task(
        id="win.prefetch",
        category="Windows System",
        name="Windows Prefetch files (*.pf, opt-in)",
        description="Application prefetch traces (%WINDIR%\\Prefetch\\*.pf). Modern note: on SSDs clearing Prefetch generally does NOT speed up Windows and makes apps start slower until Windows re-learns them. Off by default.",
        level=4,
        risk="Cache rebuild",
        requires_admin=True,
        files=[r"%WINDIR%\Prefetch\*.pf"],
    ))
    tasks.append(Task(
        id="win.memory_dump",
        category="Windows System",
        name="Full kernel memory dump (MEMORY.DMP, opt-in)",
        description="%WINDIR%\\MEMORY.DMP created after a blue screen. Only clean if you do not need it for crash analysis. Requires Administrator.",
        level=4,
        risk="Privacy",
        requires_admin=True,
        files=[r"%WINDIR%\MEMORY.DMP"],
    ))

    # -----------------------------------------------------------------------
    # Apps & Developer
    # -----------------------------------------------------------------------
    teams_base = r"%LOCALAPPDATA%\Packages\MSTeams_*\LocalCache\Microsoft\MSTeams\EBWebView"
    wv_subs = [
        "Cache", "Code Cache", "GPUCache", "DawnGraphiteCache", "DawnWebGPUCache",
        "ShaderCache", "GrShaderCache",
    ]
    wv_sw_subs = [r"Service Worker\CacheStorage", r"Service Worker\ScriptCache"]
    new_teams_cache_dirs: list[str] = []
    # EBWebView root, Default subprofile, and WV2Profile_* subprofiles
    eb_roots = [teams_base, teams_base + r"\*"]
    for r in eb_roots:
        for sub in wv_subs + wv_sw_subs:
            new_teams_cache_dirs.append(os.path.join(r, sub))

    teams_local_root = r"%LOCALAPPDATA%\Packages\MSTeams_*\LocalCache\Microsoft\MSTeams"
    tasks.append(Task(
        id="app.teams_new_cache",
        category="Apps & Developer",
        name="Microsoft Teams (new) - WebView2 caches",
        description="Cleans Cache, Code Cache, GPU cache and Service Worker caches inside New Teams' WebView2 profiles (WV2Profile_tfw, WV2Profile_tfl, etc.) plus Teams Logs. Does NOT touch chat history, IndexedDB, cookies or login tokens. Close Teams for a thorough clean.",
        level=2,
        risk="Cache rebuild",
        dirs=new_teams_cache_dirs + [teams_local_root + r"\Logs"],
        processes=["ms-teams.exe", "Teams.exe"],
        params={"app_name": "Microsoft Teams"},
    ))

    classic_teams_root = r"%APPDATA%\Microsoft\Teams"
    tasks.append(Task(
        id="app.teams_classic_cache",
        category="Apps & Developer",
        name="Microsoft Teams (classic) - Cache & logs",
        description="Cleans classic Teams Electron caches (Cache, Code Cache, GPUCache, Service Worker caches, tmp) and old logs without touching sign-in state.",
        level=2,
        risk="Cache rebuild",
        dirs=_join_many([classic_teams_root], ["Cache", "Code Cache", "GPUCache", "tmp", r"Service Worker\CacheStorage", r"Service Worker\ScriptCache"]) + [classic_teams_root + r"\logs"],
        processes=["Teams.exe"],
        params={"app_name": "Microsoft Teams (classic)"},
    ))

    discord_roots = [r"%APPDATA%\discord", r"%APPDATA%\discordcanary", r"%APPDATA%\discordptb"]
    tasks.append(Task(
        id="app.discord_cache",
        category="Apps & Developer",
        name="Discord - Cache (Stable / PTB / Canary)",
        description="Cleans Discord's image/file cache, code cache and GPU cache across Stable, Canary and PTB. Does NOT touch messages, settings or login sessions.",
        level=2,
        risk="Cache rebuild",
        dirs=_join_many(discord_roots, ["Cache", "Code Cache", "GPUCache", r"Service Worker\CacheStorage"]),
        processes=["Discord.exe"],
        params={"app_name": "Discord"},
    ))

    slack_roots = [r"%APPDATA%\Slack"]
    tasks.append(Task(
        id="app.slack_cache",
        category="Apps & Developer",
        name="Slack - Cache",
        description="Cleans Slack desktop app's HTTP, JS code and GPU caches. Messages and channels stay intact (Slack loads them from cloud).",
        level=2,
        risk="Cache rebuild",
        dirs=_join_many(slack_roots, ["Cache", "Code Cache", "GPUCache", r"Service Worker\CacheStorage"]),
        processes=["slack.exe"],
        params={"app_name": "Slack"},
    ))

    vscode_roots = [r"%APPDATA%\Code", r"%APPDATA%\Code - Insiders", r"%APPDATA%\VSCodium", r"%APPDATA%\Cursor"]
    tasks.append(Task(
        id="dev.vscode_cache",
        category="Apps & Developer",
        name="VS Code / Cursor - Caches & old logs",
        description="Cleans editor web caches (Cache, Code Cache, CachedData, CachedExtensionVSIXs, GPUCache), old logs and crash reports. Never touches User settings, keybindings, snippets or extensions themselves.",
        level=3,
        risk="Cache rebuild",
        dirs=_join_many(vscode_roots, [
            "Cache", "Code Cache", "CachedData", "CachedExtensionVSIXs", "GPUCache", "logs",
            r"Service Worker\CacheStorage", r"Crashpad\reports", r"Crashpad\pending",
        ]),
        processes=["Code.exe", "Cursor.exe"],
    ))

    pip_dirs = [r"%LOCALAPPDATA%\pip\cache", r"%APPDATA%\pip\cache"]
    if os.environ.get("PIP_CACHE_DIR"):
        pip_dirs.insert(0, os.environ["PIP_CACHE_DIR"])
    tasks.append(Task(
        id="dev.pip_cache",
        category="Apps & Developer",
        name="pip download cache",
        description="Cached Python wheel/source downloads (%LOCALAPPDATA%\\pip\\cache). Pure download cache - pip simply re-downloads packages from PyPI when needed. Safe to clear anytime.",
        level=2,
        risk="Safe",
        dirs=pip_dirs,
    ))
    tasks.append(Task(
        id="dev.npm_cache",
        category="Apps & Developer",
        name="npm cache & logs",
        description="npm's content-addressable download cache (_cacache) and debug logs (%LOCALAPPDATA%\\npm-cache). npm extracts (copies) packages into projects rather than hardlinking, so clearing this cache is safe; packages re-download on next install.",
        level=2,
        risk="Safe",
        dirs=[r"%LOCALAPPDATA%\npm-cache", r"%APPDATA%\npm-cache"],
    ))
    tasks.append(Task(
        id="dev.yarn_nuget_http_cache",
        category="Apps & Developer",
        name="Yarn & NuGet HTTP caches",
        description="Yarn global download cache and NuGet HTTP/metadata caches (v3-cache, http-cache). Pure download caches that rebuild automatically. Does not touch pnpm hardlinked store.",
        level=3,
        risk="Safe",
        dirs=[
            r"%LOCALAPPDATA%\Yarn\Cache",
            r"%LOCALAPPDATA%\NuGet\v3-cache",
            r"%LOCALAPPDATA%\NuGet\http-cache",
            r"%LOCALAPPDATA%\NuGet\plugins-cache",
        ],
    ))
    tasks.append(Task(
        id="dev.pnpm_prune",
        category="Apps & Developer",
        name="pnpm store prune (opt-in, safe CLI)",
        description="Runs 'pnpm store prune' to remove unreferenced packages. pnpm uses NTFS hardlinks into node_modules, so CleanUp! Modern NEVER raw-deletes pnpm store folders and uses pnpm's official prune command instead.",
        level=4,
        risk="Safe",
        special="pnpm_prune",
    ))
    tasks.append(Task(
        id="dev.nuget_global_packages",
        category="Apps & Developer",
        name="NuGet global packages folder (opt-in)",
        description="(%USERPROFILE%\\.nuget\\packages) Extracted NuGet packages shared by builds. Clearing is build-safe (dotnet restore re-downloads them), but the next build on each project may be slower and use network.",
        level=4,
        risk="Cache rebuild",
        dirs=[r"%USERPROFILE%\.nuget\packages"],
    ))
    tasks.append(Task(
        id="app.onedrive_logs",
        category="Apps & Developer",
        name="OneDrive diagnostic logs",
        description="Old OneDrive sync client diagnostic logs (%LOCALAPPDATA%\\Microsoft\\OneDrive\\logs). Open log files currently written by OneDrive are automatically skipped. Never touches your OneDrive files.",
        level=3,
        risk="Safe",
        dirs=[r"%LOCALAPPDATA%\Microsoft\OneDrive\logs"],
        processes=["OneDrive.exe"],
        params={"app_name": "OneDrive"},
    ))
    tasks.append(Task(
        id="app.spotify_cache",
        category="Apps & Developer",
        name="Spotify local cache (opt-in)",
        description="(%LOCALAPPDATA%\\Spotify\\Storage and Browser) Local media cache. Offline downloads for Premium may need to re-sync from Spotify's servers - hence opt-in only.",
        level=4,
        risk="Heavy",
        dirs=[r"%LOCALAPPDATA%\Spotify\Storage", r"%LOCALAPPDATA%\Spotify\Browser"],
        processes=["Spotify.exe"],
        params={"app_name": "Spotify"},
    ))

    # -----------------------------------------------------------------------
    # Privacy & Explorer traces (modern version of CleanUp!'s MRU cleaning)
    # Note: Explorer caches some MRU lists in memory; use Maintenance -> Restart Explorer
    # after cleaning MRUs so Explorer does not rewrite old values on exit.
    # -----------------------------------------------------------------------
    tasks.append(Task(
        id="priv.recent_docs",
        category="Privacy & Explorer",
        name="Recent Documents shortcuts",
        description="Deletes .lnk shortcut entries in Recent (%APPDATA%\\Microsoft\\Windows\\Recent). Only the shortcuts are removed - your actual documents are NOT touched.",
        level=4,
        risk="Privacy",
        files=[r"%APPDATA%\Microsoft\Windows\Recent\*.lnk"],
    ))
    tasks.append(Task(
        id="priv.jump_lists",
        category="Privacy & Explorer",
        name="Taskbar Jump Lists (recent items per app)",
        description="Clears AutomaticDestinations and CustomDestinations jump list data. Use 'Restart Explorer' afterwards to see the cleared lists immediately.",
        level=4,
        risk="Privacy",
        files=[
            r"%APPDATA%\Microsoft\Windows\Recent\AutomaticDestinations\*.automaticDestinations-ms",
            r"%APPDATA%\Microsoft\Windows\Recent\CustomDestinations\*.customDestinations-ms",
        ],
        processes=["explorer.exe"],
        params={"skip_if_running": True, "app_name": "Windows Explorer"},
    ))
    tasks.append(Task(
        id="priv.run_mru",
        category="Privacy & Explorer",
        name="Run dialog history (RunMRU)",
        description="Clears the drop-down history of commands typed in Win+R (HKCU\\...\\Explorer\\RunMRU). Restart Explorer to refresh in-memory state.",
        level=4,
        risk="Privacy",
        special="registry_mru",
        params={"keys": [(winreg_hkcu(), r"Software\Microsoft\Windows\CurrentVersion\Explorer\RunMRU", False)]},
    ))
    tasks.append(Task(
        id="priv.typed_paths",
        category="Privacy & Explorer",
        name="File Explorer address bar history (Typed Paths)",
        description="Clears previously typed folder paths in File Explorer's address bar (HKCU\\...\\Explorer\\TypedPaths). Restart Explorer afterwards.",
        level=4,
        risk="Privacy",
        special="registry_mru",
        params={"keys": [(winreg_hkcu(), r"Software\Microsoft\Windows\CurrentVersion\Explorer\TypedPaths", False)]},
    ))
    tasks.append(Task(
        id="priv.search_history",
        category="Privacy & Explorer",
        name="Windows Search box history (WordWheelQuery)",
        description="Clears recent searches typed into the Windows taskbar / Start search box (WordWheelQuery). Restart Explorer afterwards.",
        level=4,
        risk="Privacy",
        special="registry_mru",
        params={"keys": [(winreg_hkcu(), r"Software\Microsoft\Windows\CurrentVersion\Explorer\WordWheelQuery", False)]},
    ))
    tasks.append(Task(
        id="priv.comdlg32_mru",
        category="Privacy & Explorer",
        name="Open / Save dialog recent files (ComDlg32 MRU)",
        description="Clears files and folders shown in common Open/Save dialogs (OpenSavePidlMRU, LastVisitedPidlMRU, LastVisitedMRU). Does not delete files on disk. Restart Explorer afterwards.",
        level=4,
        risk="Privacy",
        special="registry_mru",
        params={"keys": [
            (winreg_hkcu(), r"Software\Microsoft\Windows\CurrentVersion\Explorer\ComDlg32\OpenSavePidlMRU", True),
            (winreg_hkcu(), r"Software\Microsoft\Windows\CurrentVersion\Explorer\ComDlg32\LastVisitedPidlMRU", True),
            (winreg_hkcu(), r"Software\Microsoft\Windows\CurrentVersion\Explorer\ComDlg32\LastVisitedMRU", True),
        ]},
    ))
    tasks.append(Task(
        id="priv.legacy_mru",
        category="Privacy & Explorer",
        name="App recent lists (WinRAR, Paint, WordPad, legacy search)",
        description="Clears WinRAR archive history, classic Paint/WordPad Recent File Lists, and legacy Windows Search Assistant MRUs (same registry traces CleanUp! 4.5.2 cleaned, kept optional).",
        level=4,
        risk="Privacy",
        special="registry_mru",
        params={"keys": [
            (winreg_hkcu(), r"Software\WinRAR\ArcHistory", False),
            (winreg_hkcu(), r"Software\Microsoft\Windows\CurrentVersion\Applets\Paint\Recent File List", False),
            (winreg_hkcu(), r"Software\Microsoft\Windows\CurrentVersion\Applets\Wordpad\Recent File List", False),
            (winreg_hkcu(), r"Software\Microsoft\Search Assistant\ACMRU", False),
        ]},
    ))

    # -----------------------------------------------------------------------
    # Custom (from Settings, like CleanUp!'s custom files/dirs & registry entries)
    # -----------------------------------------------------------------------
    if settings.custom_dirs:
        t = Task(
            id="custom.dirs",
            category="Custom",
            name=f"Custom files & folders ({len(settings.custom_dirs)} entries)",
            description="Cleans the user-defined custom folders/patterns configured in Settings -> Custom Paths. Folder entries clean their contents (root folder kept); wildcard entries like D:\\Logs\\*.log clean matching files; never follows junctions.",
            level=4,
            risk="Safe",
            special="custom_dirs",
        )
        tasks.append(t)
    if settings.custom_registry_keys:
        tasks.append(Task(
            id="custom.registry",
            category="Custom",
            name=f"Custom registry keys ({len(settings.custom_registry_keys)} entries)",
            description="Clears values (not the keys themselves or subkeys) under custom registry paths configured in Settings -> Custom Paths. Use with care and only for keys you know are MRU/cache keys.",
            level=4,
            risk="Privacy",
            special="custom_registry",
        ))

    # Ensure stable ordering by category order then level then name
    from .models import CATEGORY_ORDER
    cat_idx = {c: i for i, c in enumerate(CATEGORY_ORDER)}
    tasks.sort(key=lambda t: (cat_idx.get(t.category, 99), t.level, t.name.lower()))
    return tasks


def winreg_hkcu() -> int:
    import winreg
    return winreg.HKEY_CURRENT_USER


def select_task_ids_for_preset(tasks: list[Task], settings: Settings, preset: str | None = None) -> list[str]:
    p = preset or settings.preset
    if p == "custom":
        ids = set(settings.selected_task_ids)
    else:
        ids = {t.id for t in tasks if t.checked_for_preset(p)}
        # Optional custom lists can be enabled alongside standard presets via their toggles
        if settings.custom_dirs_enabled and settings.custom_dirs:
            ids.add("custom.dirs")
        if settings.custom_registry_enabled and settings.custom_registry_keys:
            ids.add("custom.registry")
    return [t.id for t in tasks if t.id in ids]
