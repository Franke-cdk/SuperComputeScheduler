"""First-time bulk retrieval against disposable lab jobs and hidden native controls."""
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from scs.common import MIB, Problem
from scs.local_lab import LocalLab
from scs.sdk import ApiError, Client, waiting_results


class CollectionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="scs-collect-")
        self.addCleanup(temp.cleanup)
        self.lab = LocalLab(Path(temp.name) / "lab")
        self.addCleanup(self.lab.close)
        self.client = self.lab.client
        self.result = self.lab.project / "result"

    def run_job(self, name="example", client=None):
        job = (client or self.client).submit(self.lab.project / "input" / "python", software="python-demo",
                name=name, params={"sleep_seconds": 0.01}, resources={"scratch_mb": 8})
        self.assertEqual(job.wait(10)["state"], "returning")
        return job

    def move_deadline(self, job, seconds):
        with self.lab.core.lock:
            internal = self.lab.core.jobs[job.id]
            internal["finished"] = time.time() + seconds - self.lab.core.config["policy"]["retention_seconds"]
            self.lab.core.tick()

    def test_only_own_batch_returns_sorted_by_server_retention_and_checked_again(self):
        first, soon = self.run_job("first"), self.run_job("soon")
        other = self.run_job("other", self.lab.admin)
        self.move_deadline(soon, 40)
        self.assertEqual([j["id"] for j in self.client.waiting_results()], [soon.id, first.id])
        self.assertEqual([j["id"] for j in self.lab.admin.waiting_results()], [other.id])
        self.assertEqual(waiting_results([dict(first.status(), mode="interactive"),
                                          dict(first.status(), outputs=[]), dict(first.status(), mine=False)]), [])
        with self.assertRaisesRegex(ApiError, "result_no_longer_waiting"):
            self.lab.admin.job(soon.id).collect(self.result)
        self.move_deadline(soon, -1)
        with self.assertRaisesRegex(ApiError, "result_no_longer_waiting"):
            soon.collect(self.result)
        first.collect(self.result)
        self.assertTrue(first.verify_results()["ok"])
        with self.assertRaisesRegex(ApiError, "result_no_longer_waiting"):
            first.collect(self.result / "extra")
        self.assertFalse((self.result / "extra").exists())
        self.assertEqual(self.client.waiting_results(), [])

    def test_space_and_existing_folders_do_not_overwrite_or_ack(self):
        job = self.run_job()
        root = self.result
        root.mkdir(exist_ok=True)
        (root / "keep").write_bytes(b"a" * MIB)
        with self.assertRaisesRegex(ApiError, "local_result_quota"):
            job.collect(root, local_quota_mb=1)
        self.assertFalse((root / job.id).exists())
        with mock.patch("scs.sdk.shutil.disk_usage") as space:
            space.return_value.free = 0
            with self.assertRaisesRegex(ApiError, "local_disk_full"):
                job.collect(root, local_quota_mb=2)
        for relative in ("." + job.id + ".scs-parts", job.id):
            folder = root / relative
            folder.mkdir()
            sample = folder / "result.json"
            sample.write_text("do not change", encoding="utf-8")
            with self.assertRaisesRegex(ApiError, "local_result_target_exists"):
                job.collect(root)
            self.assertEqual(sample.read_text(encoding="utf-8"), "do not change")
        self.assertEqual(job.status()["state"], "returning")
        self.assertFalse(self.client.pending_operations())
        self.assertFalse(self.client.local_results())

    def test_new_file_during_transfer_is_not_replaced(self):
        job = self.run_job()
        send = self.client.request
        path = self.result / job.id / "result.json"
        def change(method, endpoint, *args, **kwargs):
            if "/outputs/" in endpoint and not path.exists():
                path.write_bytes(b"keep")
            return send(method, endpoint, *args, **kwargs)
        with mock.patch.object(self.client, "request", side_effect=change):
            with self.assertRaisesRegex(Problem, "local_result_target_exists"):
                job.collect(self.result)
        self.assertEqual(path.read_bytes(), b"keep")
        self.assertEqual(job.status()["state"], "returning")
        self.assertFalse(self.client.local_results())

    def test_incomplete_download_requires_original_recovery(self):
        job = self.run_job()
        send = self.client.request
        def cut(method, path, *args, **kwargs):
            if "/outputs/" in path:
                raise ApiError("synthetic_interruption", 503)
            return send(method, path, *args, **kwargs)
        with mock.patch.object(self.client, "request", side_effect=cut):
            with self.assertRaisesRegex(ApiError, "synthetic_interruption"):
                job.collect(self.result)
        marker = self.client._recovery.read("download", job.id)
        with self.assertRaisesRegex(Problem, "result_recovery_pending"):
            job.collect(self.lab.project / "other")
        self.assertFalse((self.lab.project / "other").exists())
        self.assertEqual(self.client._recovery.read("download", job.id), marker)
        self.assertEqual(self.client.recover("download", job.id), self.result / job.id)
        self.assertTrue(job.verify_results()["ok"])

    def test_remaining_uses_server_clock_and_warning_threshold(self):
        from scs.collection_ui import remaining
        for seconds, warning, label in [(901, False, "16 分钟"), (900, True, "15 分钟"),
                                        (59, True, "不足 1 分钟"), (0, True, "已到")]:
            text, urgent = remaining({"expires_at": 1234 + seconds, "eta": {"updated": 1234}})
            self.assertIs(urgent, warning)
            self.assertIn(label, text)
        self.assertEqual(remaining({}), ("未提供", False))

    def connect(self, count):
        try:
            import tkinter as tk
            root = tk.Tk()
        except ImportError:
            self.skipTest("Tk unavailable")
        except tk.TclError:
            self.skipTest("Display unavailable")
        root.withdraw()
        from scs.gui import Window
        self.errors = []
        root.report_callback_exception = lambda _, error, tb: self.errors.append(error)
        self.ui = Window(root, settings=self.lab.base / "ui.json", client=self.client)
        self.addCleanup(self.ui.close)
        self.tab = tab = self.ui.collection
        self.ui.tabs.select(tab.panel)
        self.until(lambda: len(tab.jobs) == count)
        return tab

    def until(self, condition):
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline:
            self.ui.root.update()
            if self.errors:
                raise self.errors[0]
            if condition():
                return
            time.sleep(0.02)
        self.fail("hidden collection panel timeout")

    def test_hidden_urgent_selection_confirm_and_destinations(self):
        regular, urgent = self.run_job("regular"), self.run_job("urgent")
        self.move_deadline(urgent, 120)
        tab = self.connect(2)
        self.assertIn("临期 1", self.ui.tabs.tab(tab.panel, "text"))
        self.ui.destinations.set(urgent.id, result=str(self.result), quota=8, auto=False)
        tab.urgent.invoke()
        self.assertEqual(tab.table.selection(), (urgent.id,))
        with mock.patch("scs.collection_ui.messagebox.askyesno", return_value=False) as dialog:
            tab.start.invoke()
            self.assertIn("限额 8 MB", dialog.call_args.args[1])
        self.assertFalse(self.client.local_results())
        shared = self.lab.project / "chosen"
        self.ui.fields["local_quota_mb"].set("16")
        tab.all.invoke()
        with mock.patch("scs.collection_ui.filedialog.askdirectory", return_value=str(shared)) as choose, \
                mock.patch("scs.collection_ui.messagebox.askyesno", return_value=True):
            tab.start.invoke()
            self.assertTrue(tab.running)
            self.assertEqual(self.ui.downloading, urgent.id)
            choose.assert_called_once()
            self.until(lambda: not tab.running)
        self.assertEqual(tab.successes, 2)
        self.assertTrue((shared / regular.id / "result.json").exists())
        self.assertTrue((self.result / urgent.id / "result.json").exists())
        self.assertEqual(self.ui.destinations.items[regular.id]["quota"], 16)
        self.assertEqual(self.ui.destinations.items[urgent.id]["quota"], 8)
        self.assertTrue(all(j.verify_results()["ok"] for j in (regular, urgent)))
        self.until(lambda: not tab.jobs and all(self.ui.jobs[j.id]["state"] == "completed" for j in (regular, urgent)))

    def test_hidden_stop_failure_isolation_and_offline(self):
        first, second, third = self.run_job("A"), self.run_job("B"), self.run_job("C")
        tab = self.connect(3)
        for job in (first, second, third):
            self.ui.destinations.set(job.id, result=str(self.result), quota=8, auto=False)
        tab.offline()
        self.assertTrue(tab.all.instate(["disabled"]))
        self.ui.refresh()
        self.until(lambda: tab.online)
        tab.all.invoke()
        with mock.patch("scs.collection_ui.messagebox.askyesno", return_value=True):
            tab.start.invoke()
            tab.stop.invoke()
            self.until(lambda: not tab.running)
            self.assertEqual(tab.successes, 1)
            self.assertIn("未开始 2 项", tab.note["text"])
            self.until(lambda: len(tab.jobs) == 2 and self.ui.jobs[first.id]["state"] == "completed")
            existing = self.result / second.id
            existing.mkdir()
            (existing / "keep").write_bytes(b"keep")
            tab.all.invoke()
            tab.start.invoke()
            self.until(lambda: not tab.running)
        self.assertEqual(len(tab.errors), 1)
        self.assertEqual(tab.successes, 1)
        self.assertEqual((existing / "keep").read_bytes(), b"keep")
        self.assertEqual(second.status()["state"], "returning")
        self.assertTrue(third.verify_results()["ok"])

    def test_hidden_lost_confirmation_routes_to_recovery_not_bulk(self):
        job = self.run_job()
        send = self.client.request
        def cut(method, path, *args, **kwargs):
            if path.endswith("/ack"):
                raise ApiError("connection_unavailable", 503)
            return send(method, path, *args, **kwargs)
        with mock.patch.object(self.client, "request", side_effect=cut):
            with self.assertRaisesRegex(ApiError, "connection_unavailable"):
                job.collect(self.result)
        with self.assertRaisesRegex(ApiError, "result_already_indexed"):
            job.collect(self.lab.project / "different")
        tab = self.connect(1)
        self.assertIn("待确认", tab.route(job.id)[0])
        self.assertTrue(tab.all.instate(["disabled"]))
        tab.table.selection_set(job.id)
        self.until(lambda: tab.locate.instate(["!disabled"]))
        self.assertTrue(tab.start.instate(["disabled"]))
        tab.locate.invoke()
        self.assertEqual(self.ui.tabs.select(), str(self.ui.recovery.panel))
        self.assertEqual(self.ui.recovery.selected()["job_id"], job.id)
        self.ui.tabs.select(self.ui.home)
        self.assertEqual(self.ui.primary["text"], "核对断线记录")
        self.ui.primary.invoke()
        self.assertEqual(self.ui.tabs.select(), str(self.ui.recovery.panel))
        self.assertTrue(job.verify_results()["ok"])

    def test_hidden_network_interruption_stops_batch_and_keeps_next_unstarted(self):
        first, second = self.run_job("A"), self.run_job("B")
        tab = self.connect(2)
        for job in (first, second):
            self.ui.destinations.set(job.id, result=str(self.result), quota=8, auto=False)
        tab.all.invoke()
        send = self.client.request
        def cut(method, path, *args, **kwargs):
            if "/outputs/" in path:
                raise ApiError("connection_unavailable", 503)
            return send(method, path, *args, **kwargs)
        with mock.patch("scs.collection_ui.messagebox.askyesno", return_value=True), \
                mock.patch.object(self.client, "request", side_effect=cut):
            tab.start.invoke()
            self.until(lambda: not tab.running)
        self.assertEqual(tab.successes, 0)
        self.assertEqual(len(tab.errors), 1)
        self.assertIn("未开始 1 项", tab.note["text"])
        self.assertFalse((self.result / second.id).exists())
        self.assertEqual([r["job_id"] for r in self.client.pending_operations()], [first.id])
        self.assertEqual(self.client.recover("download", first.id), self.result / first.id)
        self.assertTrue(first.verify_results()["ok"])
        self.assertEqual(second.status()["state"], "returning")

    def test_newer_state_wins_when_another_client_collects(self):
        job = self.run_job()
        tab = self.connect(1)
        self.ui.destinations.set(job.id, result=str(self.result), quota=8, auto=False)
        tab.all.invoke()
        second = Client(self.client.url, self.client.token, self.lab.base / "second-device")
        def delivered_elsewhere(*args, **kwargs):
            other = self.lab.project / "second"
            second.job(job.id).results(other)
            return True
        with mock.patch("scs.collection_ui.messagebox.askyesno", side_effect=delivered_elsewhere):
            tab.start.invoke()
            self.until(lambda: not tab.running)
        self.assertEqual(tab.successes, 0)
        self.assertFalse((self.result / job.id).exists())
        self.assertEqual(len(second.local_results()), 1)
        self.assertFalse(self.client.local_results())
