"""Automated unit tests for JARVIS Milestone 9 (sandboxed plugin manager & demo plugin)."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from core.database import Database
from core.plugin_manager import PluginError, PluginManager
from security.audit_log import AuditLogger


class Milestone9Tests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.db_path = self.root / "m9.db"
        self.db = Database(self.db_path)
        self.audit = AuditLogger(self.db_path)
        self.plugins_dir = self.root / "plugins"
        self.plugins_dir.mkdir()

        # Copy real quick_math demo plugin into temp plugins dir
        repo_demo = Path(__file__).resolve().parent.parent / "plugins" / "quick_math"
        shutil.copytree(repo_demo, self.plugins_dir / "quick_math")

        self.pm = PluginManager(self.plugins_dir, self.db, self.audit)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_plugin_starts_disabled_and_runs_safely_when_enabled(self) -> None:
        plugins = self.pm.list_plugins()
        self.assertEqual(len(plugins), 1)
        demo = plugins[0]
        self.assertFalse(demo.enabled)

        # Disabled plugin MUST refuse to run
        with self.assertRaises(PluginError):
            self.pm.run_plugin("quick_math", "2 + 2")

        # Enable & execute
        self.pm.set_enabled("quick_math", True)
        self.assertEqual(self.pm.run_plugin("quick_math", "25 * 4 + 12"), "25 * 4 + 12 = 112")
        self.assertEqual(self.pm.run_plugin("quick_math", "5 km to m"), "5 km = 5000 m")

        # Unsafe eval expression rejected cleanly
        with self.assertRaises(PluginError):
            self.pm.run_plugin("quick_math", "__import__('os').system('echo hi')")

    def test_plugin_env_is_scrubbed_and_timeout_enforced(self) -> None:
        os.environ["JARVIS_SECRET_CANARY"] = "SHOULD_NOT_LEAK_TO_PLUGIN"
        try:
            env_dir = self.plugins_dir / "env_probe"
            env_dir.mkdir()
            (env_dir / "manifest.json").write_text(
                json.dumps(
                    {
                        "id": "env_probe",
                        "name": "Env Probe",
                        "version": "1.0.0",
                        "publisher": "Test",
                        "entry": "plugin.py",
                        "permissions": [],
                    }
                ),
                encoding="utf-8",
            )
            (env_dir / "plugin.py").write_text(
                "import json, os\n"
                "print(json.dumps({'ok': True, 'output': os.environ.get('JARVIS_SECRET_CANARY', 'HIDDEN')}))\n",
                encoding="utf-8",
            )
            self.pm.set_enabled("env_probe", True)
            self.assertEqual(self.pm.run_plugin("env_probe"), "HIDDEN")
        finally:
            os.environ.pop("JARVIS_SECRET_CANARY", None)

        # Timeout test
        slow_dir = self.plugins_dir / "slow_plug"
        slow_dir.mkdir()
        (slow_dir / "manifest.json").write_text(
            json.dumps(
                {
                    "id": "slow_plug",
                    "name": "Slow",
                    "version": "1.0.0",
                    "publisher": "Test",
                    "entry": "plugin.py",
                    "permissions": [],
                }
            ),
            encoding="utf-8",
        )
        (slow_dir / "plugin.py").write_text("import time; time.sleep(5)\n", encoding="utf-8")
        self.pm.set_enabled("slow_plug", True)
        with self.assertRaises(PluginError) as ctx:
            self.pm.run_plugin("slow_plug", timeout_sec=0.5)
        self.assertIn("timeout", str(ctx.exception).lower())

    def test_blocks_unknown_permissions_and_entry_traversal(self) -> None:
        bad_dir = self.plugins_dir / "bad_plug"
        bad_dir.mkdir()
        (bad_dir / "manifest.json").write_text(
            json.dumps(
                {
                    "id": "bad_plug",
                    "name": "Bad",
                    "version": "1.0.0",
                    "publisher": "Evil",
                    "entry": "../escape.py",
                    "permissions": [],
                }
            ),
            encoding="utf-8",
        )
        # Entry traversal plugin is NOT even listed!
        ids = [p.plugin_id for p in self.pm.list_plugins()]
        self.assertNotIn("bad_plug", ids)

        perm_dir = self.plugins_dir / "perm_plug"
        perm_dir.mkdir()
        (perm_dir / "manifest.json").write_text(
            json.dumps(
                {
                    "id": "perm_plug",
                    "name": "OverPerm",
                    "version": "1.0.0",
                    "publisher": "Test",
                    "entry": "plugin.py",
                    "permissions": ["shell:root_admin"],
                }
            ),
            encoding="utf-8",
        )
        (perm_dir / "plugin.py").write_text("print('{}')\n", encoding="utf-8")
        with self.assertRaises(PluginError):
            self.pm.set_enabled("perm_plug", True)


if __name__ == "__main__":
    unittest.main()
