"""Regression tests for PyInstaller onefile environment leakage (procenv).

Background bug reproduced on a real machine:
  CleanUp! Modern's "Restart Explorer" spawned explorer.exe inheriting _PYI_PARENT_PROCESS_LEVEL=1,
  _PYI_APPLICATION_HOME_DIR=<its own %TEMP%\\_MEI...>, _PYI_ARCHIVE_FILE, TCL_LIBRARY, TK_LIBRARY
  and _MEI paths on PATH. Once CleanUp exited and Windows deleted _MEI..., every PyInstaller onefile
  EXE launched from the Desktop (including CleanUpModern.exe itself) failed with:
    "Failed to load Python DLL '...\\_MEIxxxxxx\\python313.dll'. LoadLibrary: The specified module could not be found."
"""

from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from cleanupmodern.procenv import (
    clean_child_env,
    clean_env_for_shell,
    sanitize_own_environment,
)
from cleanupmodern import maintenance, run_entry, safety


POISON = {
    "_PYI_APPLICATION_HOME_DIR": r"C:\Users\Admin\AppData\Local\Temp\_MEI00002f2c2",
    "_PYI_ARCHIVE_FILE": r"C:\Users\Admin\Desktop\CleanUpModern.exe",
    "_PYI_PARENT_PROCESS_LEVEL": "1",
    "TCL_LIBRARY": r"C:\Users\Admin\AppData\Local\Temp\_MEI00002f2c2\_tcl_data",
    "TK_LIBRARY": r"C:\Users\Admin\AppData\Local\Temp\_MEI00002f2c2\_tk_data",
    "Path": r"C:\Users\Admin\AppData\Local\Temp\_MEI00002f2c2\pywin32_system32;C:\Windows\System32;C:\Windows",
    "SystemRoot": r"C:\Windows",
}


def assert_clean_env(test: unittest.TestCase, env: dict[str, str]) -> None:
    for k in env:
        test.assertFalse(k.upper().startswith("_PYI_"), f"_PYI_ key leaked: {k}")
    test.assertNotIn("TCL_LIBRARY", env)
    test.assertNotIn("TK_LIBRARY", env)
    path_val = next((v for k, v in env.items() if k.upper() == "PATH"), "")
    test.assertNotIn("_MEI", path_val, f"_MEI folder leaked in PATH: {path_val}")
    test.assertEqual(env.get("PYINSTALLER_RESET_ENVIRONMENT"), "1")
    # PATH must appear only once (case-insensitive)
    path_keys = [k for k in env if k.upper() == "PATH"]
    test.assertEqual(len(path_keys), 1, f"Duplicate PATH keys: {path_keys}")


class ProcEnvTests(unittest.TestCase):
    def test_clean_child_env_strips_onefile_vars(self):
        base = dict(POISON)
        base["CUSTOM_KEEP"] = "hello"
        env = clean_child_env(base)
        assert_clean_env(self, env)
        self.assertEqual(env.get("CUSTOM_KEEP"), "hello")
        self.assertIn(r"C:\Windows\System32", env["Path"])
        self.assertIn("SystemRoot", env)

    def test_clean_child_env_dedupes_path_case(self):
        # Lowercase "path" gets normalized to a single "Path" key with _MEI stripped
        env = clean_child_env({"path": r"C:\Temp\_MEIabc123;C:\A"})
        assert_clean_env(self, env)
        self.assertEqual(env["Path"], r"C:\A")

        # Conflicting case-variant keys collapse to exactly one clean PATH entry
        env2 = clean_child_env({"PATH": r"C:\Temp\_MEIdef456;C:\B", "Path": r"C:\C"})
        assert_clean_env(self, env2)
        self.assertTrue(env2["Path"].startswith("C:\\"))

    def test_sanitize_own_environment_removes_pyi_keeps_own_meipass(self):
        poisoned = dict(POISON)
        poisoned["Path"] = (
            r"C:\Users\Admin\AppData\Local\Temp\_MEI00002f2c2\pywin32_system32;"
            r"C:\Users\Admin\AppData\Local\Temp\_MEI000099999\pywin32_system32;"
            r"C:\Windows\System32"
        )
        with mock.patch.dict(os.environ, poisoned, clear=True):
            fake_meipass = r"C:\Users\Admin\AppData\Local\Temp\_MEI000099999"
            with mock.patch.object(sys, "_MEIPASS", fake_meipass, create=True), \
                 mock.patch.object(sys, "frozen", True, create=True):
                sanitize_own_environment()
            self.assertFalse(any(k.startswith("_PYI_") for k in os.environ))
            self.assertEqual(os.environ.get("PYINSTALLER_RESET_ENVIRONMENT"), "1")
            # Foreign/dead _MEI removed; our live _MEIPASS kept for DLL loading
            self.assertNotIn("_MEI00002f2c2", os.environ["Path"])
            self.assertIn("_MEI000099999", os.environ["Path"])
            self.assertIn(r"C:\Windows\System32", os.environ["Path"])
            # TCL_LIBRARY kept in-process for tkinter until child env is built
            self.assertIn("TCL_LIBRARY", os.environ)

    def test_clean_env_for_shell_restores_on_exception(self):
        with mock.patch.dict(os.environ, dict(POISON), clear=True):
            before = dict(os.environ)
            with self.assertRaises(RuntimeError):
                with clean_env_for_shell():
                    assert_clean_env(self, dict(os.environ))
                    self.assertIn("CUSTOM", os.environ.get("SystemRoot", "") + "CUSTOM")
                    os.environ["EXTRA_INSIDE"] = "1"
                    raise RuntimeError("boom")
            self.assertEqual(dict(os.environ), before)

    def test_restart_explorer_passes_clean_env_to_shell_and_helpers(self):
        with mock.patch.dict(os.environ, dict(POISON), clear=True):
            calls: list[tuple[str, list, dict]] = []

            def fake_run(argv, **kwargs):
                calls.append(("run", argv, kwargs))
                # Simulate explorer exited cleanly after taskkill
                cp = mock.Mock()
                cp.stdout = "INFO: No tasks are running which match the specified criteria."
                cp.returncode = 0
                return cp

            def fake_popen(argv, **kwargs):
                calls.append(("popen", argv, kwargs))
                return mock.Mock()

            with mock.patch.object(maintenance.subprocess, "run", side_effect=fake_run), \
                 mock.patch.object(maintenance.subprocess, "Popen", side_effect=fake_popen), \
                 mock.patch.object(maintenance.time, "sleep", return_value=None):
                ok, msg = maintenance.restart_explorer()

            self.assertTrue(ok, msg)
            popen_calls = [c for c in calls if c[0] == "popen"]
            self.assertTrue(popen_calls, "explorer.exe was not relaunched")
            for kind, argv, kw in calls:
                self.assertIn("env", kw, f"{argv} missing env=")
                assert_clean_env(self, kw["env"])
            self.assertEqual(popen_calls[0][1], ["explorer.exe"])

    def test_run_command_streaming_child_process_sees_clean_env(self):
        code = (
            "import os, json; "
            "print(json.dumps({k: v for k, v in os.environ.items() if k.startswith('_PYI_') "
            "or k in ('TCL_LIBRARY','TK_LIBRARY','PYINSTALLER_RESET_ENVIRONMENT')}))"
        )
        with mock.patch.dict(os.environ, dict(POISON), clear=False):
            rc, out = maintenance.run_command_streaming(
                [sys.executable, "-c", code], timeout_sec=30
            )
        self.assertEqual(rc, 0, f"child failed: {out}")
        lines = [ln for ln in out.splitlines() if ln.strip().startswith("{")]
        self.assertTrue(lines, f"no JSON from child: {out!r}")
        child_env = json.loads(lines[-1])
        self.assertEqual(child_env, {"PYINSTALLER_RESET_ENVIRONMENT": "1"})

    def test_forward_to_sibling_cli_passes_clean_env(self):
        with mock.patch.dict(os.environ, dict(POISON), clear=False):
            captured = {}

            class FakeProc:
                returncode = 0

                def communicate(self):
                    return b"OK", b""

            def fake_popen(argv, **kwargs):
                captured.update(kwargs)
                return FakeProc()

            with mock.patch.object(run_entry.subprocess, "Popen", side_effect=fake_popen), \
                 mock.patch.object(run_entry, "_emit_captured_output"):
                rc = run_entry._forward_to_sibling_cli(Path("CleanUpModernCLI.exe"), ["--list"])

        self.assertEqual(rc, 0)
        assert_clean_env(self, captured["env"])

    def test_elevate_current_process_scrubs_shellexecute_env(self):
        seen_env = {}

        def fake_shell_execute(*args):
            seen_env.update(dict(os.environ))
            return 42  # >32 means success

        with mock.patch.dict(os.environ, dict(POISON), clear=False), \
             mock.patch.object(sys, "frozen", True, create=True), \
             mock.patch.object(safety._shell32, "ShellExecuteW", side_effect=fake_shell_execute):
            ok = safety.elevate_current_process(["--gui"])
            # And our own process env was restored afterwards
            self.assertEqual(os.environ.get("_PYI_PARENT_PROCESS_LEVEL"), "1")

        self.assertTrue(ok)
        assert_clean_env(self, seen_env)


if __name__ == "__main__":
    unittest.main(verbosity=2)
