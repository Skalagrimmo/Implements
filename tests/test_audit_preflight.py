"""Regression tests for Termux interpreter names and partial audit execution."""
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]

def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

roundtrip = load("roundtrip", ROOT / "ebe/ebe-v1.0.0-stable/tools/pixelgen_action_roundtrip.py")
audit = load("audit", ROOT / "tools/audit.py")

class PreflightTests(unittest.TestCase):
    def test_lua55_versioned_binary(self):
        with patch.object(roundtrip.shutil, "which", side_effect=lambda name: "/usr/bin/lua55" if name == "lua55" else None), patch.object(roundtrip.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "Lua 5.5\n", "")):
            self.assertEqual(roundtrip.resolve_lua(), "/usr/bin/lua55")

    def test_old_lua_and_missing_diagnostic(self):
        with patch.object(roundtrip.shutil, "which", return_value="/usr/bin/lua"), patch.object(roundtrip.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "Lua 5.1\n", "")):
            with self.assertRaisesRegex(SystemExit, "Lua 5.1"):
                roundtrip.resolve_lua("lua")

    def test_explicit_path(self):
        with patch.object(roundtrip.shutil, "which", return_value="/custom/lua"), patch.object(roundtrip.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "Lua 5.4\n", "")):
            self.assertEqual(roundtrip.resolve_lua("/custom/lua"), "/custom/lua")

    def test_missing_lua_and_node_still_runs_pixelgen(self):
        with tempfile.TemporaryDirectory() as tmp:
            report = Path(tmp) / "report.json"
            with patch.object(audit, "lua_executable", side_effect=SystemExit("Lua missing")), patch.object(audit.shutil, "which", return_value=None), patch.object(audit.subprocess, "run", return_value=subprocess.CompletedProcess([], 0)) as run, patch.object(sys, "argv", ["audit.py", "--report", str(report)]), redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                self.assertEqual(audit.main(), 1)
            result = json.loads(report.read_text())
            self.assertEqual(result["blocked_suites"], {"ebe": ["lua"], "fpe": ["node"], "interop": ["lua", "node"]})
            self.assertEqual(len(result["tests"]), 3)
            self.assertTrue(all(test["test"].startswith("PixelGen/") for test in result["tests"]))
            self.assertEqual(run.call_count, 3)
            self.assertEqual(result["result"], "fail")

if __name__ == "__main__":
    unittest.main()
