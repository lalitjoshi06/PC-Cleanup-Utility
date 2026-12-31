"""Command-line interface for CleanUp! Modern (preview, clean, AutoRun, scheduling)."""

from __future__ import annotations

import argparse
import json
import sys
import winsound

from . import __version__, APP_NAME
from .config import load_settings, Settings
from .engine import CleanEngine, format_bytes
from .models import Task
from .safety import is_admin, elevate_current_process, close_processes_gracefully
from .tasks import build_all_tasks, select_task_ids_for_preset
from .maintenance import (
    DEFAULT_TASK_NAME,
    set_autorun,
    manage_scheduled_task,
)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="CleanUpModern",
        description=(
            "CleanUp! Modern - modern disk & privacy cleaner for Windows 10/11. "
            "Safe Preview/Demo mode is used unless cleaning is confirmed."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            "  CleanUpModernCLI.exe --list\n"
            "  CleanUpModernCLI.exe --dry-run --preset standard\n"
            "  CleanUpModernCLI.exe --preset thorough --yes\n"
            "  CleanUpModernCLI.exe --auto --preset standard\n"
            "  CleanUpModernCLI.exe --auto            (uses saved GUI preset & custom checkboxes)\n"
            "\n"
            "Legacy CleanUp! 4.5.2 switches are also recognised:\n"
            "  -demo        same as --dry-run\n"
            "  -AutoRun     same as --auto\n"
            "  -help        same as --help\n"
        ),
    )
    p.add_argument("--version", action="version", version=f"{APP_NAME} {__version__}")

    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", "--preview", "--demo", "-demo", dest="dry_run", action="store_true",
                      help="Preview/demo mode: show reclaimable space, never delete anything.")
    mode.add_argument("--auto", "-AutoRun", dest="auto", action="store_true",
                      help="Silent background clean (no prompts). Uses saved settings preset unless --preset given. Writes report.")
    mode.add_argument("--list", action="store_true", help="List all cleanup task IDs and exit.")

    p.add_argument("--execute", "--yes", "-y", action="store_true",
                   help="Confirm real deletion from the command line (without this, CLI defaults to preview).")
    p.add_argument("--preset", choices=["basic", "standard", "thorough", "custom"],
                   help="Cleanup preset (default: standard for preview, saved preset for --auto / --yes).")
    p.add_argument("--enable", default="", metavar="IDS",
                   help="Comma-separated extra task IDs to enable (includes opt-in level 4 items).")
    p.add_argument("--disable", default="", metavar="IDS",
                   help="Comma-separated task IDs to exclude.")
    p.add_argument("--only", default="", metavar="IDS",
                   help="Comma-separated task IDs (or prefixes like 'browser.edge') to run ONLY these tasks.")

    p.add_argument("--log", default="", metavar="PATH", help="Write report to specified file path.")
    p.add_argument("--format", choices=["html", "txt", "csv", "json"], help="Report format.")
    p.add_argument("--no-report", action="store_true", help="Do not write a report file.")
    p.add_argument("--json", action="store_true", help="Print machine-readable JSON summary to stdout.")
    p.add_argument("--quiet", action="store_true", help="Suppress progress output on console.")

    p.add_argument("--min-age", type=int, default=None, metavar="MINUTES",
                   help="Skip files modified within the last N minutes (0 = include all).")
    p.add_argument("--defer-reboot", action="store_true",
                   help="Schedule locked files for deletion on next Windows restart (requires Administrator).")
    p.add_argument("--wipe", type=int, choices=[0, 1, 3], default=None, metavar="{0,1,3}",
                   help="Securely overwrite file contents before deletion (1 or 3 passes; 0 disables).")

    p.add_argument("--elevate", action="store_true", help="Relaunch with Administrator (UAC) rights and exit this instance.")
    p.add_argument("--close-browsers", action="store_true",
                   help="Gracefully close running browsers/apps associated with selected tasks before real cleaning.")

    p.add_argument("--schedule", action="store_true", help="Create a scheduled task to run --auto.")
    p.add_argument("--unschedule", action="store_true", help="Remove the CleanUpModern Scheduled Task.")
    p.add_argument("--schedule-time", default="03:30", help="Time of day for --schedule (HH:MM, default 03:30).")
    p.add_argument("--schedule-every", choices=["daily", "weekly"], default="daily", help="Schedule frequency.")
    p.add_argument("--task-name", default=DEFAULT_TASK_NAME, help="Scheduled task name.")

    p.add_argument("--autorun", choices=["on", "off"], help="Turn logon AutoRun registry entry on or off.")
    return p


def _filter_tasks(tasks: list[Task], selected_ids: list[str], args) -> list[Task]:
    chosen: list[Task]
    if args.only:
        wanted: set[str] = set()
        for token in [x.strip() for x in args.only.split(",") if x.strip()]:
            for t in tasks:
                if t.id == token or t.id.startswith(token + ".") or t.id.startswith(token):
                    wanted.add(t.id)
        chosen = [t for t in tasks if t.id in wanted]
    else:
        id_set = set(selected_ids)
        chosen = [t for t in tasks if t.id in id_set]

    extra = {x.strip() for x in args.enable.split(",") if x.strip()}
    if extra:
        resolved_extra = {t.id for t in tasks if any(t.id == e or t.id.startswith(e + ".") for e in extra)}
        chosen_ids = {t.id for t in chosen} | resolved_extra
        chosen = [t for t in tasks if t.id in chosen_ids]

    excl = {x.strip() for x in args.disable.split(",") if x.strip()}
    if excl:
        excl_resolved = {t.id for t in tasks if any(t.id == e or t.id.startswith(e + ".") for e in excl)}
        chosen = [t for t in chosen if t.id not in excl_resolved]
    return chosen


def list_tasks_cli(tasks: list[Task]) -> int:
    current_cat = None
    for t in tasks:
        if t.category != current_cat:
            current_cat = t.category
            print(f"\n[{current_cat}]")
        preset_tag = {1: "basic   ", 2: "standard", 3: "thorough", 4: "opt-in  "}.get(t.level, "opt-in")
        adm = " [ADMIN]" if t.requires_admin else ""
        print(f"  {t.id:34} {preset_tag}{adm}  {t.name}")
    print("\nUse --enable ID to include opt-in items (e.g. --enable browser.edge.cookies).")
    return 0


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(argv) if argv is not None else sys.argv[1:]
    args = build_parser().parse_args(argv)
    settings = load_settings()
    if not raw_argv:
        print("No flags given - running safe PREVIEW of the Standard preset (nothing is deleted).")
        print("For the graphical window run CleanUpModern.exe. Use --help for all options.\n")

    # Standalone configuration actions (can be combined with --autorun/--schedule)
    did_config_action = False
    if args.autorun:
        ok, msg = set_autorun(args.autorun == "on")
        print(msg)
        if not ok:
            return 2
        did_config_action = True

    if args.schedule or args.unschedule:
        if args.schedule and args.unschedule:
            print("Choose either --schedule or --unschedule, not both.")
            return 2
        ok, msg = manage_scheduled_task(
            create=args.schedule,
            task_name=args.task_name,
            time_str=args.schedule_time,
            every=args.schedule_every,
        )
        print(msg)
        if args.schedule and not ok and not is_admin():
            print("Tip: creating a scheduled task that runs elevated may require running this command as Administrator.")
        if not ok:
            return 2
        did_config_action = True

    if did_config_action and not (args.list or args.dry_run or args.auto or args.execute):
        return 0

    if args.elevate and not is_admin():
        ok = elevate_current_process()
        if ok:
            print("Relaunched elevated via UAC.")
            return 0
        print("Elevation cancelled or failed.")
        return 2

    # Apply CLI safety overrides to a runtime settings copy
    rt = Settings.from_dict(settings.to_dict())
    if args.min_age is not None:
        rt.min_age_minutes = max(0, args.min_age)
    if args.defer_reboot:
        rt.defer_reboot = True
    if args.wipe is not None:
        rt.wipe_passes = args.wipe

    tasks = build_all_tasks(rt)
    if args.list:
        return list_tasks_cli(tasks)

    # Determine selected tasks
    if args.preset:
        base_ids = select_task_ids_for_preset(tasks, rt, args.preset)
        preset_label = args.preset
    elif args.auto or args.execute or args.close_browsers:
        # Mirror original -AutoRun: use saved GUI settings unless --preset given
        base_ids = select_task_ids_for_preset(tasks, rt)
        preset_label = f"saved({rt.preset})"
    else:
        base_ids = select_task_ids_for_preset(tasks, rt, "standard")
        preset_label = "standard"

    chosen = _filter_tasks(tasks, base_ids, args)
    if not chosen:
        print("No tasks selected to run. Use --list to see available task IDs.")
        return 2

    # Determine dry-run vs real clean
    if args.dry_run:
        dry_run = True
    elif args.auto:
        dry_run = False
    elif args.execute:
        dry_run = False
    else:
        # Safe default: plain CLI invocation without --yes/--auto previews only
        dry_run = True

    quiet = args.quiet or args.json or args.auto

    # Close running browsers/apps if requested (real runs only)
    if args.close_browsers and not dry_run:
        procs: set[str] = set()
        for t in chosen:
            procs.update(t.processes)
        if procs:
            if not quiet:
                print("Gracefully closing running apps:", ", ".join(sorted(procs)))
            still, _ = close_processes_gracefully(sorted(procs), timeout_sec=15)
            if still and not quiet:
                print("Still running after graceful close request (their locked files will be skipped):", ", ".join(still))

    engine = CleanEngine(rt)

    def on_start(i, n, task):
        if not quiet:
            verb = "Scanning" if dry_run else "Cleaning"
            print(f"[{i + 1}/{n}] {verb} {task.name}...", flush=True)

    def on_done(i, n, task, res):
        if not quiet and res.skipped_reason:
            print(f"      -> skipped ({res.skipped_reason})", flush=True)

    summary = engine.run(
        chosen,
        dry_run=dry_run,
        preset_name=preset_label,
        on_task_start=on_start,
        on_task_done=on_done,
        write_report=not args.no_report,
        report_format=args.format,
        report_path=args.log or None,
    )

    if args.json:
        print(json.dumps(summary.to_dict(include_details=True), indent=2, ensure_ascii=False))
    elif args.auto:
        # Minimal single-line status for background/scheduled runs
        rec = f", {summary.total_records:,} records" if summary.total_records else ""
        print(
            f"CleanUp! Modern auto clean done: recovered {format_bytes(summary.total_bytes)} "
            f"from {summary.total_files:,} files{rec}. Log: {summary.report_path or '(none)'}"
        )
    else:
        print("\n" + "=" * 72)
        if dry_run:
            rec = f", {summary.total_records:,} records" if summary.total_records else ""
            print(f"PREVIEW (nothing deleted): {format_bytes(summary.total_bytes)} reclaimable across {summary.total_files:,} files{rec}.")
        else:
            rec = f", {summary.total_records:,} records" if summary.total_records else ""
            print(f"CleanUp! finished: recovered {format_bytes(summary.total_bytes)} from {summary.total_files:,} files{rec}.")
        print(
            f"Duration: {summary.duration_sec:.1f}s | Skipped locked: {summary.total_locked:,} | "
            f"Registry/list entries: {summary.total_registry_items:,}"
        )
        for r in summary.results:
            b = r.found_bytes if dry_run else r.deleted_bytes
            n = r.found_files if dry_run else r.deleted_files
            records = r.records_found if dry_run else r.records_removed
            tag = f" [{r.skipped_reason}]" if r.skipped_reason else ""
            extra = f" (+{r.deferred_reboot} deferred to reboot)" if r.deferred_reboot else ""
            if b or n or r.registry_items or tag or extra or records:
                detail = f"{format_bytes(b)} ({n:,} files)"
                if records and not b:
                    detail = f"{records:,} records"
                elif records:
                    detail = f"{format_bytes(b)} ({n:,} files, {records:,} records)"
                print(f"  - {r.name}: {detail}{extra}{tag}")
        if summary.report_path:
            print(f"\nReport saved: {summary.report_path}")
        if summary.report_error:
            print(f"\nReport write warning: {summary.report_error}")
        if dry_run and not args.dry_run:
            print("Tip: re-run with --yes (or --execute) to actually delete these items.")

    if settings.sound_on_finish and not dry_run and not args.json:
        try:
            winsound.MessageBeep(winsound.MB_OK)
        except Exception:
            pass

    if summary.cancelled:
        return 1
    # Only signal failure if literally every selected task failed
    non_skipped = [r for r in summary.results if r.task_id != "__report__" and not r.skipped_reason]
    if non_skipped and all(r.failed > 0 and r.deleted_files == 0 and r.deleted_bytes == 0 for r in non_skipped):
        return 1
    return 0
