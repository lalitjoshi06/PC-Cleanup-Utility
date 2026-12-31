"""Persistent settings and lifetime statistics for CleanUp! Modern."""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any

from . import APP_SLUG


def settings_dir() -> Path:
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    p = Path(base) / APP_SLUG
    p.mkdir(parents=True, exist_ok=True)
    return p


def data_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA") or os.path.expanduser("~")
    p = Path(base) / APP_SLUG
    p.mkdir(parents=True, exist_ok=True)
    return p


def default_log_dir() -> Path:
    p = data_dir() / "Logs"
    p.mkdir(parents=True, exist_ok=True)
    return p


@dataclass
class Settings:
    # Preset: basic | standard | thorough | custom
    preset: str = "standard"
    # Active selection of task IDs (used by --auto / --yes when preset == "custom")
    selected_task_ids: list[str] = field(default_factory=list)
    # Remembered manual checkbox selection for the Custom preset button (not overwritten by Basic/Standard)
    custom_selected_ids: list[str] = field(default_factory=list)

    # Safety & behaviour
    min_age_minutes: int = 0               # skip files modified more recently than this (0 = all)
    defer_reboot: bool = False             # schedule locked files for deletion at next restart (admin)
    wipe_passes: int = 0                   # 0 = normal delete, 1 = single random pass, 3 = 3-pass overwrite
    wipe_max_mb: int = 64                  # only overwrite files up to this size
    sound_on_finish: bool = False
    include_removable_recycle: bool = False

    # Cookie keep-list (like original CleanUp!'s "Preserve cookies"); empty = keep none
    keep_cookie_domains: list[str] = field(default_factory=list)

    # Custom cleanup lists (like original CleanUp!'s Custom files/directories & registry entries)
    custom_dirs_enabled: bool = False
    custom_dirs: list[str] = field(default_factory=list)
    custom_registry_enabled: bool = False
    custom_registry_keys: list[str] = field(default_factory=list)

    # Logging
    write_report: bool = True
    report_format: str = "html"            # html | txt | csv | json
    log_dir: str = ""                      # empty -> default_log_dir()

    # UI state
    first_run_done: bool = False
    window_width: int = 1180
    window_height: int = 820

    def effective_log_dir(self) -> Path:
        if self.log_dir.strip():
            p = Path(os.path.expandvars(os.path.expanduser(self.log_dir.strip())))
            p.mkdir(parents=True, exist_ok=True)
            return p
        return default_log_dir()

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Settings":
        known = {f for f in cls.__dataclass_fields__}  # type: ignore[attr-defined]
        filtered = {k: v for k, v in data.items() if k in known}
        s = cls(**filtered)
        s.wipe_passes = s.wipe_passes if s.wipe_passes in (0, 1, 3) else 0
        s.min_age_minutes = max(0, int(s.min_age_minutes))
        s.wipe_max_mb = max(1, int(s.wipe_max_mb))
        s.preset = s.preset if s.preset in ("basic", "standard", "thorough", "custom") else "standard"
        s.report_format = s.report_format if s.report_format in ("html", "txt", "csv", "json") else "html"
        return s


def _atomic_write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".cum_cfg_", suffix=".json", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, ensure_ascii=False)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def load_settings() -> Settings:
    p = settings_dir() / "settings.json"
    try:
        with open(p, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            return Settings.from_dict(data)
    except (OSError, ValueError):
        pass
    return Settings()


def save_settings(settings: Settings) -> None:
    _atomic_write_json(settings_dir() / "settings.json", settings.to_dict())


@dataclass
class LifetimeStats:
    run_count: int = 0
    total_files_deleted: int = 0
    total_bytes_recovered: int = 0
    total_registry_items: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "LifetimeStats":
        return cls(
            run_count=int(d.get("run_count", 0)),
            total_files_deleted=int(d.get("total_files_deleted", 0)),
            total_bytes_recovered=int(d.get("total_bytes_recovered", 0)),
            total_registry_items=int(d.get("total_registry_items", 0)),
        )


def load_stats() -> LifetimeStats:
    p = data_dir() / "stats.json"
    try:
        with open(p, "r", encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict):
            return LifetimeStats.from_dict(d)
    except (OSError, ValueError):
        pass
    return LifetimeStats()


def record_clean_run(files_deleted: int, bytes_recovered: int, registry_items: int = 0) -> LifetimeStats:
    st = load_stats()
    st.run_count += 1
    st.total_files_deleted += files_deleted
    st.total_bytes_recovered += bytes_recovered
    st.total_registry_items += registry_items
    _atomic_write_json(data_dir() / "stats.json", st.to_dict())
    return st
