"""Scan & clean orchestration engine with shared safety guarantees for preview and real runs."""

from __future__ import annotations

import csv
import html
import json
import os
import stat as statmod
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Callable

from . import __version__, APP_NAME
from .config import Settings, record_clean_run, data_dir
from .models import Task, TaskResult, RunSummary
from .safety import (
    is_admin,
    to_long_path,
    display_path,
    is_reparse_stat,
    safe_lstat,
    expand_dir_roots,
    expand_file_patterns,
    secure_overwrite_file,
    schedule_reboot_delete,
)
from . import special


def format_bytes(n: int) -> str:
    n = max(0, int(n))
    if n < 1024:
        return f"{n} B"
    kb = n / 1024.0
    if kb < 1024:
        return f"{kb:.1f} KB"
    mb = kb / 1024.0
    if mb < 1024:
        return f"{mb:.1f} MB"
    gb = mb / 1024.0
    if gb < 1024:
        return f"{gb:.2f} GB"
    return f"{gb / 1024.0:.2f} TB"


class CleanContext:
    """Runtime context shared by the engine and special handlers for one task."""

    def __init__(
        self,
        engine: "CleanEngine",
        dry_run: bool,
        task: Task,
        on_fine_progress: Callable[[Task, TaskResult], None] | None = None,
    ):
        self.engine = engine
        self.settings = engine.settings
        self.task = task
        self.dry_run = dry_run
        self.admin = is_admin()
        self.min_age_sec = max(0, self.settings.min_age_minutes) * 60
        self.wipe_passes = 0 if dry_run else self.settings.wipe_passes
        self.wipe_max_bytes = max(1, self.settings.wipe_max_mb) * 1024 * 1024
        self.defer_reboot = (self.settings.defer_reboot or task.defer_reboot_default) and not dry_run
        self.on_fine_progress = on_fine_progress
        self._counter = 0
        self._seen_paths: set[str] = set()  # prevents double-counting when dirs + files patterns overlap

    def should_cancel(self) -> bool:
        return self.engine.cancel_event.is_set()

    def check_pause(self) -> None:
        ev = self.engine.pause_event
        while not ev.is_set():
            if self.should_cancel():
                return
            ev.wait(0.2)

    def _tick(self, result: TaskResult) -> None:
        self._counter += 1
        if self._counter % 64 == 0:
            self.check_pause()
            if self.on_fine_progress:
                self.on_fine_progress(self.task, result)

    # -- File deletion core -------------------------------------------------
    def _process_one_file(self, lp: str, size: int, result: TaskResult, stats: dict) -> None:
        key = os.path.normcase(os.path.normpath(display_path(lp)))
        if key in self._seen_paths:
            return
        self._seen_paths.add(key)

        if self.dry_run:
            result.found_bytes += size
            result.found_files += 1
            if len(result.file_samples) < 50:
                result.file_samples.append(display_path(lp))
            return

        if self.wipe_passes > 0 and 0 < size <= self.wipe_max_bytes:
            secure_overwrite_file(lp, size, self.wipe_passes)

        try:
            os.remove(lp)
            result.deleted_files += 1
            result.deleted_bytes += size
            result.found_files += 1
            result.found_bytes += size
        except FileNotFoundError:
            return
        except OSError as exc:
            winerr = getattr(exc, "winerror", None)
            if winerr in (2, 3):
                return
            if winerr == 5:
                if self.task.requires_admin and not self.admin:
                    stats["denied_files"] = stats.get("denied_files", 0) + 1
                    result.access_denied = True
                    result.skipped_other += 1
                    return
                if self.defer_reboot and schedule_reboot_delete(lp):
                    result.deferred_reboot += 1
                    return
                result.skipped_locked += 1
                return
            if winerr in (32, 33) or exc.errno in (13, 16):
                if self.defer_reboot and schedule_reboot_delete(lp):
                    result.deferred_reboot += 1
                else:
                    result.skipped_locked += 1
                return
            result.failed += 1
            result.add_error_sample(f"{display_path(lp)}: {exc.strerror or str(exc)}")

    # -- Directory tree walkers ---------------------------------------------
    def _walk_dry(self, root_lp: str, result: TaskResult, stats: dict, depth: int = 0) -> None:
        if depth > 64 or self.should_cancel():
            return
        try:
            with os.scandir(root_lp) as it:
                entries = list(it)
        except PermissionError:
            stats["denied_dirs"] = stats.get("denied_dirs", 0) + 1
            return
        except OSError:
            return

        now = time.time()
        for e in entries:
            if self.should_cancel():
                return
            try:
                st = e.stat(follow_symlinks=False)
            except OSError:
                continue
            if is_reparse_stat(st):
                stats["reparse"] = stats.get("reparse", 0) + 1
                continue
            if statmod.S_ISDIR(st.st_mode):
                self._walk_dry(e.path, result, stats, depth + 1)
            elif statmod.S_ISREG(st.st_mode):
                path_key = os.path.normcase(os.path.normpath(e.path))
                if path_key in self._seen_paths:
                    continue
                if self.min_age_sec > 0 and (now - st.st_mtime) < self.min_age_sec:
                    self._seen_paths.add(path_key)
                    result.skipped_recent += 1
                    continue
                self._process_one_file(e.path, st.st_size, result, stats)
                self._tick(result)

    def _clean_tree_real(self, root_lp: str, result: TaskResult, stats: dict, depth: int = 0) -> None:
        """Delete files and prune empty subdirectories; NEVER deletes root_lp itself."""
        if depth > 64 or self.should_cancel():
            return
        try:
            with os.scandir(root_lp) as it:
                entries = list(it)
        except PermissionError:
            stats["denied_dirs"] = stats.get("denied_dirs", 0) + 1
            return
        except OSError:
            return

        now = time.time()
        for e in entries:
            if self.should_cancel():
                return
            try:
                st = e.stat(follow_symlinks=False)
            except OSError:
                continue
            if is_reparse_stat(st):
                stats["reparse"] = stats.get("reparse", 0) + 1
                continue
            if statmod.S_ISDIR(st.st_mode):
                self._clean_tree_real(e.path, result, stats, depth + 1)
                try:
                    os.rmdir(e.path)
                except OSError:
                    pass
            elif statmod.S_ISREG(st.st_mode):
                path_key = os.path.normcase(os.path.normpath(e.path))
                if path_key in self._seen_paths:
                    continue
                if self.min_age_sec > 0 and (now - st.st_mtime) < self.min_age_sec:
                    self._seen_paths.add(path_key)
                    result.skipped_recent += 1
                    continue
                self._process_one_file(e.path, st.st_size, result, stats)
                self._tick(result)

    def clean_dir_roots(self, result: TaskResult, dir_patterns: list[str]) -> None:
        roots: list[str] = []
        seen_lower: set[str] = set()
        had_denied_pattern = False
        for pat in dir_patterns:
            matched, denied = expand_dir_roots(pat)
            if denied:
                had_denied_pattern = True
            for r in matched:
                nr = os.path.normcase(os.path.normpath(r))
                if nr not in seen_lower:
                    seen_lower.add(nr)
                    roots.append(r)

        # Drop roots nested inside another root so preview/cleanup never double-count.
        ordered = sorted(roots, key=lambda p: len(os.path.normpath(p)))
        filtered: list[str] = []
        for r in ordered:
            nr = os.path.normcase(os.path.normpath(r))
            if any(nr == k or nr.startswith(k + os.sep) for k in [os.path.normcase(os.path.normpath(x)) for x in filtered]):
                continue
            filtered.append(r)
        roots = filtered

        if had_denied_pattern and self.task.requires_admin and not self.admin:
            result.access_denied = True
            result.add_note("Some folders matched by this item require Administrator rights to read.")

        if not roots:
            return

        stats: dict = {}
        for r in roots:
            if self.should_cancel():
                break
            self.check_pause()
            st, code = safe_lstat(r)
            if st is None:
                if code == "denied":
                    result.access_denied = True
                    result.skipped_other += 1
                continue
            if is_reparse_stat(st) or not statmod.S_ISDIR(st.st_mode):
                if is_reparse_stat(st):
                    result.add_note(f"Skipped junction/symlink folder for safety: {r}")
                continue

            lp = to_long_path(r)
            if self.dry_run:
                self._walk_dry(lp, result, stats)
            else:
                self._clean_tree_real(lp, result, stats)

        if stats.get("denied_dirs"):
            result.access_denied = True
            result.skipped_other += stats["denied_dirs"]
            result.add_note(f"{stats['denied_dirs']} folder(s) could not be opened (access denied - run as Administrator).")
        if result.skipped_recent > 0 and self.settings.min_age_minutes > 0:
            result.add_note(
                f"{result.skipped_recent:,} recently modified file(s) skipped due to "
                f"{self.settings.min_age_minutes}-minute minimum age filter."
            )

    def clean_specific_files(self, result: TaskResult, file_paths: list[str]) -> None:
        uniq: dict[str, str] = {}
        for p in file_paths:
            st, code = safe_lstat(p)
            if st is None:
                if code == "denied":
                    result.access_denied = True
                continue
            if is_reparse_stat(st) or not statmod.S_ISREG(st.st_mode):
                continue
            key = os.path.normcase(os.path.normpath(p))
            if key in self._seen_paths or key in uniq:
                continue
            if self.min_age_sec > 0 and (time.time() - st.st_mtime) < self.min_age_sec:
                self._seen_paths.add(key)
                result.skipped_recent += 1
                continue
            uniq[key] = p

        stats: dict = {}
        for p in uniq.values():
            if self.should_cancel():
                break
            self._tick(result)
            lp = to_long_path(p)
            try:
                size = os.lstat(lp).st_size
            except OSError:
                continue
            self._process_one_file(lp, size, result, stats)
        if stats.get("denied_files"):
            result.add_note(f"{stats['denied_files']} file(s) could not be deleted without Administrator rights.")
        if result.skipped_recent > 0 and self.settings.min_age_minutes > 0 and not any("minimum age filter" in n for n in result.notes):
            result.add_note(
                f"{result.skipped_recent:,} recently modified file(s) skipped due to "
                f"{self.settings.min_age_minutes}-minute minimum age filter."
            )

    def clean_file_patterns(self, result: TaskResult, patterns: list[str]) -> None:
        files: list[str] = []
        for pat in patterns:
            matched, denied = expand_file_patterns(pat)
            if denied:
                result.access_denied = True
            files.extend(matched)
        self.clean_specific_files(result, files)


class CleanEngine:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.cancel_event = threading.Event()
        self.pause_event = threading.Event()
        self.pause_event.set()
        self.on_fine_progress: Callable[[int, int, Task, TaskResult], None] | None = None

    def cancel(self) -> None:
        self.cancel_event.set()
        self.pause_event.set()

    def pause(self) -> None:
        self.pause_event.clear()

    def resume(self) -> None:
        self.pause_event.set()

    @property
    def is_paused(self) -> bool:
        return not self.pause_event.is_set()

    def run(
        self,
        tasks: list[Task],
        dry_run: bool,
        preset_name: str = "custom",
        on_task_start: Callable[[int, int, Task], None] | None = None,
        on_task_done: Callable[[int, int, Task, TaskResult], None] | None = None,
        write_report: bool | None = None,
        report_format: str | None = None,
        report_path: str | None = None,
        update_lifetime_stats: bool = True,
    ) -> RunSummary:
        start_time = time.time()
        summary = RunSummary(
            timestamp=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            dry_run=dry_run,
            preset=preset_name,
            admin=is_admin(),
        )

        for idx, task in enumerate(tasks):
            while not self.pause_event.is_set():
                if self.cancel_event.is_set():
                    break
                self.pause_event.wait(0.2)
            if self.cancel_event.is_set():
                summary.cancelled = True
                break

            if on_task_start:
                on_task_start(idx, len(tasks), task)

            res = TaskResult(task_id=task.id, name=task.name, category=task.category, dry_run=dry_run)
            t0 = time.time()

            fine_cb = None
            if self.on_fine_progress is not None:
                fine_cb = lambda t, r, i=idx, n=len(tasks): self.on_fine_progress(i, n, t, r)  # type: ignore[misc]

            ctx = CleanContext(self, dry_run, task, on_fine_progress=fine_cb)
            try:
                if task.special:
                    handler = special.HANDLERS.get(task.special)
                    if handler:
                        handler(task, ctx, res)
                    else:
                        res.add_note(f"Unknown handler: {task.special}")
                else:
                    running = []
                    if task.processes and (task.params.get("skip_if_running") or task.level >= 4):
                        from .safety import get_process_names_running
                        running = get_process_names_running(task.processes)
                    if running and not dry_run:
                        app = task.params.get("app_name") or task.params.get("browser_name") or "Owning app"
                        res.skipped_reason = f"{app} running"
                        res.add_note(f"{app} is running ({', '.join(running[:3])}). Close it to safely clean live database/cache files.")
                    else:
                        if running and dry_run:
                            res.add_note(f"{task.params.get('app_name') or task.params.get('browser_name') or 'Owning app'} is currently running - close it before a real clean for safest results.")
                        if task.dirs:
                            ctx.clean_dir_roots(res, task.dirs)
                        if task.files and not ctx.should_cancel():
                            ctx.clean_file_patterns(res, task.files)
            except Exception as exc:
                res.failed += 1
                res.add_note(f"Unexpected error (task skipped safely): {exc}")

            res.duration_sec = time.time() - t0
            summary.results.append(res)
            if on_task_done:
                on_task_done(idx, len(tasks), task, res)

            if self.cancel_event.is_set():
                summary.cancelled = True
                break

        summary.duration_sec = time.time() - start_time

        if not dry_run and update_lifetime_stats and (
            summary.total_files > 0 or summary.total_bytes > 0 or summary.total_registry_items > 0 or summary.total_records > 0
        ):
            try:
                record_clean_run(summary.total_files, summary.total_bytes, summary.total_registry_items)
            except Exception:
                pass

        do_write = self.settings.write_report if write_report is None else write_report
        if do_write:
            try:
                rpath = write_report_file(summary, self.settings, report_format, report_path)
                summary.report_path = str(rpath)
            except OSError as exc:
                summary.report_error = str(exc)
                summary.report_path = ""

        try:
            with open(data_dir() / "last_run.json", "w", encoding="utf-8") as f:
                json.dump(summary.to_dict(include_details=False), f, indent=2)
        except OSError:
            pass

        return summary


# ---------------------------------------------------------------------------
# Report writers (HTML / TXT / CSV / JSON)
# ---------------------------------------------------------------------------

def write_report_file(
    summary: RunSummary,
    settings: Settings,
    report_format: str | None = None,
    report_path: str | None = None,
) -> Path:
    fmt = (report_format or settings.report_format or "html").lower().lstrip(".")
    ext_map = {"html": ".html", "htm": ".html", "txt": ".txt", "csv": ".csv", "json": ".json", "log": ".txt"}
    ext = ext_map.get(fmt, ".html")

    if report_path:
        p = Path(report_path)
        if p.suffix.lower() not in (".html", ".txt", ".csv", ".json", ".log"):
            p = p.with_suffix(ext)
        else:
            ext = p.suffix.lower()
    else:
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        tag = "Preview" if summary.dry_run else "Clean"
        p = settings.effective_log_dir() / f"CleanUpModern_{tag}_{ts}{ext}"

    p.parent.mkdir(parents=True, exist_ok=True)
    if ext in (".html", ".htm"):
        content = render_html_report(summary)
        with open(p, "w", encoding="utf-8") as f:
            f.write(content)
    elif ext == ".csv":
        with open(p, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            w.writerow(["Category", "Task", "Type", "Bytes", "Files", "Registry items", "Skipped locked", "Failed", "Deferred to reboot", "Notes"])
            for r in summary.results:
                b = r.found_bytes if summary.dry_run else r.deleted_bytes
                n = r.found_files if summary.dry_run else r.deleted_files
                w.writerow([r.category, r.name, "Preview" if summary.dry_run else "Clean", b, n, r.registry_items, r.skipped_locked, r.failed, r.deferred_reboot, " | ".join(r.notes)])
    elif ext == ".json":
        with open(p, "w", encoding="utf-8") as f:
            json.dump(summary.to_dict(include_details=True), f, indent=2, ensure_ascii=False)
    else:
        with open(p, "w", encoding="utf-8") as f:
            f.write(render_text_report(summary))
    return p


def render_text_report(summary: RunSummary) -> str:
    mode = "PREVIEW (DEMO - nothing deleted)" if summary.dry_run else "CLEANUP COMPLETED"
    lines = [
        f"{APP_NAME} v{__version__} Report",
        f"Mode: {mode}",
        f"Date: {summary.timestamp}",
        f"Preset: {summary.preset} | Administrator: {'Yes' if summary.admin else 'No'} | Duration: {summary.duration_sec:.1f}s",
        f"{'Reclaimable' if summary.dry_run else 'Recovered'} disk space: {format_bytes(summary.total_bytes)} ({summary.total_bytes:,} bytes)",
        f"Files {'found' if summary.dry_run else 'deleted'}: {summary.total_files:,} | Registry values: {summary.total_registry_items:,}",
        "",
    ]
    for r in summary.results:
        b = r.found_bytes if summary.dry_run else r.deleted_bytes
        n = r.found_files if summary.dry_run else r.deleted_files
        status = f"[SKIPPED: {r.skipped_reason}]" if r.skipped_reason else ""
        lines.append(f"[{r.category}] {r.name} {status}: {format_bytes(b)} ({n:,} files)")
        if r.skipped_locked or r.failed or r.deferred_reboot or r.registry_items:
            lines.append(
                f"    skipped locked={r.skipped_locked}, failed={r.failed}, "
                f"deferred to reboot={r.deferred_reboot}, registry items={r.registry_items}"
            )
        for note in r.notes:
            lines.append(f"    note: {note}")
    return "\n".join(lines) + "\n"


def render_html_report(summary: RunSummary) -> str:
    mode_label = "Preview / Demo Mode" if summary.dry_run else "Cleanup Run"
    accent = "#2563eb" if summary.dry_run else "#059669"
    rows_html: list[str] = []
    last_cat = None
    for r in summary.results:
        if r.category != last_cat:
            last_cat = r.category
            rows_html.append(f'<tr class="cat"><td colspan="4">{html.escape(r.category)}</td></tr>')
        b = r.found_bytes if summary.dry_run else r.deleted_bytes
        n = r.found_files if summary.dry_run else r.deleted_files
        notes = "<br>".join(html.escape(n_) for n_ in r.notes)
        status_bits = []
        if r.skipped_reason:
            status_bits.append(f'<span class="badge warn">{html.escape(r.skipped_reason)}</span>')
        if r.access_denied:
            status_bits.append('<span class="badge warn">Admin needed for part</span>')
        if r.skipped_locked:
            status_bits.append(f"{r.skipped_locked} locked skipped")
        if r.failed:
            status_bits.append(f'<span class="badge err">{r.failed} failed</span>')
        if r.deferred_reboot:
            status_bits.append(f"{r.deferred_reboot} scheduled for reboot")
        if r.registry_items:
            status_bits.append(f"{r.registry_items:,} registry/records")
        extra = ("<div class='muted'>" + " &middot; ".join(status_bits) + "</div>") if status_bits else ""
        note_html = f"<div class='notes'>{notes}</div>" if notes else ""
        rows_html.append(
            f"<tr><td>{html.escape(r.name)}</td>"
            f"<td class='num'>{format_bytes(b)}</td>"
            f"<td class='num'>{n:,}</td>"
            f"<td>{extra}{note_html}</td></tr>"
        )

    cancelled_banner = '<div class="banner warn">Run was cancelled by user before completion.</div>' if summary.cancelled else ""
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(APP_NAME)} Report - {html.escape(summary.timestamp)}</title>
<style>
body {{ font-family: 'Segoe UI', system-ui, sans-serif; background: #0f172a; color: #e2e8f0; margin: 0; padding: 32px; }}
.container {{ max-width: 1080px; margin: 0 auto; }}
h1 {{ margin: 0 0 4px 0; font-size: 26px; }}
.sub {{ color: #94a3b8; margin-bottom: 20px; }}
.cards {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 14px; margin-bottom: 24px; }}
.card {{ background: #1e293b; border-radius: 12px; padding: 16px 20px; border: 1px solid #334155; }}
.card .v {{ font-size: 26px; font-weight: 700; color: {accent}; }}
.card .l {{ font-size: 13px; color: #94a3b8; margin-top: 4px; }}
.banner {{ padding: 12px 16px; border-radius: 8px; margin-bottom: 16px; }}
.banner.warn {{ background: #422006; color: #fdba74; border: 1px solid #9a3412; }}
table {{ width: 100%; border-collapse: collapse; background: #1e293b; border-radius: 12px; overflow: hidden; }}
th {{ text-align: left; padding: 12px 14px; background: #0b1224; color: #94a3b8; font-size: 12px; text-transform: uppercase; letter-spacing: .05em; }}
td {{ padding: 10px 14px; border-top: 1px solid #273449; vertical-align: top; font-size: 14px; }}
td.num {{ text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; font-weight: 600; }}
tr.cat td {{ background: #172033; color: #60a5fa; font-weight: 700; font-size: 13px; text-transform: uppercase; letter-spacing: .05em; }}
.muted {{ color: #94a3b8; font-size: 12px; margin-top: 3px; }}
.notes {{ color: #cbd5e1; font-size: 12px; margin-top: 4px; }}
.badge {{ display: inline-block; padding: 1px 7px; border-radius: 999px; font-size: 11px; margin-right: 4px; }}
.badge.warn {{ background: #78350f; color: #fcd34d; }}
.badge.err {{ background: #7f1d1d; color: #fca5a5; }}
.footer {{ margin-top: 18px; color: #64748b; font-size: 12px; }}
</style>
</head>
<body>
<div class="container">
  <h1>{html.escape(APP_NAME)} Report</h1>
  <div class="sub">Mode: <b>{mode_label}</b> &middot; Preset: {html.escape(summary.preset)} &middot; {html.escape(summary.timestamp)} &middot; Duration {summary.duration_sec:.1f}s &middot; {'Administrator' if summary.admin else 'Standard user'}</div>
  {cancelled_banner}
  <div class="cards">
    <div class="card"><div class="v">{format_bytes(summary.total_bytes)}</div><div class="l">{'Estimated reclaimable space' if summary.dry_run else 'Disk space recovered'}</div></div>
    <div class="card"><div class="v">{summary.total_files:,}</div><div class="l">{'Files found' if summary.dry_run else 'Files deleted'}</div></div>
    <div class="card"><div class="v">{summary.total_registry_items:,}</div><div class="l">Registry / list entries</div></div>
    <div class="card"><div class="v">{summary.total_locked:,}</div><div class="l">Locked files skipped safely</div></div>
  </div>
  <table>
    <thead><tr><th>Item</th><th style="text-align:right">Size</th><th style="text-align:right">Files</th><th>Details</th></tr></thead>
    <tbody>
      {''.join(rows_html)}
    </tbody>
  </table>
  <div class="footer">Generated by {html.escape(APP_NAME)} v{__version__} &middot; Inspired by Windows CleanUp! by Steven R. Gould.</div>
</div>
</body>
</html>"""
