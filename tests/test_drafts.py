"""Drafts never submit on selection. All jobs and private paths here are disposable fixtures."""
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from scs.common import Problem, atomic_json, manifest, read_json, submission_digest
from scs.desktop import Destinations
from scs.drafts import form_values, review
from scs.local_lab import LocalLab
from scs.sdk import ApiError, Client


class DraftTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="scs-draft-")
        self.addCleanup(temp.cleanup)
        self.lab = LocalLab(Path(temp.name) / "lab")
        self.addCleanup(self.lab.close)
        self.client = self.lab.client
        self.source = self.lab.project / "input" / "python"
        self.dest = self.lab.project / "result"

    def origin(self, name="Simple test"):
        job = self.client.submit(self.source, software="python-demo", client="Example", project="Lesson",
                                 name=name, params={"sleep_seconds": 0.02, "sample": "alpha"},
                                 resources={"scratch_mb": 8}, estimated_seconds=25)
        self.assertEqual(job.wait(10)["state"], "returning")
        return job

    def record(self, job):
        return self.client.state / "jobs" / (job.id + ".json")

    def test_sdk_draft_only_sends_digest_and_new_job_is_independent_after_expiry(self):
        job = self.origin("A" * 100)
        folder = job.results(self.dest)
        with self.lab.core.lock:
            self.lab.core.jobs[job.id]["finished"] = time.time() - 5000
            self.lab.core.tick()
        self.assertEqual(job.status()["state"], "expired")
        before = self.client.resources()["reserved"]
        with mock.patch.object(self.client, "request", wraps=self.client.request) as send:
            draft = job.draft()
        send.assert_called_once()
        method, url, body = send.call_args.args
        self.assertEqual((method, url), ("POST", f"/v1/jobs/{job.id}/verify-submission"))
        self.assertEqual(set(body), {"sha256"})
        self.assertEqual(body["sha256"], submission_digest(read_json(self.record(job))["spec"]))
        self.assertEqual(self.client.resources()["reserved"], before)
        self.assertEqual(len(self.client.queue()), 1)
        self.assertNotIn("job_id", draft)
        self.assertEqual(draft["input_dir"], self.source)
        self.assertEqual(draft["expected_inputs"], manifest(self.source))
        self.assertEqual(draft["estimated_seconds"], 25)
        self.assertEqual(draft["resources"]["ram_mb"], 256)
        self.assertEqual(draft["params"]["sample"], "alpha")
        self.assertLessEqual(len(draft["name"]), 100)
        draft["params"]["sample"] = "beta"
        next_job = self.client.submit(**draft)
        self.assertNotEqual(job.id, next_job.id)
        self.assertEqual(next_job.wait(10)["state"], "returning")
        self.assertEqual(read_json(self.record(job))["spec"]["params"]["sample"], "alpha")
        self.assertEqual(next_job.draft()["params"]["sample"], "beta")
        self.assertEqual(next_job.draft()["name"], draft["name"])
        self.assertTrue(job.verify_results()["ok"])
        self.assertEqual(read_json(folder / "result.json")["sum"], 10)

    def test_scope_required_even_for_admin_or_legacy_records(self):
        job = self.origin()
        for other in (Client(self.client.url, self.lab.admin.token, self.client.state),
                      Client(self.client.url.replace("http:", "https:"), self.client.token, self.client.state),
                      Client(self.client.url, self.client.token, self.lab.base / "second-device")):
            with mock.patch.object(other, "request", side_effect=AssertionError("unexpected request")):
                with self.assertRaisesRegex(Problem, "draft_local_record_required"):
                    other.job(job.id).draft()
        file = self.record(job)
        record = read_json(file)
        api = f"/v1/jobs/{job.id}/verify-submission"
        with self.assertRaisesRegex(Problem, "job_not_found"):
            self.lab.admin.request("POST", api, {"sha256": submission_digest(record["spec"])})
        record.pop("scope")
        atomic_json(file, record)
        with self.assertRaisesRegex(Problem, "draft_local_record_required"):
            job.draft()
        self.assertEqual(len(self.client.queue()), 1)

    def test_tampered_parameters_and_obsolete_adapters_are_rejected(self):
        job = self.origin()
        file = self.record(job)
        record = read_json(file)
        record["spec"]["params"]["sample"] = "changed"
        atomic_json(file, record)
        with self.assertRaisesRegex(Problem, "draft_record_mismatch"):
            job.draft()
        record["spec"]["params"]["sample"] = "alpha"
        atomic_json(file, record)
        adapter = self.lab.core.config["adapters"]["python-demo"]
        for change in ({"version": "demo-other"}, {"enabled": False}, {"interactive_only": True}):
            with mock.patch.dict(adapter, change), self.assertRaisesRegex(Problem, "draft_adapter_changed"):
                job.draft()
        with mock.patch.object(self.client, "request", side_effect=ApiError("route_not_found", 404)), \
                self.assertRaisesRegex(Problem, "draft_server_unsupported"):
            job.draft()
        self.assertFalse(self.client.pending_operations())

    def test_upload_and_special_jobs_cannot_turn_into_unrelated_submissions(self):
        job = self.origin()
        internal = self.lab.core.jobs[job.id]
        for patch in ({"state": "uploading"}, {"continued_from": {}}, {"source_revision": {}}, {"reopened_from": {}}):
            with mock.patch.dict(internal, patch), self.assertRaisesRegex(Problem, "draft_special_job"):
                job.draft()
        training = self.client.submit(self.lab.project / "input" / "neural", software="neural-demo",
                                      params={"epochs": 30}, resources={"scratch_mb": 8})
        self.assertEqual(training.wait(10)["state"], "returning")
        child = training.continue_training(training.results(self.dest), additional_epochs=5)
        self.assertEqual(child.wait(10)["state"], "returning")
        with self.assertRaisesRegex(Problem, "draft_special_job"):
            child.draft()
        self.assertEqual(training.draft()["params"], {"epochs": 30})

    def test_changed_input_requires_new_review_before_any_network_or_staging(self):
        (self.source / "old.txt").write_bytes(b"one")
        job = self.origin()
        draft = job.draft()
        (self.source / "old.txt").unlink()
        (self.source / "extra.txt").write_bytes(b"two")
        atomic_json(self.source / "numbers.json", {"numbers": [6, 8]})
        with mock.patch.object(self.client, "request", side_effect=AssertionError("unexpected request")):
            with self.assertRaisesRegex(Problem, "draft_inputs_changed"):
                self.client.submit(**draft)
        self.assertFalse(self.client.pending_operations())
        self.assertEqual(len(list((self.client.state / "jobs").glob("*.json"))), 1)
        reviewed, question = review(self.source, draft, {"result": self.dest}, draft["expected_inputs"])
        self.assertIn("新增 1 个，修改 1 个，移除 1 个", question)
        self.assertIn("extra.txt", question)
        draft["expected_inputs"] = reviewed
        new = self.client.submit(**draft)
        self.assertEqual(new.wait(10)["state"], "returning")
        self.assertEqual(read_json(new.results(self.dest) / "result.json")["sum"], 14)

    def test_empty_original_manifest_is_also_guarded(self):
        empty = self.lab.project / "empty"
        empty.mkdir()
        job = self.client.submit(empty, software="mock", params={"sleep_seconds": 0.01})
        draft = job.draft()
        self.assertEqual(draft["expected_inputs"], [])
        (empty / "new.txt").write_bytes(b"new")
        with self.assertRaisesRegex(Problem, "draft_inputs_changed"):
            self.client.submit(**draft)
        self.assertEqual(len(self.client.queue()), 1)

    def connect(self, job, *, saved=True):
        try:
            import tkinter as tk
            root = tk.Tk()
        except ImportError:
            self.skipTest("Tk unavailable")
        except tk.TclError:
            self.skipTest("Display unavailable")
        from scs.gui import Window
        root.withdraw()
        if saved:
            Destinations(self.client).set(job.id, result=str(self.dest), project=str(self.lab.project),
                                          quota=18, auto=False)
        self.errors = []
        root.report_callback_exception = lambda _, error, tb: self.errors.append(error)
        self.ui = ui = Window(root, client=self.client, settings=self.lab.base / "prefs.json", presets=self.lab.presets())
        self.addCleanup(ui.close)
        self.until(lambda: ui.selected() and ui.selected()["id"] == job.id)
        ui.fields["name"].set("Unsent task")
        ui.auto.set(True)
        self.original = ui.form_snapshot()
        ui.reuse.invoke()
        self.until(lambda: ui.draft is not None and "submit" not in ui.busy)
        return ui

    def until(self, condition):
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline:
            self.ui.root.update()
            if self.errors:
                raise self.errors[0]
            if condition():
                return
            time.sleep(0.025)
        self.fail("draft action timeout")

    def test_hidden_copy_preserves_old_form_and_cancel_does_not_submit(self):
        job = self.origin()
        ui = self.connect(job)
        self.assertEqual(ui.tabs.select(), str(ui.form))
        self.assertEqual(ui.fields["name"].get(), "Simple test · 副本")
        self.assertEqual(ui.fields["input_dir"].get(), str(self.source))
        self.assertEqual(ui.fields["result_dir"].get(), str(self.dest))
        self.assertEqual(ui.fields["local_quota_mb"].get(), "18")
        self.assertFalse(ui.auto.get())
        ui.persist()
        self.assertEqual(read_json(ui.settings), self.original)
        with mock.patch("scs.gui.messagebox.askyesno", return_value=False) as dialog:
            ui.submit_button.invoke()
            self.until(lambda: "submit" not in ui.busy)
            self.assertIn("新增 0 个，修改 0 个，移除 0 个", dialog.call_args.args[1])
        self.assertEqual(len(self.client.queue()), 1)
        ui.restore.invoke()
        self.assertIsNone(ui.draft)
        self.assertEqual(ui.form_snapshot(), self.original)

    def test_hidden_review_detects_late_edit_then_submits_and_restores(self):
        job = self.origin()
        ui = self.connect(job)
        ui.fields["params"].set(json.dumps({"sleep_seconds": 0.03}))
        ui.fields["estimated_seconds"].set("42")
        ui.auto.set(True)

        def edited(*args, **kwargs):
            atomic_json(self.source / "numbers.json", {"numbers": [17, 5]})
            return True

        with mock.patch("scs.gui.messagebox.askyesno", side_effect=edited):
            ui.submit_button.invoke()
            self.until(lambda: "submit" not in ui.busy)
        self.assertIn("draft_inputs_changed", ui.notice.get())
        self.assertEqual(list(ui.destinations.items), [job.id])
        self.assertIsNotNone(ui.draft)
        self.assertEqual(len(self.client.queue()), 1)
        with mock.patch("scs.gui.messagebox.askyesno", return_value=True) as confirm:
            ui.submit_button.invoke()
            self.until(lambda: len(ui.jobs) == 2 and ui.selected() and ui.selected()["id"] != job.id
                       and ui.selected()["state"] == "completed")
            self.assertIn("修改 1 个", confirm.call_args.args[1])
        new = self.client.job(ui.selected()["id"])
        self.assertEqual(read_json(new.local_result_dir() / "result.json")["sum"], 22)
        self.assertEqual(new.status()["estimated_seconds"], 42)
        self.assertEqual(new.draft()["params"], {"sleep_seconds": 0.03})
        self.assertIsNone(ui.draft)
        self.assertEqual(ui.form_snapshot(), self.original)
        self.assertEqual(job.status()["state"], "returning")

    def test_hidden_unbound_sdk_task_and_profile_switch(self):
        job = self.origin()
        ui = self.connect(job, saved=False)
        self.assertEqual(ui.fields["project_dir"].get(), "")
        self.assertEqual(ui.fields["result_dir"].get(), "")
        with mock.patch("scs.gui.filedialog.askdirectory", return_value=str(self.lab.project)):
            ui.folder("project_dir")
        self.assertEqual(ui.fields["input_dir"].get(), str(self.source))
        self.assertEqual(ui.fields["result_dir"].get(), str(self.dest))
        ui.connect(self.lab.admin)
        self.assertIsNone(ui.draft)
        self.assertNotIn("alpha", ui.fields["params"].get())
        self.assertEqual(ui.form_snapshot(), self.original)
        self.until(lambda: ui.catalog)
        ui.mine.set(False)
        self.until(lambda: ui.selected())
        self.assertTrue(ui.reuse.instate(["disabled"]))
        self.assertEqual(len(self.client.queue()), 1)

    def test_missing_or_changed_catalog_cannot_silently_substitute_version(self):
        job = self.origin()
        draft = job.draft()
        with self.assertRaisesRegex(Problem, "draft_adapter_changed"):
            form_values(draft, {}, [])
        ui = self.connect(job)
        catalog = [dict(a, version="demo-other") for a in ui.catalog]
        ui.render({"resources": self.client.resources(), "jobs": self.client.queue(), "catalog": catalog})
        self.assertEqual(ui.fields["version"].get(), "demo-1")
        ui.submit_button.invoke()
        self.assertIn("draft_adapter_changed", ui.notice.get())
        self.assertEqual(len(self.client.queue()), 1)
