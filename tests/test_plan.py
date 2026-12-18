"""Exercise the CLI in a disposable copy of the template."""
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml


class PlanTest(unittest.TestCase):
    nodes = "10.0.0.11,10.0.0.12,10.0.0.13"

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        repo = Path(__file__).resolve().parents[1]
        for name in ("plan.py", "group_vars/all/vars.yml", "inventory/hosts.yml"):
            target = self.root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(repo / name, target)
        self.settings = self.root / "group_vars/all/vars.yml"
        self.inventory = self.root / "inventory/hosts.yml"

    def plan(self, *args, status=0):
        result = subprocess.run(
            [sys.executable, "plan.py", *args], cwd=self.root, text=True,
            input="n\n", capture_output=True,
        )
        self.assertEqual(result.returncode, status, result.stderr)

    def test_modes(self):
        for connection in ("pgcat", "haproxy"):
            self.plan("--mode", "cluster", "--connection", connection,
                      "--nodes", self.nodes, "--vip", "10.0.0.10", "--force")
            settings = yaml.safe_load(self.settings.read_text())
            self.assertTrue(settings["keepalived_enabled"])
            self.assertEqual(settings["keepalived_vip"], "10.0.0.10")
            self.assertEqual(settings["connection_mode"], connection)
            self.assertEqual(len(yaml.safe_load(self.inventory.read_text())["all"]["hosts"]), 3)
        self.plan("--mode", "cluster", "--nodes", self.nodes, "--force")
        settings = yaml.safe_load(self.settings.read_text())
        self.assertFalse(settings["keepalived_enabled"])
        self.assertEqual(settings["keepalived_vip"], "")
        self.plan("--mode", "single_node", "--nodes", "10.0.0.11", "--force")
        self.assertEqual(yaml.safe_load(self.settings.read_text())["deployment_mode"], "single_node")
        self.assertEqual(len(yaml.safe_load(self.inventory.read_text())["all"]["hosts"]), 1)

    def test_rejected_plan_keeps_both_files(self):
        before = self.settings.read_bytes(), self.inventory.read_bytes()
        for nodes, vip in [(self.nodes, "10.0.0.11"), (self.nodes, "invalid"),
                           ("10.0.0.11,10.0.0.11,10.0.0.13", ""), ("10.0.0.11", "")]:
            self.plan("--mode", "cluster", "--nodes", nodes, "--vip", vip, "--force", status=2)
            self.assertEqual(before, (self.settings.read_bytes(), self.inventory.read_bytes()))
        self.plan("--mode", "single_node", "--nodes", "10.0.0.11")
        self.assertEqual(before, (self.settings.read_bytes(), self.inventory.read_bytes()))


if __name__ == "__main__":
    unittest.main()
