"""Exercise policy previews and optimistic updates in a dedicated synthetic lab."""
import json
import tempfile
import time
import unittest
import uuid
from pathlib import Path
from unittest import mock

from scs.local_lab import LocalLab
from scs.sdk import ApiError


class PolicyReviewTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="scs-policy-")
        self.addCleanup(temp.cleanup)
        self.lab = LocalLab(Path(temp.name) / "lab")
        self.addCleanup(self.lab.close)
        self.admin, self.user = self.lab.admin, self.lab.client
        self.source = self.lab.project / "input" / "python"

    def test_admin_only_preview_is_read_only_and_uses_allowlisted_fields(self):
        config = self.lab.core.root / "config.json"
        before = config.read_bytes()
        self.lab.core.config["policy"]["local_note"] = "excluded"
        original = self.admin.admin_policy()
        patch = {"users": {"demo": {"priority": 8, "weight": 1}}, "policy": {"retention_seconds": 7200}}
        report = self.admin.preview_policy(patch, expected_revision=original["revision"])
        self.assertTrue(report["applicable"])
        self.assertEqual({c["field"] for c in report["changes"]}, {"priority", "retention_seconds"})
        self.assertEqual(config.read_bytes(), before)
        self.assertEqual(original, self.admin.admin_policy())
        for key in ("token_sha256", "local_note", "executable", "excluded", self.user.token):
            self.assertNotIn(key, json.dumps([original, report]))
        for operation in (lambda: self.user.preview_policy(patch), lambda: self.user.apply_policy(patch, report["preview_id"])):
            with self.assertRaisesRegex(ApiError, "admin_required") as error:
                operation()
            self.assertEqual(error.exception.status, 403)
        for invalid in ({"policy": {"tick_seconds": True}}, {"policy": {"local_note": 3}},
                        {"users": {"demo": {"role": "admin"}}}, {"users": {"demo": {"priority": 101}}}):
            with self.assertRaises(ApiError):
                self.admin.preview_policy(invalid)
        noop = self.admin.preview_policy({"users": {"demo": {"weight": 1}}})
        self.assertFalse(noop["applicable"])
        self.assertIsNone(noop["preview_id"])
        with self.assertRaisesRegex(ApiError, "invalid_policy_preview"):
            self.admin.apply_policy(patch, None)
        self.assertEqual(config.read_bytes(), before)
        applied = self.admin.apply_policy(patch, report["preview_id"])
        current = self.admin.admin_policy()
        self.assertEqual(current["revision"], applied["revision"])
        self.assertNotEqual(original["revision"], current["revision"])
        self.assertEqual(current["users"]["demo"]["priority"], 8)
        self.assertEqual(current["policy"]["retention_seconds"], 7200)

    def test_patch_binding_stale_clients_and_replayed_confirmation(self):
        revision = self.admin.admin_policy()["revision"]
        patch = {"users": {"demo": {"weight": 4}}}
        report = self.admin.preview_policy(patch, expected_revision=revision)
        with self.assertRaisesRegex(ApiError, "policy_preview_stale"):
            self.admin.apply_policy({"users": {"demo": {"weight": 3}}}, report["preview_id"])
        self.admin.update_policy({"users": {"demo": {"priority": 15}}})
        with self.assertRaisesRegex(ApiError, "policy_changed_reload"):
            self.admin.preview_policy(patch, expected_revision=revision)
        with self.assertRaisesRegex(ApiError, "policy_preview_stale"):
            self.admin.apply_policy(patch, report["preview_id"])
        self.assertEqual(self.admin.admin_policy()["users"]["demo"]["weight"], 1)
        new = self.admin.preview_policy(patch)
        self.admin.apply_policy(patch, new["preview_id"])
        with self.assertRaisesRegex(ApiError, "policy_preview_stale"):
            self.admin.apply_policy(patch, new["preview_id"])
        self.assertEqual(self.admin.admin_policy()["users"]["demo"]["priority"], 15)

    def test_exact_minima_for_queued_and_reserved_jobs_rechecked_at_apply(self):
        patch = {"capacity": {"cpu": 1, "scratch_mb": 7}, "licenses": {"demo": 0},
                 "users": {"demo": {"scratch_mb": 8}}}
        initial = self.admin.preview_policy(patch)
        self.assertTrue(initial["applicable"])
        with mock.patch("scs.forecast.Allocation.reason", return_value="user_concurrency_limit"):
            task = self.user.submit(self.source, software="mock", resources={"cpu": 2, "scratch_mb": 16})
            self.assertEqual(task.status()["state"], "queued")
            report = self.admin.preview_policy(patch)
            self.assertFalse(report["applicable"])
            self.assertIsNone(report["preview_id"])
            self.assertEqual({(i["section"], i["field"]): i["minimum"] for i in report["blockers"]},
                             {("capacity", "cpu"): 2, ("capacity", "scratch_mb"): 16, ("licenses", "demo"): 1,
                              ("users", "scratch_mb"): 16})
            with self.assertRaises(ApiError) as error:
                self.admin.apply_policy(patch, initial["preview_id"])
            self.assertEqual(error.exception.status, 409)
            self.assertEqual(self.admin.admin_policy()["capacity"]["cpu"], 2)
            self.assertEqual(task.status()["state"], "queued")
            task.cancel()

    def test_shorter_retention_counts_pending_results_and_does_not_delete(self):
        task = self.user.submit(self.source, software="python-demo", params={"sleep_seconds": 0.05})
        self.assertEqual(task.wait(10)["state"], "returning")
        with self.lab.core.lock:
            self.lab.core.jobs[task.id]["finished"] = time.time() - 90
        patch = {"policy": {"retention_seconds": 60}}
        report = self.admin.preview_policy(patch)
        self.assertEqual(report["impact"]["retention_shortened"], 1)
        self.assertEqual(report["impact"]["retention_due"], 1)
        self.assertEqual(report["impact"]["unclaimed_due"], 1)
        self.assertNotIn(task.id, json.dumps(report))
        self.assertEqual(self.admin.admin_policy()["policy"]["retention_seconds"], 3600)
        path = task.results(self.lab.project / "result")
        self.assertTrue((path / "result.json").exists())
        with self.assertRaisesRegex(ApiError, "policy_preview_stale"):
            self.admin.apply_policy(patch, report["preview_id"])
        current = self.admin.preview_policy(patch)
        self.assertEqual(current["impact"]["unclaimed_due"], 0)
        self.assertEqual(task.status()["state"], "completed")

    def test_upload_crossing_shortened_deadline_invalidates_preview(self):
        identifier = str(uuid.uuid4())
        self.user.request("POST", "/v1/jobs", {"id": identifier, "client": "Example", "project": "Demo",
                          "name": "Pending upload", "software": "mock", "version": "demo-1", "inputs": []})
        patch = {"policy": {"upload_ttl_seconds": 30}}
        report = self.admin.preview_policy(patch)
        self.assertEqual(report["impact"]["upload_shortened"], 1)
        self.assertEqual(report["impact"]["upload_due"], 0)
        with self.lab.core.lock:
            self.lab.core.jobs[identifier]["updated"] = time.time() - 40
        with self.assertRaisesRegex(ApiError, "policy_preview_stale"):
            self.admin.apply_policy(patch, report["preview_id"])
        self.assertEqual(self.admin.preview_policy(patch)["impact"]["upload_due"], 1)
        self.assertEqual(self.user.job(identifier).status()["state"], "uploading")

    def test_runtime_warning_and_concurrency_reduction_do_not_kill_running_jobs(self):
        self.admin.update_policy({"users": {"demo": {"max_running": 2}}})
        jobs = [self.user.submit(self.source, software="python-demo", params={"sleep_seconds": 20}) for _ in range(2)]
        end = time.monotonic() + 10
        while not all(j.status()["state"] == "running" for j in jobs):
            if time.monotonic() > end:
                self.fail("temporary jobs did not start")
            time.sleep(0.05)
        with self.lab.core.lock:
            for job in jobs:
                self.lab.core.jobs[job.id]["started"] = time.time() - 5
        limits = self.admin.preview_policy({"policy": {"max_job_seconds": 2}})
        self.assertEqual(limits["impact"]["runtime_due"], 2)
        self.assertEqual(limits["impact"]["runtime_shortened"], 2)
        patch = {"users": {"demo": {"max_running": 1}}}
        report = self.admin.preview_policy(patch)
        self.assertEqual(report["impact"]["over_concurrency"], 1)
        self.admin.apply_policy(patch, report["preview_id"])
        for job in jobs:
            self.assertEqual(job.status()["state"], "running")
            job.cancel()

    def test_hidden_admin_preview_draft_preservation_and_reload_after_conflict(self):
        try:
            import tkinter as tk
            from scs.admin_gui import AdminWindow
        except ImportError:
            self.skipTest("Tcl/Tk not installed")
        try:
            root = tk.Tk()
        except tk.TclError:
            self.skipTest("No local display")
        root.withdraw()
        errors = []
        root.report_callback_exception = lambda _, error, tb: errors.append(error)
        ui = AdminWindow(root, self.admin)
        self.addCleanup(ui.close)

        def pump():
            end = time.monotonic() + 10
            while time.monotonic() < end:
                root.update()
                if errors:
                    raise errors[0]
                if not ui.transaction:
                    return
                time.sleep(0.025)
            self.fail(ui.notice.get())

        pump()
        ui.values["policy", "retention_seconds"].set("1800")
        ui.user_table.selection_set("demo")
        pump()
        ui.user_values["priority"].set("7")
        ui.user_values["weight"].set("01")
        ui.user_table.selection_set("admin")
        pump()
        ui.user_table.selection_set("demo")
        pump()
        self.assertEqual(ui.user_values["priority"].get(), "7")
        ui.preview_user.invoke()
        pump()
        self.assertEqual(ui.preview[1], {"users": {"demo": {"priority": 7}}})
        self.assertIn("优先级", ui.review.text.get("1.0", "end"))
        self.admin.update_policy({"users": {"demo": {"weight": 3}}})
        ui.review.apply_button.invoke()
        pump()
        self.assertIsNone(ui.preview)
        self.assertIn("重新读取", ui.notice.get())
        self.assertEqual(self.admin.admin_policy()["users"]["demo"]["priority"], 0)
        ui.reload()
        pump()
        self.assertEqual(ui.user_values["priority"].get(), "7")
        self.assertEqual(ui.user_values["weight"].get(), "3")
        ui.user_values["weight"].set("4")
        ui.reset_user.invoke()
        self.assertEqual(ui.user_values["weight"].get(), "3")
        self.assertEqual(ui.user_values["priority"].get(), "0")
        ui.user_values["priority"].set("7")
        ui.preview_user.invoke()
        pump()
        ui.review.apply_button.invoke()
        pump()
        self.assertEqual(self.admin.admin_policy()["users"]["demo"]["priority"], 7)
        self.assertEqual(ui.values["policy", "retention_seconds"].get(), "1800")
        ui.preview_rules.invoke()
        pump()
        self.assertIn("30 分钟", ui.review.text.get("1.0", "end"))
        ui.values["policy", "retention_seconds"].set("900")
        ui.review.apply_button.invoke()
        pump()
        self.assertIsNone(ui.preview)
        self.assertEqual(self.admin.admin_policy()["policy"]["retention_seconds"], 3600)
        ui.preview_rules.invoke()
        pump()
        ui.review.apply_button.invoke()
        pump()
        self.assertEqual(self.admin.admin_policy()["policy"]["retention_seconds"], 900)
        job = self.user.submit(self.source, resources={"scratch_mb": 16})
        ui.values["capacity", "scratch_mb"].set("8")
        ui.preview_rules.invoke()
        pump()
        self.assertIn("至少需要 16", ui.review.text.get("1.0", "end"))
        self.assertTrue(ui.review.apply_button.instate(["disabled"]))
        self.assertIsNone(ui.preview)
        self.assertEqual(self.admin.admin_policy()["capacity"]["scratch_mb"], 512)
        ui.reset_rules.invoke()
        self.assertEqual(ui.values["capacity", "scratch_mb"].get(), "512")
        self.assertEqual(ui.values["policy", "retention_seconds"].get(), "900")
        job.cancel()
