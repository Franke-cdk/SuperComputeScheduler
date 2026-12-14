import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from scs.common import Problem, atomic_json, read_json
from scs.local_lab import LocalLab
from scs.sdk import ApiError, Job


class LocalLabTests(unittest.TestCase):
    def test_admin_policy_is_authorized_allowlist_and_rejects_stranded_user_quota(self):
        with tempfile.TemporaryDirectory(prefix="scs-lab-policy-") as temp:
            lab = LocalLab(Path(temp) / "lab")
            try:
                policy = lab.admin.admin_policy()
                text = json.dumps(policy)
                self.assertNotIn("token_sha256", text)
                self.assertNotIn("executable", text)
                self.assertEqual(policy["users"]["demo"]["role"], "user")
                with self.assertRaises(ApiError) as rejected:
                    lab.client.admin_policy()
                self.assertEqual(rejected.exception.status, 403)
                with self.assertRaises(ApiError):
                    lab.admin.update_policy({"users": {"demo": {"role": "admin"}}})
                with self.assertRaises(ApiError):
                    lab.admin.update_policy({"users": {"demo": []}})
                lab.admin.update_policy({"users": {"demo": {"priority": 7, "weight": 2}}})
                self.assertEqual(lab.admin.admin_policy()["users"]["demo"]["priority"], 7)
                job = lab.client.submit(lab.project / "input" / "python", resources={"scratch_mb": 8})
                job.wait(10)
                quota = lab.client.resources()["my_quota"]
                self.assertEqual(quota["scratch_reserved_mb"], 8)
                self.assertNotIn("admin", quota)
                self.assertEqual(lab.admin.admin_policy()["usage"]["admin"]["scratch_reserved_mb"], 0)
                self.assertFalse(lab.admin.job(job.id).status()["mine"])
                self.assertTrue(job.status()["mine"])
                with self.assertRaises(ApiError) as rejected:
                    lab.admin.update_policy({"users": {"demo": {"scratch_mb": 1}}})
                self.assertEqual(rejected.exception.code, "new_user_quota_below_reservations")
            finally:
                lab.close()

    def test_persistent_lab_end_to_end_checks_restart_and_no_unrelated_directory(self):
        with tempfile.TemporaryDirectory(prefix="scs-lab-acceptance-") as temp:
            base = Path(temp) / "lab"
            lab = LocalLab(base)
            try:
                endpoint, device = lab.url, lab.client.device
                # An editable sample may no longer represent the default case.
                atomic_json(lab.project / "input" / "python" / "numbers.json", {"numbers": [42]})
                frame_attempts = []
                real_frame = Job.ui_frame
                def first_paint(job, *args, **kwargs):
                    frame_attempts.append(job.id)
                    if len(frame_attempts) == 1:
                        raise ApiError("blank_window_capture_unsupported", 409)
                    return real_frame(job, *args, **kwargs)
                with mock.patch.object(Job, "ui_frame", first_paint):
                    report = lab.checks()
                self.assertIn(report["status"], {"passed", "partial"})
                self.assertEqual(report["checks"]["python_upload_solve_verified_results"], "passed")
                self.assertEqual(read_json(lab.project / "input" / "python" / "numbers.json")["numbers"], [42])
                self.assertEqual(report["checks"]["queue_and_independent_license_budget"]["observed_reason"], "waiting_license_demo")
                self.assertNotIn(str(base), json.dumps(report))
                if report["status"] == "passed":
                    self.assertGreaterEqual(len(frame_attempts), 2)
                self.assertTrue(list((lab.project / "result").glob("*/result.json")))
                blocker = lab.client.submit(lab.project / "input" / "python", params={"sleep_seconds": 3}, resources={"scratch_mb": 8})
                try:
                    with self.assertRaises(Problem):
                        lab.checks()
                    failed = read_json(base / "lab-report.json")
                    self.assertEqual(failed["status"], "failed")
                    self.assertEqual(failed["error"], "finish_local_lab_tasks_before_checks")
                finally:
                    blocker.cancel()
                atomic_json(lab.project / "input" / "model" / "model.json", {"length": 3, "source": 1, "points": 51})
                with self.assertRaises(Problem):
                    LocalLab(base)
            finally:
                lab.close()
            restarted = LocalLab(base)
            try:
                self.assertEqual(restarted.url, endpoint)
                self.assertEqual(restarted.client.device, device)
                self.assertEqual(read_json(restarted.project / "input" / "model" / "model.json")["length"], 3)
                self.assertTrue(restarted.client.queue())
            finally:
                restarted.close()
            unrelated = Path(temp) / "unrelated"
            unrelated.mkdir()
            (unrelated / "keep.txt").write_text("preserve", encoding="utf-8")
            with self.assertRaises(Problem) as rejected:
                LocalLab(unrelated)
            self.assertEqual(rejected.exception.code, "local_lab_requires_empty_directory")
            self.assertEqual((unrelated / "keep.txt").read_text(), "preserve")

    def test_native_admin_edits_policy_through_api_and_client_uses_lab_presets(self):
        import tkinter as tk
        from scs.admin_gui import AdminWindow
        from scs.gui import Window
        with tempfile.TemporaryDirectory(prefix="scs-lab-native-") as temp:
            lab = LocalLab(Path(temp) / "lab")
            root = tk.Tk()
            root.withdraw()
            admin = AdminWindow(root, lab.admin)
            top = tk.Toplevel(root)
            top.withdraw()
            client = Window(top, client=lab.client, settings=lab.base / "desktop-test.json", presets=lab.presets())
            try:
                deadline = time.monotonic() + 10
                while admin.policy is None:
                    root.update()
                    if time.monotonic() > deadline:
                        self.fail(admin.notice.get())
                    time.sleep(0.03)
                admin.values["policy", "retention_seconds"].set("1200")
                admin.save_rules()
                deadline = time.monotonic() + 5
                while not admin.preview:
                    root.update()
                    if time.monotonic() > deadline:
                        self.fail(admin.notice.get())
                    time.sleep(0.03)
                self.assertEqual(lab.admin.admin_policy()["policy"]["retention_seconds"], 3600)
                admin.review.apply_button.invoke()
                while lab.admin.admin_policy()["policy"]["retention_seconds"] != 1200:
                    root.update()
                    if time.monotonic() > deadline:
                        self.fail(admin.notice.get())
                    time.sleep(0.03)
                client.apply_preset(lab.presets()["神经网络"])
                self.assertEqual(client.fields["software"].get(), "neural-demo")
                self.assertEqual(client.fields["mode"].get(), "batch")
                self.assertEqual(client.client.token, lab.client.token)
                self.assertNotEqual(client.client.token, lab.admin.token)
            finally:
                client.close()
                admin.close()
                lab.close()
