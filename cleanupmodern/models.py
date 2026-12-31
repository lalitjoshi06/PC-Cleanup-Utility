"""Core data structures shared by the engine, CLI and GUI."""

from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Any


CATEGORY_ORDER = [
    "Browsers",
    "Windows System",
    "Apps & Developer",
    "Privacy & Explorer",
    "Custom",
]

# Levels:
#   1 -> Basic preset
#   2 -> Standard preset (includes level 1)
#   3 -> Thorough preset (includes levels 1 & 2)
#   4 -> Opt-in only (never auto-selected by a preset; user explicitly ticks or passes --enable)
PRESET_NAMES = ("basic", "standard", "thorough", "custom")


@dataclass
class Task:
    id: str
    category: str
    name: str
    description: str = ""
    level: int = 2
    risk: str = "Safe"                       # Safe | Cache rebuild | Privacy | Re-sign-in | Heavy
    requires_admin: bool = False
    dirs: list[str] = field(default_factory=list)     # folders whose CONTENTS are cleaned (roots preserved)
    files: list[str] = field(default_factory=list)    # exact file paths or non-recursive glob patterns
    special: str = ""                        # non-empty -> handled by special handler / custom callable
    params: dict[str, Any] = field(default_factory=dict)
    processes: list[str] = field(default_factory=list)  # process names that use/lock this data
    defer_reboot_default: bool = False

    def checked_for_preset(self, preset: str) -> bool:
        if self.level >= 4:
            return False
        if preset == "basic":
            return self.level == 1
        if preset == "standard":
            return self.level <= 2
        if preset == "thorough":
            return self.level <= 3
        return False

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "category": self.category,
            "name": self.name,
            "description": self.description,
            "level": self.level,
            "risk": self.risk,
            "requires_admin": self.requires_admin,
            "processes": self.processes,
        }


@dataclass
class TaskResult:
    task_id: str
    name: str
    category: str
    dry_run: bool = False

    # Amount found (in dry_run this is the reclaimable estimate; in real run it is bytes/files processed)
    found_bytes: int = 0
    found_files: int = 0

    # Actual results (for dry_run these mirror found_* so summaries read naturally)
    deleted_bytes: int = 0
    deleted_files: int = 0
    registry_items: int = 0

    # Non-file record counters (browser SQLite cookies/history rows)
    records_found: int = 0                   # dry_run: records that would be removed
    records_removed: int = 0                 # real run: records removed from compacted databases

    skipped_locked: int = 0
    skipped_recent: int = 0
    skipped_other: int = 0
    failed: int = 0
    deferred_reboot: int = 0

    # Status flags for UI badges
    access_denied: bool = False
    skipped_reason: str = ""                 # non-empty means task skipped (e.g. "Browser running")
    notes: list[str] = field(default_factory=list)
    errors_sample: list[str] = field(default_factory=list)
    file_samples: list[str] = field(default_factory=list)  # first N file paths (for log detail)

    # Timing
    duration_sec: float = 0.0

    def add_note(self, text: str) -> None:
        if text and text not in self.notes and len(self.notes) < 40:
            self.notes.append(text)

    def add_error_sample(self, text: str) -> None:
        if len(self.errors_sample) < 12:
            self.errors_sample.append(text)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        return d


@dataclass
class RunSummary:
    timestamp: str
    dry_run: bool
    preset: str
    duration_sec: float = 0.0
    cancelled: bool = False
    paused: bool = False
    admin: bool = False
    results: list[TaskResult] = field(default_factory=list)
    report_path: str = ""
    report_error: str = ""

    @property
    def total_bytes(self) -> int:
        if self.dry_run:
            return sum(r.found_bytes for r in self.results if not r.skipped_reason)
        return sum(r.deleted_bytes for r in self.results)

    @property
    def total_files(self) -> int:
        if self.dry_run:
            return sum(r.found_files for r in self.results if not r.skipped_reason and not r.records_found)
        return sum(r.deleted_files for r in self.results if not r.skipped_reason)

    @property
    def total_records(self) -> int:
        if self.dry_run:
            return sum(r.records_found for r in self.results if not r.skipped_reason)
        return sum(r.records_removed for r in self.results if not r.skipped_reason)

    @property
    def total_registry_items(self) -> int:
        return sum(r.registry_items for r in self.results)

    @property
    def total_locked(self) -> int:
        return sum(r.skipped_locked for r in self.results)

    @property
    def total_deferred(self) -> int:
        return sum(r.deferred_reboot for r in self.results)

    def to_dict(self, include_details: bool = True) -> dict[str, Any]:
        return {
            "timestamp": self.timestamp,
            "dry_run": self.dry_run,
            "preset": self.preset,
            "duration_sec": round(self.duration_sec, 3),
            "cancelled": self.cancelled,
            "admin": self.admin,
            "total_bytes": self.total_bytes,
            "total_files": self.total_files,
            "total_registry_items": self.total_registry_items,
            "total_locked": self.total_locked,
            "total_deferred_reboot": self.total_deferred,
            "total_records": self.total_records,
            "report_path": self.report_path,
            "report_error": self.report_error,
            "results": [r.to_dict() for r in self.results] if include_details else None,
        }
