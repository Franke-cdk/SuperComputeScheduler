"""Install and switch temporary releases only. Never write to real launchers or the start menu."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from scs import __version__, distribution
from scs.common import Problem, ROOT, read_json
from scs.host import Host, prepare_server


class InstallTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="scs install tests ")
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.home = self.base / "program"

    def test_home_uses_separate_role_launchers_only_on_request(self):
        try:
            import tkinter as tk
        except ImportError:
            self.skipTest("Tk unavailable")
        try:
            root = tk.Tk()
        except tk.TclError:
            self.skipTest("Display unavailable")
        root.withdraw()
        self.addCleanup(root.destroy)
        from scs.hub import Home, launch
        with mock.patch("scs.hub.launch") as start:
            home = Home(root)
            start.assert_not_called()
            with mock.patch.dict(os.environ, SCS_PRIVATE_DIR=str(self.base/"private")):
                with mock.patch.object(root, "wait_window", side_effect=lambda dialog:dialog.destroy()):
                    home.checks()
            start.assert_not_called()
            self.assertFalse((self.base/"private").exists())
            for role in ("--client", "--server", "--lab"):
                home.buttons[role].invoke()
                start.assert_called_with(role)
        with self.assertRaisesRegex(ValueError, "invalid_role"):
            launch("--other")

    def test_install_twice_then_upgrade_rollback_and_verify_state(self):
        state = self.base / "outside"
        state.mkdir()
        sentinel = state / "example.txt"
        sentinel.write_text("keep")
        first = distribution.install(self.home)
        self.assertEqual(first, distribution.install(self.home))
        with self.assertRaisesRegex(Problem, "no_previous_release"):
            distribution.rollback(self.home)
        copy = self.base / "other-release"
        for name in distribution._files(ROOT):
            target = copy / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / name, target)
        (copy / "README.md").write_text("New release", encoding="utf-8")
        second = distribution.install(self.home, source=copy)
        self.assertNotEqual(first["current"], second["current"])
        self.assertEqual(second["previous"], first["current"])
        self.assertEqual(distribution.rollback(self.home)["current"], first["current"])
        self.assertEqual(sentinel.read_text(), "keep")
        self.assertEqual(set(p.name for p in self.home.glob("*.cmd")), set(distribution.ROLES))
        out = subprocess.check_output([sys.executable, "-B", str(self.home / "start.py"), "--info"], text=True)
        self.assertEqual(out.strip(), first["current"])

    def test_installed_app_has_complete_modules_and_runs_disposable_demo(self):
        state = distribution.install(self.home)
        folder = distribution.verify(self.home, state["current"])
        self.assertEqual(set(p.name for p in (folder / "scs").glob("*.py")),
                         set(p.name for p in (ROOT / "scs").glob("*.py")))
        self.assertTrue((folder / "docs/local-lab.html").is_file())
        self.assertTrue((folder / "examples/linked/main.py").is_file())
        self.assertTrue((folder / "examples/matlab/demo.m").is_file())
        self.assertTrue((folder / "docs/visual-assets/workflow.svg").is_file())
        self.assertFalse((folder / "server").exists())
        result = subprocess.run([sys.executable, "-B", "-m", "scs", "demo"], cwd=folder, check=True,
                                capture_output=True, text=True, timeout=30)
        self.assertIn('"sum": 10', result.stdout)
        self.assertTrue(state["current"].startswith(__version__ + "-"))

    @unittest.skipUnless(os.name == "nt" and Path(sys.executable).with_name("pythonw.exe").is_file(),
                         "Requires the Windows desktop Python interpreter")
    def test_installed_windowed_controller_delivers_stdout_and_traceback(self):
        state = distribution.install(self.home)
        installed = distribution.verify(self.home, state["current"])
        program = """
import shutil
import sys
from pathlib import Path
from scs.common import atomic_json, read_json
from scs.host import Host, prepare_server

base = Path(sys.argv[1])
project = base / "client project"
shutil.copytree(Path("examples/linked"), project)
host = Host(prepare_server(base / "station", trusted=True), 0)
try:
    link = host.client("client").link(project)
    link.initialize("main.py")
    first = link.run(timeout=15)
    atomic_json(link.config, dict(link.settings(), arguments=["--fail"]))
    second = link.run(timeout=15)
    atomic_json(base / "probe.json", {
        "normal": "Computed sum: 10" in (first / "stdout.log").read_text(),
        "traceback": "Intentional example error" in (second / "stderr.log").read_text(),
        "reason": read_json(second / "scs-error.json")["reason"],
    })
finally:
    host.close()
"""
        result = subprocess.run([str(Path(sys.executable).with_name("pythonw.exe")), "-B", "-c", program, str(self.base)],
                                cwd=installed, env=dict(os.environ, PYTHONPATH="", SCS_PRIVATE_DIR=str(self.base / "private")),
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                timeout=45, creationflags=subprocess.CREATE_NO_WINDOW)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(read_json(self.base / "probe.json"),
                         {"normal": True, "traceback": True, "reason": "solver_exit_nonzero"})

    def test_unrecognized_or_damaged_installation_is_not_replaced(self):
        self.home.mkdir()
        (self.home / "keep").write_text("keep")
        with self.assertRaisesRegex(Problem, "install_folder_busy"):
            distribution.install(self.home)
        self.assertEqual((self.home / "keep").read_text(), "keep")
        home = self.base / "new"
        state = distribution.install(home)
        folder = distribution.verify(home, state["current"])
        (folder / "scs/cli.py").write_text("unexpected")
        with self.assertRaisesRegex(Problem, "invalid_installation"):
            distribution.install(home)
        self.assertEqual(read_json(home / "active.json"), state)

    def test_host_does_not_replace_credentials_or_modify_while_running(self):
        root = self.base / "station"
        prepare_server(root)
        creds = (root / "client.json").read_bytes()
        self.assertFalse(read_json(root / "config.json")["adapters"]["python-trusted"]["enabled"])
        prepare_server(root, trusted=True)
        with mock.patch.dict(os.environ):
            host = Host(root, 0)
            try:
                admin = host.client("admin")
                self.assertTrue(next(a for a in admin.catalog() if a["id"] == "python-trusted")["enabled"])
                with self.assertRaisesRegex(Problem, "controller_already_running"):
                    prepare_server(root, trusted=False)
                self.assertTrue(admin.admin_policy()["users"])
            finally:
                host.close()
        prepare_server(root, trusted=False)
        self.assertFalse(read_json(root / "config.json")["adapters"]["python-trusted"]["enabled"])
        self.assertEqual(creds, (root / "client.json").read_bytes())
