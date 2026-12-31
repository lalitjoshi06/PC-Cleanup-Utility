"""Additional non-destructive hardening tests.

All operations run against temp fixtures only. No real user caches are touched.
"""

from __future__ import annotations

import csv
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from cleanupmodern.config import Settings, load_settings
from cleanupmodern.engine import CleanEngine, write_report_file
from cleanupmodern.models import Task, RunSummary, TaskResult
from cleanupmodern import special


class TempBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="cum_hard_"))
        self.logdir = self.tmp / "reports"
        self.logdir.mkdir(parents=True, exist_ok=True)
        self.settings = Settings(log_dir=str(self.logdir), write_report=True, report_format="html")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_task(self, task: Task, dry_run: bool, settings: Settings | None = None, **kw):
        eng = CleanEngine(settings or self.settings)
        with mock.patch("cleanupmodern.engine.data_dir", return_value=self.tmp / "appdata"):
            (self.tmp / "appdata").mkdir(exist_ok=True)
            summary = eng.run([task], dry_run=dry_run, preset_name="test", update_lifetime_stats=False, **kw)
        return summary, summary.results[0]


class TestDedupAndOverlap(TempBase):
    def test_overlap_between_dirs_and_files_not_double_counted(self):
        cache = self.tmp / "cache"
        cache.mkdir()
        f = cache / "a.tmp"
        f.write_bytes(b"x" * 1234)
        t = Task(id="t.overlap", category="Windows System", name="Overlap", level=1,
                 dirs=[str(cache)], files=[str(f)])
        s_dry, r_dry = self.run_task(t, dry_run=True)
        self.assertEqual(r_dry.found_files, 1)
        self.assertEqual(r_dry.found_bytes, 1234)
        self.assertTrue(f.exists())
        s_real, r_real = self.run_task(t, dry_run=False)
        self.assertEqual(r_real.deleted_files, 1)
        self.assertEqual(r_real.deleted_bytes, 1234)
        self.assertFalse(f.exists())
        self.assertTrue(cache.exists())

    def test_nested_roots_not_double_counted(self):
        root = self.tmp / "root"
        child = root / "child"
        child.mkdir(parents=True)
        (root / "a.tmp").write_bytes(b"a" * 10)
        (child / "b.tmp").write_bytes(b"b" * 20)
        t = Task(id="t.nested", category="Windows System", name="Nested", level=1,
                 dirs=[str(root), str(child)])
        _, r = self.run_task(t, dry_run=True)
        self.assertEqual(r.found_files, 2)
        self.assertEqual(r.found_bytes, 30)


class TestReports(TempBase):
    def _summary(self, dry_run=False):
        s = RunSummary(timestamp="2026-12-30 12:00:00", dry_run=dry_run, preset="standard", admin=False, duration_sec=1.2)
        s.results.append(TaskResult(task_id="win.user_temp", name="User temp", category="Windows System",
                                    dry_run=dry_run, found_bytes=2048, found_files=3, deleted_bytes=2048, deleted_files=3))
        s.results.append(TaskResult(task_id="browser.edge.cookies", name="Edge cookies", category="Browsers",
                                    dry_run=dry_run, records_found=5 if dry_run else 0, records_removed=0 if dry_run else 5,
                                    found_files=5 if dry_run else 1, deleted_files=0 if dry_run else 1,
                                    found_bytes=0, deleted_bytes=0))
        return s

    def test_all_report_formats_written(self):
        for fmt in ("html", "txt", "csv", "json"):
            s = self._summary(dry_run=False)
            p = write_report_file(s, self.settings, report_format=fmt, report_path=str(self.logdir / f"r.{fmt}"))
            self.assertTrue(p.exists(), fmt)
            text = p.read_text(encoding="utf-8-sig")
            self.assertIn("User temp", text)
            if fmt == "json":
                data = json.loads(text)
                # 3 regular files + 1 compacted DB file (records tracked separately)
                self.assertEqual(data["total_files"], 4)
                self.assertEqual(data["total_bytes"], 2048)
                self.assertEqual(data["total_records"], 5)
                self.assertEqual(len(data["results"]), 2)
            if fmt == "csv":
                rows = list(csv.reader(text.splitlines()))
                self.assertGreaterEqual(len(rows), 3)
                self.assertIn("Category", rows[0])

    def test_report_path_saved_in_last_run_json(self):
        cache = self.tmp / "cache"
        cache.mkdir()
        (cache / "f.bin").write_bytes(b"abc")
        t = Task(id="t.rep", category="Windows System", name="Rep", level=1, dirs=[str(cache)])
        eng = CleanEngine(self.settings)
        appdata = self.tmp / "appdata"
        appdata.mkdir(exist_ok=True)
        with mock.patch("cleanupmodern.engine.data_dir", return_value=appdata):
            summary = eng.run([t], dry_run=True, preset_name="test", update_lifetime_stats=False)
        self.assertTrue(summary.report_path)
        last = json.loads((appdata / "last_run.json").read_text(encoding="utf-8"))
        self.assertEqual(last["report_path"], summary.report_path)


class TestDeferReboot(TempBase):
    def test_defer_reboot_success_marks_deferred_not_deleted(self):
        cache = self.tmp / "cache"
        cache.mkdir()
        f = cache / "lockedish.bin"
        f.write_bytes(b"payload")
        t = Task(id="t.defer", category="Windows System", name="Defer", level=1, files=[str(f)], defer_reboot_default=True)
        eng = CleanEngine(self.settings)
        with mock.patch("cleanupmodern.engine.data_dir", return_value=self.tmp / "appdata"):
            (self.tmp / "appdata").mkdir(exist_ok=True)
            with mock.patch("cleanupmodern.engine.os.remove", side_effect=PermissionError(13, "denied")):
                with mock.patch("cleanupmodern.engine.schedule_reboot_delete", return_value=True) as sched:
                    summary = eng.run([t], dry_run=False, preset_name="test", update_lifetime_stats=False)
        r = summary.results[0]
        self.assertEqual(r.deleted_files, 0)
        self.assertEqual(r.deleted_bytes, 0)
        self.assertEqual(r.deferred_reboot, 1)
        self.assertTrue(sched.called)

    def test_locked_file_non_admin_real_behavior_no_delete_count(self):
        cache = self.tmp / "cache"
        cache.mkdir()
        locked = cache / "locked.bin"
        free = cache / "free.bin"
        locked.write_bytes(b"locked")
        free.write_bytes(b"free")
        f = open(locked, "r+b")
        try:
            t = Task(id="t.lock", category="Windows System", name="Lock", level=1, dirs=[str(cache)])
            _, r = self.run_task(t, dry_run=False)
        finally:
            f.close()
        self.assertTrue(locked.exists())
        self.assertFalse(free.exists())
        self.assertEqual(r.deleted_files, 1)
        self.assertGreaterEqual(r.skipped_locked, 1)
        self.assertEqual(r.deleted_bytes, 4)


class TestEngineControls(TempBase):
    def test_cancel_stops_before_next_task(self):
        cache = self.tmp / "cache"
        cache.mkdir()
        (cache / "a.bin").write_bytes(b"a" * 10)
        t1 = Task(id="t1", category="Windows System", name="T1", level=1, dirs=[str(cache)])
        t2 = Task(id="t2", category="Windows System", name="T2", level=1, dirs=[str(cache)])
        eng = CleanEngine(self.settings)
        seen = []
        def on_done(i, n, task, res):
            seen.append(task.id)
            eng.cancel()
        with mock.patch("cleanupmodern.engine.data_dir", return_value=self.tmp / "appdata"):
            (self.tmp / "appdata").mkdir(exist_ok=True)
            summary = eng.run([t1, t2], dry_run=True, preset_name="test", update_lifetime_stats=False, on_task_done=on_done)
        self.assertTrue(summary.cancelled)
        self.assertEqual(seen, ["t1"])
        self.assertEqual(len(summary.results), 1)

    def test_pause_resume(self):
        cache = self.tmp / "cache"
        cache.mkdir()
        for i in range(5):
            (cache / f"f{i}.bin").write_bytes(b"x" * 10)
        t = Task(id="t.pause", category="Windows System", name="Pause", level=1, dirs=[str(cache)])
        eng = CleanEngine(self.settings)
        eng.pause()
        result = {}

        def run():
            with mock.patch("cleanupmodern.engine.data_dir", return_value=self.tmp / "appdata"):
                (self.tmp / "appdata").mkdir(exist_ok=True)
                result["summary"] = eng.run([t], dry_run=True, preset_name="test", update_lifetime_stats=False)

        import threading
        th = threading.Thread(target=run, daemon=True)
        th.start()
        time.sleep(0.4)
        self.assertTrue(th.is_alive(), "engine should be paused")
        eng.resume()
        th.join(timeout=10)
        self.assertFalse(th.is_alive())
        self.assertEqual(result["summary"].results[0].found_files, 5)


class TestCLISubprocess(TempBase):
    def test_real_clean_on_temp_only_env(self):
        # Isolated profile dirs so no real user caches are touched.
        appdata = self.tmp / "AppDataRoaming"
        local = self.tmp / "LocalAppData"
        temp = local / "Temp"
        temp.mkdir(parents=True)
        (temp / "junk.tmp").write_bytes(b"z" * 321)
        env = dict(os.environ)
        env["APPDATA"] = str(appdata)
        env["LOCALAPPDATA"] = str(local)
        env["TEMP"] = str(temp)
        env["TMP"] = str(temp)
        # Run in-process with patched env so we don't depend on subprocess interpreter packages.
        from io import StringIO
        from cleanupmodern import cli
        buf = StringIO()
        with mock.patch.dict(os.environ, env, clear=False):
            with mock.patch("sys.stdout", buf):
                rc = cli.main(["--yes", "--only", "win.user_temp", "--no-report", "--json"])
        self.assertEqual(rc, 0, buf.getvalue())
        data = json.loads(buf.getvalue())
        self.assertFalse(data["dry_run"])
        self.assertFalse((temp / "junk.tmp").exists())
        self.assertTrue((local / "CleanUpModern" / "last_run.json").exists())

    def test_autorun_schedule_args_do_not_touch_real_task_when_mocked(self):
        # Ensure CLI routes to handlers and exits cleanly when mocked (no real schtasks/Run key touched).
        env = dict(os.environ)
        env["APPDATA"] = str(self.tmp / "AppDataRoaming")
        env["LOCALAPPDATA"] = str(self.tmp / "LocalAppData")
        from io import StringIO
        from cleanupmodern import cli
        buf = StringIO()
        with mock.patch.dict(os.environ, env, clear=False):
            with mock.patch("cleanupmodern.cli.manage_scheduled_task", return_value=(True, "ok-schedule")) as sched:
                with mock.patch("cleanupmodern.cli.set_autorun", return_value=(True, "ok-autorun")) as auto:
                    with mock.patch("sys.stdout", buf):
                        rc = cli.main(["--autorun", "on", "--schedule", "--schedule-time", "04:00", "--schedule-every", "daily"])
        self.assertEqual(rc, 0, buf.getvalue())
        self.assertTrue(auto.called)
        self.assertTrue(sched.called)
        self.assertIn("ok-autorun", buf.getvalue())
        self.assertIn("ok-schedule", buf.getvalue())


class TestSpecialSafety(TempBase):
    def test_custom_dirs_skips_junction_target(self):
        outside = self.tmp / "outside"
        outside.mkdir()
        precious = outside / "precious.txt"
        precious.write_bytes(b"do not delete")
        inside = self.tmp / "inside"
        inside.mkdir()
        # junction inside a custom dir root
        junction = inside / "junction"
        subprocess.run(["cmd.exe", "/c", "mklink", "/J", str(junction), str(outside)], capture_output=True)
        (inside / "ok.tmp").write_bytes(b"x")
        s = Settings(log_dir=str(self.logdir), custom_dirs=[str(inside)], custom_dirs_enabled=True)
        t = Task(id="custom.dirs", category="Custom", name="Custom", level=4, special="custom_dirs")
        _, r = self.run_task(t, dry_run=False, settings=s)
        self.assertFalse((inside / "ok.tmp").exists())
        self.assertTrue(precious.exists())
        self.assertEqual(precious.read_bytes(), b"do not delete")

    def test_sqlite_history_clean_end_to_end_with_real_copy(self):
        # Build synthetic Chromium History DB
        profile = self.tmp / "profile"
        profile.mkdir()
        db = profile / "History"
        conn = sqlite3.connect(str(db))
        conn.execute("CREATE TABLE urls (id INTEGER PRIMARY KEY, url TEXT)")
        conn.execute("CREATE TABLE visits (id INTEGER PRIMARY KEY, url INTEGER)")
        conn.execute("CREATE TABLE downloads (id INTEGER PRIMARY KEY, target_path TEXT)")
        conn.execute("CREATE TABLE downloads_url_chains (id INTEGER PRIMARY KEY)")
        conn.execute("INSERT INTO urls VALUES (1, 'https://example.com')")
        conn.execute("INSERT INTO visits VALUES (1, 1)")
        conn.execute("INSERT INTO downloads VALUES (1, 'C:/tmp/file.zip')")
        conn.execute("INSERT INTO downloads_url_chains VALUES (1)")
        conn.commit(); conn.close()

        t = Task(id="browser.test.history", category="Browsers", name="History", level=4,
                 special="chromium_history", processes=["nonexistentbrowser.exe"],
                 params={"db_paths": [str(db)], "browser_name": "TestBrowser"})
        sset = Settings(log_dir=str(self.logdir), write_report=False)
        _, r = self.run_task(t, dry_run=False, settings=sset)
        self.assertFalse(r.skipped_reason)
        self.assertEqual(r.deleted_files, 1)
        c = sqlite3.connect(str(db))
        urls = c.execute("SELECT COUNT(*) FROM urls").fetchone()[0]
        visits = c.execute("SELECT COUNT(*) FROM visits").fetchone()[0]
        downloads = c.execute("SELECT COUNT(*) FROM downloads").fetchone()[0]
        c.close()
        self.assertEqual((urls, visits), (0, 0))
        # downloads must remain for history-only task
        self.assertEqual(downloads, 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
