"""Non-destructive unit & integration tests for CleanUp! Modern.

Every file/registry test runs exclusively on temporary fixtures created by the test itself.
Never touches real browser profiles, real caches or real MRU keys.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
import winreg
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from cleanupmodern.config import Settings
from cleanupmodern.models import Task
from cleanupmodern.engine import CleanEngine
from cleanupmodern import special, sqlite_clean
from cleanupmodern.safety import norm_path, to_long_path


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def create_junction(link_dir: Path, target_dir: Path) -> bool:
    """Create an NTFS directory junction without needing admin privileges."""
    cp = subprocess.run(
        ["cmd.exe", "/c", "mklink", "/J", str(link_dir), str(target_dir)],
        capture_output=True, text=True,
    )
    return cp.returncode == 0 and link_dir.exists()


class TempBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="cum_test_"))
        self.logdir = self.tmp / "reports"
        self.logdir.mkdir(parents=True, exist_ok=True)
        self.settings = Settings(log_dir=str(self.logdir), write_report=True, report_format="html")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def make_engine(self, settings: Settings | None = None) -> CleanEngine:
        eng = CleanEngine(settings or self.settings)
        return eng

    def run_task(self, task: Task, dry_run: bool, settings: Settings | None = None, **kw):
        eng = self.make_engine(settings)
        # Redirect data_dir() so last_run.json goes to temp, never real %LOCALAPPDATA%
        with mock.patch("cleanupmodern.engine.data_dir", return_value=self.tmp / "appdata"):
            (self.tmp / "appdata").mkdir(exist_ok=True)
            summary = eng.run([task], dry_run=dry_run, preset_name="test", update_lifetime_stats=False, **kw)
        return summary.results[0]


class TestFileSafety(TempBase):
    def test_dry_run_counts_exactly_and_deletes_nothing(self):
        cache = self.tmp / "cache"
        (cache / "sub" / "deep").mkdir(parents=True)
        f1 = cache / "a.bin"
        f2 = cache / "sub" / "b.bin"
        f3 = cache / "sub" / "deep" / "c.bin"
        f1.write_bytes(b"x" * 1000)
        f2.write_bytes(b"y" * 2000)
        f3.write_bytes(b"z" * 3000)

        t = Task(id="t1", category="Windows System", name="Fixture cache", level=1, dirs=[str(cache)])
        res = self.run_task(t, dry_run=True)

        self.assertEqual(res.found_files, 3)
        self.assertEqual(res.found_bytes, 6000)
        self.assertEqual(res.deleted_files, 0)
        self.assertTrue(f1.exists() and f2.exists() and f3.exists())
        self.assertTrue(cache.exists())
        self.assertTrue(res.report_path if hasattr(res, "report_path") else True)

    def test_real_clean_keeps_root_and_never_follows_junction(self):
        outside = self.tmp / "outside_precious"
        outside.mkdir()
        precious = outside / "do_not_touch.txt"
        precious.write_bytes(b"IMPORTANT USER DATA" * 100)

        cache = self.tmp / "cache_root"
        (cache / "inner").mkdir(parents=True)
        (cache / "top.txt").write_bytes(b"abc" * 100)
        (cache / "inner" / "nested.txt").write_bytes(b"def" * 100)

        junction_created = create_junction(cache / "link_out", outside)
        self.assertTrue(junction_created, "mklink /J should succeed on NTFS without admin")

        t = Task(id="t2", category="Windows System", name="Fixture", level=1, dirs=[str(cache)])
        res = self.run_task(t, dry_run=False)

        # Root cache folder itself is preserved
        self.assertTrue(cache.exists() and cache.is_dir())
        # All regular files inside deleted
        self.assertFalse((cache / "top.txt").exists())
        self.assertFalse((cache / "inner" / "nested.txt").exists())
        self.assertGreaterEqual(res.deleted_files, 2)
        # CRITICAL: junction target NEVER touched!
        self.assertTrue(precious.exists(), "Junction target file must never be deleted!")
        self.assertEqual(precious.read_bytes(), b"IMPORTANT USER DATA" * 100)

    def test_root_directory_itself_never_removed_even_when_fully_cleaned(self):
        cache = self.tmp / "only_this_root"
        (cache / "empty_sub").mkdir(parents=True)
        (cache / "file.log").write_text("hello")
        t = Task(id="t3", category="Windows System", name="Fixture", level=1, dirs=[str(cache)])
        res = self.run_task(t, dry_run=False)
        self.assertEqual(res.deleted_files, 1)
        self.assertTrue(cache.exists())
        self.assertFalse((cache / "empty_sub").exists(), "Empty child subdir should be pruned")

    def test_min_age_filter_protects_recent_files(self):
        cache = self.tmp / "age_cache"
        cache.mkdir()
        old_f = cache / "old.tmp"
        new_f = cache / "new.tmp"
        old_f.write_bytes(b"o" * 500)
        new_f.write_bytes(b"n" * 700)
        old_time = time.time() - 7200  # 2 hours ago
        os.utime(old_f, (old_time, old_time))

        s = Settings(log_dir=str(self.logdir), min_age_minutes=60)
        t = Task(id="t4", category="Windows System", name="Age", level=1, dirs=[str(cache)])
        res_dry = self.run_task(t, dry_run=True, settings=s)
        self.assertEqual(res_dry.found_files, 1)
        self.assertEqual(res_dry.found_bytes, 500)
        self.assertEqual(res_dry.skipped_recent, 1)

        res_real = self.run_task(t, dry_run=False, settings=s)
        self.assertFalse(old_f.exists())
        self.assertTrue(new_f.exists())

    def test_locked_file_skipped_not_failed(self):
        cache = self.tmp / "locked_cache"
        cache.mkdir()
        locked = cache / "locked.bin"
        locked.write_bytes(b"locked-data")
        free = cache / "free.bin"
        free.write_bytes(b"free-data")

        f = open(locked, "r+b")
        try:
            t = Task(id="t5", category="Windows System", name="Lock", level=1, dirs=[str(cache)])
            res = self.run_task(t, dry_run=False)
            self.assertTrue(locked.exists(), "Locked file must survive")
            self.assertFalse(free.exists(), "Unlocked file should be deleted")
            self.assertGreaterEqual(res.skipped_locked + res.deferred_reboot, 1)
        finally:
            f.close()

    def test_deep_long_paths_over_260_chars(self):
        cache = self.tmp / "deep_root"
        cache.mkdir()
        # Build a deep path exceeding 300 characters
        cur = to_long_path(str(cache))
        seg = "segment_with_a_long_directory_name_0123456789abcdef"
        for i in range(7):
            cur = os.path.join(cur, f"{seg}_{i}")
        os.makedirs(cur, exist_ok=True)
        deep_file = os.path.join(cur, "deep_cache_payload.bin")
        with open(deep_file, "wb") as fh:
            fh.write(b"A" * 4096)
        self.assertGreater(len(deep_file), 290)

        t = Task(id="t6", category="Windows System", name="Deep", level=1, dirs=[str(cache)])
        res_dry = self.run_task(t, dry_run=True)
        self.assertEqual(res_dry.found_files, 1)
        self.assertEqual(res_dry.found_bytes, 4096)

        res_real = self.run_task(t, dry_run=False)
        self.assertEqual(res_real.deleted_files, 1)
        self.assertFalse(os.path.exists(deep_file))
        self.assertTrue(cache.exists())

    def test_file_glob_patterns_and_wipe_mode(self):
        cache = self.tmp / "glob_cache"
        cache.mkdir()
        (cache / "one.log").write_bytes(b"L" * 1000)
        (cache / "two.log").write_bytes(b"M" * 2000)
        (cache / "keep.txt").write_bytes(b"K" * 500)

        s = Settings(log_dir=str(self.logdir), wipe_passes=1, wipe_max_mb=10)
        t = Task(id="t7", category="Windows System", name="Glob", level=1, files=[str(cache / "*.log")])
        res = self.run_task(t, dry_run=False, settings=s)
        self.assertEqual(res.deleted_files, 2)
        self.assertFalse((cache / "one.log").exists())
        self.assertTrue((cache / "keep.txt").exists())


class TestSQLiteCleaning(TempBase):
    def _make_chromium_cookies_db(self, path: Path, wal: bool = True):
        conn = sqlite3.connect(str(path))
        if wal:
            conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("CREATE TABLE cookies (creation_utc INTEGER, host_key TEXT, name TEXT, value TEXT, path TEXT, expires_utc INTEGER)")
        rows = [
            (1, ".example.com", "session", "abc", "/", 9999999999),
            (2, "sub.example.com", "pref", "def", "/", 9999999999),
            (3, ".github.com", "user_session", "xyz", "/", 9999999999),
            (4, "mail.google.com", "auth", "123", "/", 9999999999),
        ]
        conn.executemany("INSERT INTO cookies VALUES (?,?,?,?,?,?)", rows)
        conn.commit()
        if wal:
            # Keep connection open briefly so WAL isn't checkpointed away, copy happens while open? Close cleanly instead:
            conn.execute("PRAGMA wal_checkpoint(FULL)")
        conn.close()
        # Force WAL mode with a non-empty WAL frame on disk
        if wal:
            c2 = sqlite3.connect(str(path))
            c2.execute("PRAGMA journal_mode=WAL")
            c2.execute("INSERT INTO cookies VALUES (5, '.walexample.com', 'inwal', 'walval', '/', 9999999999)")
            c2.commit()
            # Deliberately do NOT close cleanly here? Closing checkpoints WAL, which is fine;
            # also test with un-checkpointed WAL by keeping a second connection open during clean.
            c2.close()

    def test_chromium_cookie_whitelist_and_subdomains(self):
        db = self.tmp / "Network" / "Cookies"
        db.parent.mkdir(parents=True)
        self._make_chromium_cookies_db(db, wal=True)

        ok, affected, freed, msg = sqlite_clean.edit_sqlite_database(
            str(db), sqlite_clean.chromium_cookies_mutate(["example.com"])
        )
        self.assertTrue(ok, msg)
        self.assertEqual(affected, 3)  # github + mail.google + walexample (not a subdomain of example.com) removed

        conn = sqlite3.connect(str(db))
        hosts = sorted(r[0] for r in conn.execute("SELECT host_key FROM cookies"))
        chk = conn.execute("PRAGMA integrity_check").fetchone()[0]
        conn.close()
        self.assertEqual(chk, "ok")
        self.assertEqual(hosts, [".example.com", "sub.example.com"])

        # Leftover WAL/SHM from old DB must not exist to corrupt replaced DB
        self.assertFalse(Path(str(db) + "-wal").exists())

    def test_chromium_cookie_wal_frames_preserved_via_copy(self):
        # Test copying while a -wal file exists (browser crashed leaving WAL behind)
        db = self.tmp / "wal_test" / "Cookies"
        db.parent.mkdir(parents=True)
        conn = sqlite3.connect(str(db))
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("CREATE TABLE cookies (host_key TEXT, name TEXT)")
        conn.execute("INSERT INTO cookies VALUES ('.keepme.org', 'k1')")
        conn.commit()
        conn.execute("PRAGMA wal_checkpoint(FULL)")
        conn.execute("INSERT INTO cookies VALUES ('.deleteme.org', 'd1')")
        conn.commit()
        # Copy DB + WAL manually to simulate a crashed browser's files on disk
        snap_dir = self.tmp / "crashed_snapshot"
        snap_dir.mkdir()
        shutil.copy2(db, snap_dir / "Cookies")
        if Path(str(db) + "-wal").exists():
            shutil.copy2(str(db) + "-wal", snap_dir / "Cookies-wal")
        conn.close()

        target = snap_dir / "Cookies"
        ok, affected, _, msg = sqlite_clean.edit_sqlite_database(
            str(target), sqlite_clean.chromium_cookies_mutate(["keepme.org"])
        )
        self.assertTrue(ok, msg)
        self.assertEqual(affected, 1)
        c = sqlite3.connect(str(target))
        rows = [r[0] for r in c.execute("SELECT host_key FROM cookies")]
        c.close()
        self.assertEqual(rows, [".keepme.org"])

    def test_firefox_history_preserves_bookmarks(self):
        db = self.tmp / "places.sqlite"
        conn = sqlite3.connect(str(db))
        conn.execute("CREATE TABLE moz_places (id INTEGER PRIMARY KEY, url TEXT, title TEXT)")
        conn.execute("CREATE TABLE moz_bookmarks (id INTEGER PRIMARY KEY, fk INTEGER, title TEXT)")
        conn.execute("CREATE TABLE moz_historyvisits (id INTEGER PRIMARY KEY, place_id INTEGER, visit_date INTEGER)")
        conn.execute("CREATE TABLE moz_inputhistory (id INTEGER PRIMARY KEY, place_id INTEGER)")
        # URL 1 bookmarked, URL 2 visited only
        conn.execute("INSERT INTO moz_places VALUES (1, 'https://important-bookmark.com/page', 'Bookmark')")
        conn.execute("INSERT INTO moz_places VALUES (2, 'https://random-history.com/', 'Random')")
        conn.execute("INSERT INTO moz_bookmarks VALUES (10, 1, 'My Important Bookmark')")
        conn.execute("INSERT INTO moz_historyvisits VALUES (100, 1, 12345)")
        conn.execute("INSERT INTO moz_historyvisits VALUES (101, 2, 12346)")
        conn.execute("INSERT INTO moz_inputhistory VALUES (1, 2)")
        conn.commit()
        conn.close()

        ok, affected, _, msg = sqlite_clean.edit_sqlite_database(str(db), sqlite_clean.firefox_history_mutate())
        self.assertTrue(ok, msg)

        c = sqlite3.connect(str(db))
        places = c.execute("SELECT id, url FROM moz_places").fetchall()
        bmarks = c.execute("SELECT fk, title FROM moz_bookmarks").fetchall()
        visits = c.execute("SELECT COUNT(*) FROM moz_historyvisits").fetchone()[0]
        c.close()
        self.assertEqual(places, [(1, "https://important-bookmark.com/page")])
        self.assertEqual(bmarks, [(1, "My Important Bookmark")])
        self.assertEqual(visits, 0)

    def test_browser_running_skips_sqlite_and_leaves_db_untouched(self):
        db = self.tmp / "Cookies"
        conn = sqlite3.connect(str(db))
        conn.execute("CREATE TABLE cookies (host_key TEXT, name TEXT)")
        conn.execute("INSERT INTO cookies VALUES ('.a.com', 'x')")
        conn.commit()
        conn.close()
        before_hash = sha256(db)

        t = Task(
            id="browser.edge.cookies", category="Browsers", name="Edge Cookies", level=4,
            special="chromium_cookies", processes=["msedge.exe"],
            params={"db_paths": [str(db)], "browser_name": "Microsoft Edge"},
        )
        with mock.patch("cleanupmodern.special.get_process_names_running", return_value=["msedge.exe"]):
            res = self.run_task(t, dry_run=False)
        self.assertTrue(res.skipped_reason)
        self.assertEqual(sha256(db), before_hash, "Database must be byte-identical when browser is running")


class TestRegistryAndCustom(TempBase):
    TEST_REG_SUB = r"Software\CleanUpModern_UnitTest_MRU"

    def tearDown(self):
        # Always clean up our own test registry key
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.TEST_REG_SUB, 0, winreg.KEY_READ | winreg.KEY_WRITE) as k:
                names = []
                i = 0
                while True:
                    try:
                        names.append(winreg.EnumValue(k, i)[0])
                        i += 1
                    except OSError:
                        break
                for n in names:
                    try:
                        winreg.DeleteValue(k, n)
                    except OSError:
                        pass
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, self.TEST_REG_SUB)
        except OSError:
            pass
        super().tearDown()

    def test_registry_mru_isolated_key_dry_and_real(self):
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, self.TEST_REG_SUB) as k:
            winreg.SetValueEx(k, "a", 0, winreg.REG_SZ, "cmd.exe")
            winreg.SetValueEx(k, "b", 0, winreg.REG_SZ, "notepad.exe")
            winreg.SetValueEx(k, "MRUList", 0, winreg.REG_SZ, "ba")

        t = Task(
            id="priv.test_mru", category="Privacy & Explorer", name="Test MRU", level=4,
            special="registry_mru",
            params={"keys": [(winreg.HKEY_CURRENT_USER, self.TEST_REG_SUB, False)]},
        )
        res_dry = self.run_task(t, dry_run=True)
        self.assertEqual(res_dry.registry_items, 2)
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.TEST_REG_SUB) as k:
            self.assertEqual(winreg.QueryValueEx(k, "a")[0], "cmd.exe")

        res_real = self.run_task(t, dry_run=False)
        self.assertEqual(res_real.registry_items, 2)
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.TEST_REG_SUB) as k:
            names = []
            i = 0
            while True:
                try:
                    names.append(winreg.EnumValue(k, i)[0])
                    i += 1
                except OSError:
                    break
            self.assertIn("MRUList", names)
            self.assertNotIn("a", names)
            self.assertNotIn("b", names)
            self.assertEqual(winreg.QueryValueEx(k, "MRUList")[0], "")

    def test_custom_dirs_and_file_patterns(self):
        d1 = self.tmp / "custom_clean_dir"
        d1.mkdir()
        (d1 / "a.tmp").write_bytes(b"1" * 100)
        (d1 / "b.tmp").write_bytes(b"2" * 200)

        d2 = self.tmp / "other_dir"
        d2.mkdir()
        (d2 / "match.log").write_bytes(b"3" * 300)
        (d2 / "keep.txt").write_bytes(b"4" * 400)

        s = Settings(
            log_dir=str(self.logdir),
            custom_dirs=[str(d1), str(d2 / "*.log")],
            custom_dirs_enabled=True,
        )
        t = Task(id="custom.dirs", category="Custom", name="Custom test", level=4, special="custom_dirs")
        res = self.run_task(t, dry_run=False, settings=s)
        self.assertFalse((d1 / "a.tmp").exists())
        self.assertFalse((d1 / "b.tmp").exists())
        self.assertTrue(d1.exists())
        self.assertFalse((d2 / "match.log").exists())
        self.assertTrue((d2 / "keep.txt").exists())


class TestDomainHelpers(unittest.TestCase):
    def test_normalize_and_keep_matching(self):
        self.assertEqual(sqlite_clean.normalize_domain("https://Sub.Example.com:8443/path?q=1"), "sub.example.com")
        self.assertEqual(sqlite_clean.normalize_domain(".Google.COM."), "google.com")
        keep = ["example.com"]
        self.assertTrue(sqlite_clean.domain_is_kept(".sub.example.com", keep))
        self.assertTrue(sqlite_clean.domain_is_kept("EXAMPLE.COM", keep))
        self.assertFalse(sqlite_clean.domain_is_kept("notexample.com", keep), "Must not match suffix trick domains!")
        self.assertFalse(sqlite_clean.domain_is_kept("evil-example.com", keep))


class TestCLINonDestructive(unittest.TestCase):
    def test_cli_list_and_json_dry_run(self):
        env = dict(os.environ)
        cp = subprocess.run(
            [sys.executable, str(ROOT / "run.py"), "--list"],
            capture_output=True, text=True, timeout=60, env=env,
        )
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertIn("browser.edge.cache", cp.stdout)
        self.assertIn("win.user_temp", cp.stdout)

        # JSON dry-run on only a guaranteed temp fixture via CLI is tested in engine tests;
        # here verify CLI refuses to run non-existent --only selection and defaults to preview otherwise.
        cp2 = subprocess.run(
            [sys.executable, str(ROOT / "run.py"), "--only", "nonexistent.task.xyz", "--no-report"],
            capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(cp2.returncode, 2)


class TestScheduledTaskXML(unittest.TestCase):
    """Creates and immediately removes its own isolated scheduled task to verify XML import."""

    TASK_NAME = "CleanUpModern_UnitTest_SelfTestTask"

    def tearDown(self):
        import subprocess as sp
        sp.run(["schtasks.exe", "/Delete", "/TN", self.TASK_NAME, "/F"], capture_output=True, timeout=30)

    def test_create_query_delete_isolated_task(self):
        from cleanupmodern.maintenance import manage_scheduled_task

        ok, msg = manage_scheduled_task(True, self.TASK_NAME, "04:15", "daily")
        self.assertTrue(ok, msg)
        try:
            cp = subprocess.run(
                ["schtasks.exe", "/Query", "/TN", self.TASK_NAME, "/XML"],
                capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(cp.returncode, 0, cp.stderr)
            xml = cp.stdout
            self.assertIn("--auto", xml)
            self.assertIn("<Command>", xml)
            # Confirm battery settings are laptop-friendly
            self.assertIn("<DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>", xml)
        finally:
            ok_del, msg_del = manage_scheduled_task(False, self.TASK_NAME)
            self.assertTrue(ok_del, msg_del)


if __name__ == "__main__":
    unittest.main(verbosity=2)
