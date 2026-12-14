"""Exercise offline browsing with disposable client state and real CPU outputs."""
import json
import os
import shutil
import tempfile
import time
import unittest
import uuid
from pathlib import Path
from unittest import mock

from scs.common import Problem, atomic_json, manifest, read_json
from scs.desktop import summary
from scs.local_lab import LocalLab
from scs.privacy import scan
from scs.receipts import checksum
from scs.sdk import ApiError, Client


class LocalResultsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="scs-results-")
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name) / "lab"
        self.lab = LocalLab(self.base)
        self.addCleanup(self.stop)
        self.client = self.lab.client
        self.root = self.lab.project / "result"

    def stop(self):
        if self.lab:
            self.lab.close()
            self.lab = None

    def run_job(self, neural=False):
        job = self.client.submit(self.lab.project / "input" / ("neural" if neural else "python"),
                                 name="XOR tutorial" if neural else "Sum tutorial", project="Synthetic training" if neural else "Toy",
                                 software="neural-demo" if neural else "python-demo", client="Practice",
                                 params={"epochs": 500} if neural else {"sleep_seconds": 0.01})
        self.assertEqual(job.wait(10)["state"], "returning")
        return job

    def test_stopped_controller_and_two_profiles_need_no_http(self):
        from scs.library_ui import offline_client
        python = self.run_job()
        first = python.results(self.root)
        neural = self.run_job(True)
        neural.results(self.root)
        last = python.results(self.root.parent / "second")
        self.stop()
        with mock.patch.object(Client, "request", side_effect=AssertionError("unexpected network")):
            for client in (offline_client(self.base), offline_client(credentials=self.base / "controller" / "client.json",
                                                                     state=self.client.state)):
                rows = client.local_results()
                self.assertEqual(len(rows), 2)
                self.assertEqual(client.local_results("xOr")[0]["id"], neural.id)
                self.assertEqual(client.local_results("toy")[0]["id"], python.id)
                self.assertEqual(client.local_results(neural.id[:14])[0]["software"], "neural-demo")
                self.assertEqual(len(client.local_results("Practice")), 2)
                self.assertNotIn("root", rows[0])
                self.assertNotIn("outputs", rows[0])
                self.assertEqual(client.job(python.id).local_result_dir(), last)
                self.assertTrue((first / "result.json").is_file())
                self.assertTrue(client.job(neural.id).verify_results()["ok"])
                self.assertTrue(client.job(python.id).verify_results()["ok"])

    def test_changed_missing_and_extra_files_and_repair(self):
        from scs.preview import prepare
        job = self.run_job()
        folder = job.results(self.root)
        row = self.client._results_index.read(job.id)
        self.assertIn("平方和 30", prepare(folder, row)[0])
        atomic_json(folder / "unrelated.json", {"notes": "ignored"})
        self.assertTrue(job.verify_results()["ok"])
        output = folder / "result.json"
        raw = output.read_bytes()
        output.write_bytes(raw.replace(b"30", b"99"))
        missing = next(f["path"] for f in row["outputs"] if f["path"] != "result.json")
        (folder / missing).unlink()
        report = job.verify_results()
        self.assertFalse(report["ok"])
        self.assertEqual(report["changed"], ["result.json"])
        self.assertEqual(report["missing"], [missing])
        with self.assertRaisesRegex(Problem, "whole_sha256"):
            prepare(folder, row)
        self.assertEqual(summary(folder, "python-demo", []), "")
        job.results(self.root)
        self.assertTrue(job.verify_results()["ok"])
        self.assertEqual(output.read_bytes(), raw)
        self.assertTrue((folder / "unrelated.json").exists())

    def test_isolation_and_damaged_receipts_are_ignored(self):
        job = self.run_job()
        job.results(self.root)
        index = self.client._results_index
        receipt = index.path(job.id)
        original = read_json(receipt)
        for key in ("token", "params", "inputs", "device", "endpoint"):
            self.assertNotIn(key, original["record"])
        self.assertNotIn(self.client.token, json.dumps(original))
        other = Client(self.client.url, self.lab.admin.token, self.client.state)
        self.assertFalse(other.local_results())
        with self.assertRaisesRegex(Problem, "local_result_not_indexed"):
            other.job(job.id).local_result_dir()
        atomic_json(self.client.state / "device.json", {"id": str(uuid.uuid4())})
        second_device = Client(self.client.url, self.client.token, self.client.state)
        self.assertFalse(second_device.local_results())
        path = second_device._results_index.path(job.id)
        path.parent.mkdir(parents=True)
        shutil.copyfile(receipt, path)
        self.assertEqual(second_device._results_index.list(), ([], 1))
        original["record"]["name"] = "edited"
        atomic_json(receipt, original)
        with self.assertRaisesRegex(Problem, "local_result_index_damaged"):
            job.verify_results()
        original["record"]["outputs"][0]["path"] = "../unrelated.json"
        original["checksum"] = checksum(original["record"])
        atomic_json(receipt, original)
        self.assertEqual(index.list(), ([], 1))
        self.assertIn("private_artifact", {f["rule"] for f in scan(self.client.state)})

    def test_oversized_summary_ignored_and_invalid_curve_reported(self):
        from scs.preview import prepare
        folder = self.root / "preview"
        folder.mkdir(parents=True)
        (folder / "result.json").write_bytes(b"x" * 65537)
        self.assertEqual(summary(folder, "python-demo", manifest(folder)), "")
        (folder / "metrics.csv").write_bytes(b"epoch,accuracy\n1,0\n")
        with self.assertRaisesRegex(Problem, "invalid_result_preview"):
            prepare(folder, {"software": "neural-demo", "outputs": manifest(folder)})

    def test_interrupted_ack_keeps_verified_copy_and_failed_download_does_not_index(self):
        job = self.run_job()
        send = self.client.request

        def cut(method, path, *args, **kwargs):
            if path.endswith("/ack"):
                raise ApiError("connection_unavailable", 503)
            return send(method, path, *args, **kwargs)

        with self.assertRaisesRegex(ApiError, "local_result_quota"):
            job.results(self.root, local_quota_mb=0)
        self.assertFalse(self.client.local_results())
        with mock.patch.object(self.client, "request", side_effect=cut):
            with self.assertRaisesRegex(ApiError, "connection_unavailable"):
                job.results(self.root)
        self.assertEqual(job.status()["state"], "returning")
        self.assertTrue(job.verify_results()["ok"])
        self.assertEqual(self.client.local_results()[0]["id"], job.id)
        self.assertEqual(self.client.recover("download", job.id), job.local_result_dir())
        self.assertEqual(len(self.client.local_results()), 1)
        self.assertEqual(job.status()["state"], "completed")

    def test_legacy_preview_import_and_locate_task_in_hidden_client(self):
        from scs.gui import Window
        job = self.run_job()
        folder = job.results(self.root)
        files = job.status()["outputs"]
        # Simulate a pre-library delivery while retaining the old desktop manifest.
        self.client._results_index.path(job.id).unlink()
        root, until = self.hidden()
        ui = Window(root, client=self.client, settings=self.base / "prefs.json")
        self.addCleanup(ui.close)
        until(lambda: ui.selected() and ui.selected()["id"] == job.id)
        ui.destinations.set(job.id, delivered=True, files=files, result=str(folder.parent),
                            quota=12, summary="old unverified text")
        ui.selected_detail()
        self.assertNotIn("old unverified", ui.details.get())
        with mock.patch("scs.preview.preview") as opened:
            ui.primary.invoke()
            opened.assert_called_once()
        self.assertTrue(job.verify_results()["ok"])
        ui.search.set("no matching job")
        ui.tabs.select(ui.library)
        until(lambda: ui.library.selected() and not ui.library.busy)
        ui.library.locate_job()
        until(lambda: ui.selected())
        self.assertEqual(ui.selected()["id"], job.id)
        self.assertEqual(ui.tabs.select(), str(ui.home))
        ui.connect(Client(self.client.url, self.lab.admin.token, self.client.state))
        self.assertEqual(ui.library.rows, {})
        self.assertFalse(ui.library.table.get_children())

    def hidden(self):
        try:
            import tkinter as tk
            root = tk.Tk()
        except ImportError:
            self.skipTest("Tcl/Tk not installed")
        except tk.TclError:
            self.skipTest("No display")
        root.withdraw()
        errors = []
        root.report_callback_exception = lambda _, error, tb: errors.append(error)
        def until(condition):
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                root.update()
                if errors:
                    raise errors[0]
                if condition():
                    return
                time.sleep(0.02)
            self.fail("hidden result panel did not update")
        return root, until

    def test_offline_hidden_search_preview_and_recheck_after_cleanup(self):
        from scs.gui import theme
        from scs.library_ui import LibraryPanel, offline_client
        job = self.run_job(True)
        folder = job.results(self.root)
        self.run_job().results(self.root)
        with self.lab.core.lock:
            self.lab.core.jobs[job.id]["finished"] = time.time() - 5000
            self.lab.core.tick()
        self.assertEqual(job.status()["state"], "expired")
        self.stop()
        root, until = self.hidden()
        self.addCleanup(root.destroy)
        theme(root)
        panel = LibraryPanel(root)
        panel.pack()
        with mock.patch.object(Client, "request", side_effect=AssertionError("unexpected network")):
            panel.bind_client(offline_client(self.base))
            panel.reload.invoke()
            until(lambda: not panel.busy)
            self.assertEqual(len(panel.table.get_children()), 2)
            panel.query.set("XOR")
            self.assertEqual(panel.selected()["id"], job.id)
            panel.filter.set("python-demo")
            self.assertFalse(panel.selected())
            panel.clear()
            panel.filter.set("neural-demo")
            panel.verify.invoke()
            until(lambda: not panel.busy)
            self.assertEqual(panel.checks[job.id][0], "ok")
            with mock.patch("scs.library_ui.preview") as show:
                panel.view.invoke()
                until(lambda: not panel.busy)
                short, title, points = show.call_args.args[-1]
                self.assertIn("准确率", short)
                self.assertIn("训练损失", title)
                self.assertGreater(len(points), 1)
                (folder / "predictions.json").write_bytes(b"{}")
                panel.view.invoke()
                until(lambda: not panel.busy)
                show.assert_called_once()
                self.assertEqual(panel.checks[job.id][0], "bad")
            panel.verify.invoke()
            until(lambda: not panel.busy)
            self.assertIn("predictions.json", panel.detail["text"])
            (folder / "predictions.json").unlink()
            panel.verify.invoke()
            until(lambda: not panel.busy)
            self.assertIn("缺失", panel.detail["text"])

    def test_results_entry_points_do_not_start_or_initialize_lab(self):
        from scs import cli, launcher
        from scs.library_ui import offline_client
        unused = self.base.parent / "not-initialized"
        with self.assertRaisesRegex(Problem, "local_lab_results_unavailable"):
            offline_client(unused)
        self.assertFalse(unused.exists())
        with mock.patch("scs.library_ui.main") as show, mock.patch("scs.local_lab.main", side_effect=AssertionError()):
            with mock.patch("sys.argv", ["scs", "results", "--lab", str(self.base)]):
                cli.main()
            show.assert_called_once_with(lab=self.base, credentials=None, state=None)
            with mock.patch("sys.argv", ["scs.launcher", "--results", "--windowed"]):
                self.assertEqual(launcher.start(), 0)
            self.assertEqual(show.call_count, 2)
            if os.name == "nt":
                with mock.patch("sys.argv", ["scs.launcher", "--results"]), \
                        mock.patch("scs.launcher.subprocess.Popen") as spawn, mock.patch.object(Path, "is_file", return_value=True):
                    self.assertEqual(launcher.start(), 0)
                self.assertIn("--results", spawn.call_args.args[0])
                self.assertIn("--windowed", spawn.call_args.args[0])
