"""Startup diagnostics use only disposable paths. No visible windows or live services."""
import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from scs import doctor
from scs.common import ROOT, atomic_json


class DoctorTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="scs-startup-")
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.location = self.base / "example" / "local-lab"
        env = mock.patch.dict(os.environ, {"SCS_PRIVATE_DIR": str(self.location.parent)})
        env.start()
        self.addCleanup(env.stop)

    def probe(self, state=None):
        with mock.patch.object(doctor, "tk_check", return_value="tk_ok"):
            return doctor.diagnose(state)

    def codes(self, report):
        return {row["check"]: row["code"] for row in report["checks"]}

    def test_first_run_does_not_create_a_lab_or_contact_any_service(self):
        with mock.patch("socket.socket", side_effect=AssertionError("No network in startup checks")), \
                mock.patch("scs.local_lab.LocalLab", side_effect=AssertionError("No lab startup")):
            report = self.probe()
        self.assertTrue(report["ready"])
        self.assertEqual(set(self.codes(report)), set(doctor.TITLES))
        self.assertEqual(self.codes(report)["write"], "write_ok")
        self.assertEqual(list(self.base.iterdir()), [])
        self.assertNotIn(str(self.base), doctor.text_report(report))
        self.assertNotIn(self.base.name, json.dumps(report))

    def test_existing_lab_reads_only_marker_and_preserves_every_private_file(self):
        from scs.local_lab import LocalLab
        lab = LocalLab(self.location)
        lab.close()
        def contents():
            return {f.relative_to(self.base): f.read_bytes() for f in self.base.rglob("*") if f.is_file()}
        before = contents()
        opened = []
        original = Path.open
        def record(path, *args, **kwargs):
            if path.is_relative_to(self.location):
                opened.append(path)
            return original(path, *args, **kwargs)
        with mock.patch.object(Path, "open", record):
            report = self.probe(self.location)
        self.assertEqual(opened, [self.location / "lab.json"])
        self.assertTrue(report["ready"])
        self.assertEqual(before, contents())
        self.assertFalse(any("port" in row or "path" in row for row in report["checks"]))

    def test_foreign_nonempty_corrupt_and_source_targets_never_get_a_probe(self):
        foreign = self.base / "foreign"
        foreign.mkdir()
        keep = foreign / "user-content"
        keep.write_bytes(b"retain")
        damaged = self.base / "damaged"
        damaged.mkdir()
        (damaged / "lab.json").write_bytes(b"{")
        with mock.patch.object(doctor, "write_check") as writing:
            for path, expected in ((foreign, "state_foreign"), (damaged, "state_invalid"),
                                   (ROOT, "state_source"), (ROOT / "private-data", "state_source"),
                                   (keep, "state_unavailable")):
                report = self.probe(path)
                self.assertFalse(report["ready"])
                self.assertEqual(self.codes(report)["state"], expected)
                self.assertEqual(self.codes(report)["write"], "not_checked")
            atomic_json(damaged / "lab.json", {"kind": "scs-isolated-local-lab", "schema": 1, "port": 1})
            self.assertEqual(self.codes(self.probe(damaged))["state"], "state_invalid")
            writing.assert_not_called()
        self.assertEqual(keep.read_bytes(), b"retain")

    def test_incomplete_archive_and_unparseable_module_are_distinguished(self):
        source = self.base / "release"
        (source / "scs").mkdir(parents=True)
        with mock.patch.object(doctor, "ROOT", source):
            codes = self.codes(self.probe())
            self.assertEqual(codes["files"], "files_missing")
            self.assertEqual(codes["guide"], "guide_missing")
            (source / "scs" / "__init__.py").write_text("def broken:", encoding="utf-8")
            self.assertEqual(self.codes(self.probe())["files"], "files_invalid")
            self.assertFalse(self.location.exists())

    def test_diagnostics_never_echo_exception_details_or_machine_identifiers(self):
        sentinel = "synthetic-private-label"
        with mock.patch.object(doctor, "tk_check", side_effect=RuntimeError(sentinel)), \
                mock.patch.object(doctor, "sqlite_check", side_effect=RuntimeError(sentinel)), \
                mock.patch.object(doctor, "write_check", side_effect=PermissionError(sentinel)):
            report = doctor.diagnose()
            codes = self.codes(report)
            self.assertEqual((codes["tk"], codes["sqlite"], codes["write"]),
                             ("tk_failed", "sqlite_failed", "write_failed"))
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                self.assertEqual(doctor.run(as_json=True), 1)
            self.assertEqual(json.loads(output.getvalue()), report)
            self.assertEqual(set(report), {"checks", "schema", "ready"})
            self.assertNotIn(sentinel, output.getvalue() + doctor.text_report(report))
            for item in report["checks"]:
                self.assertEqual(set(item), {"check", "status", "code"})
                self.assertIn(item["code"], doctor.MESSAGES)

    def test_no_tk_falls_back_to_text_and_version_guidance(self):
        with mock.patch.dict(sys.modules, {"tkinter": None}):
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                self.assertEqual(doctor.run(window=True), 1)
            self.assertIn("缺少 Tcl/Tk", output.getvalue())
        with mock.patch.object(sys, "version_info", (3, 10, 0)):
            self.assertEqual(doctor.python_check(), "python_old")

    def test_cli_explicit_state_uses_only_the_chosen_path_and_returns_nonzero_on_failure(self):
        from scs.cli import main
        target = self.base / "foreign-fixture"
        target.mkdir()
        (target / "preserve").write_text("example", encoding="utf-8")
        output = io.StringIO()
        with mock.patch.object(doctor, "tk_check", return_value="tk_ok"), \
                mock.patch.object(sys, "argv", ["scs", "doctor", "--state", str(target), "--json"]), \
                contextlib.redirect_stdout(output), self.assertRaises(SystemExit) as result:
            main()
        self.assertEqual(result.exception.code, 1)
        self.assertEqual(self.codes(json.loads(output.getvalue()))["state"], "state_foreign")
        self.assertFalse(self.location.parent.exists())
        self.assertNotIn(target.name, output.getvalue())

    def test_custom_success_message_never_directs_to_default_lab(self):
        output = io.StringIO()
        with mock.patch.object(doctor, "tk_check", return_value="tk_ok"), contextlib.redirect_stdout(output):
            self.assertEqual(doctor.run(self.location), 0)
        self.assertIn("local-lab --state", output.getvalue())
        self.assertNotIn("Start-Local-Lab.cmd", output.getvalue())
        self.assertNotIn(self.base.name, output.getvalue())

    @unittest.skipUnless(os.name == "nt", "Windows launcher")
    def test_broken_tk_stops_before_windowless_launch(self):
        from scs import launcher
        output = io.StringIO()
        with mock.patch.object(doctor, "tk_check", side_effect=RuntimeError("private-fixture")), \
                mock.patch("scs.launcher.subprocess.Popen") as spawn, mock.patch("scs.local_lab.main") as lab, \
                mock.patch.object(sys, "argv", ["scs.launcher"]), contextlib.redirect_stdout(output):
            self.assertEqual(launcher.start(), 1)
            spawn.assert_not_called()
            lab.assert_not_called()
        self.assertNotIn("private-fixture", output.getvalue())

    def test_hidden_checklist_copy_recheck_and_launch_gate(self):
        try:
            import tkinter as tk
            root = tk.Tk()
        except ImportError:
            self.skipTest("Tk unavailable")
        except tk.TclError:
            self.skipTest("Display unavailable")
        root.withdraw()
        from scs.setup_ui import SetupWindow
        blocked = self.probe(ROOT)
        ready = self.probe()
        ui = SetupWindow(root, blocked)
        root.update_idletasks()
        self.assertEqual(str(ui.start["state"]), "disabled")
        ui.start.invoke()
        self.assertFalse(ui.requested)
        with mock.patch.object(root, "clipboard_clear"), mock.patch.object(root, "clipboard_append") as write:
            ui.copy.invoke()
            self.assertEqual(json.loads(write.call_args.args[0]), blocked)
        with mock.patch("scs.setup_ui.diagnose", return_value=ready):
            ui.recheck.invoke()
        self.assertEqual(str(ui.start["state"]), "normal")
        self.assertIn("启动检查通过", ui.headline["text"])
        self.assertEqual(root.state(), "withdrawn")
        ui.start.invoke()
        self.assertTrue(ui.requested)
        self.assertFalse(self.location.exists())

    def test_window_close_never_launches_and_start_requires_explicit_selection(self):
        try:
            from scs import setup_ui
        except ImportError:
            self.skipTest("Tk unavailable")
        with mock.patch.object(doctor, "tk_check", return_value="tk_ok"), \
                mock.patch.object(setup_ui, "show", side_effect=[False, True]), \
                mock.patch("scs.launcher.start", return_value=0) as launch:
            self.assertEqual(doctor.run(window=True), 0)
            launch.assert_not_called()
            self.assertEqual(doctor.run(window=True), 0)
            launch.assert_called_once_with()

    @unittest.skipUnless(os.name == "nt", "Windows batch entry point")
    def test_windows_wrapper_in_path_with_spaces_and_missing_bundle(self):
        release = self.base / "unpacked example"
        release.mkdir()
        shutil.copyfile(ROOT / "Check-Setup.cmd", release / "Check-Setup.cmd")
        def run():
            result = subprocess.run(["cmd.exe", "/d", "/c", "Check-Setup.cmd", "--json"], cwd=release,
                                    capture_output=True, timeout=15, creationflags=subprocess.CREATE_NO_WINDOW)
            self.assertFalse(result.stderr)
            report = json.loads(result.stdout)
            self.assertEqual(result.returncode, 0 if report["ready"] else 1)
            return self.codes(report)
        self.assertEqual(run(), {"files": "files_missing"})
        shutil.copytree(ROOT / "scs", release / "scs", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        codes = run()
        self.assertEqual(codes["files"], "files_ok")
        self.assertEqual(codes["guide"], "guide_missing")
        self.assertEqual(codes["state"], "state_ok")
        self.assertEqual(codes["write"], "write_ok")
        self.assertFalse(self.location.exists())
