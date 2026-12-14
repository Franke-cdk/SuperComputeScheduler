"""Disconnected client flows against a separate loopback lab and synthetic files."""
import hashlib
import json
import tempfile
import time
import unittest
import uuid
from pathlib import Path
from unittest import mock

from scs.common import Problem, atomic_json, digest, manifest, read_json
from scs.local_lab import LocalLab
from scs.sdk import ApiError, Client


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="scs-recovery-")
        self.addCleanup(temp.cleanup)
        self.lab = LocalLab(Path(temp.name) / "lab")
        self.addCleanup(self.lab.close)
        self.client = self.lab.client
        self.source = self.lab.project / "input" / "python"
        self.result = self.lab.project / "result"

    def reconnect(self):
        return Client(self.client.url, self.client.token, self.client.state)

    def offline_submit(self, name="Example"):
        key = str(uuid.uuid4())
        with mock.patch.object(self.client, "request", side_effect=ApiError("connection_unavailable", 503)), \
                mock.patch("scs.sdk.time"):
            with self.assertRaisesRegex(ApiError, "connection_unavailable"):
                self.client.submit(self.source, name=name, job_id=key, params={"sleep_seconds": 0.05})
        return key

    def test_only_selected_create_recovers_after_restart_and_dismiss_is_local(self):
        first = self.offline_submit("First")
        second = self.offline_submit("Second")
        client = self.reconnect()
        with mock.patch.object(client, "request", side_effect=AssertionError("unexpected network")):
            pending = client.pending_operations()
            self.assertEqual({row["id"] for row in pending}, {first, second})
            self.assertEqual({row["kind"] for row in pending}, {"upload"})
            self.assertNotIn(client.token, json.dumps(pending))
            self.assertNotIn("source", json.dumps(pending))
            self.assertNotIn("params", json.dumps(pending))
        self.assertEqual(client.queue(), [])
        job = client.recover("upload", first)
        self.assertEqual(job.id, first)
        self.assertEqual(job.wait(10)["state"], "returning")
        client.dismiss_operation("upload", second)
        self.assertEqual(client.pending_operations(), [])
        self.assertTrue((client.state / "jobs" / (second + ".json")).is_file())
        self.assertEqual([j["id"] for j in client.queue()], [first])
        with self.assertRaisesRegex(Problem, "recovery_not_found"):
            client.recover("upload", first)
        self.assertEqual(job.status()["state"], "returning")

    def test_account_endpoint_device_and_request_binding(self):
        key = self.offline_submit()
        client = self.reconnect()
        other = Client(client.url, self.lab.admin.token, client.state)
        self.assertEqual(other.pending_operations(), [])
        with self.assertRaisesRegex(ApiError, "resume_account_mismatch"):
            other.resume(key)
        with self.assertRaisesRegex(Problem, "recovery_not_found"):
            other.recover("upload", key)
        # Only local identity checks. No call to the alternate endpoint may occur.
        alternate = Client(client.url.replace("http:", "https:"), client.token, client.state)
        self.assertEqual(alternate.pending_operations(), [])
        with self.assertRaisesRegex(ApiError, "resume_endpoint_mismatch"):
            alternate.resume(key)
        atomic_json(client.state / "device.json", {"id": str(uuid.uuid4())})
        other_device = self.reconnect()
        self.assertEqual(other_device.pending_operations(), [])
        with self.assertRaisesRegex(ApiError, "resume_account_mismatch"):
            other_device.resume(key)
        path = client.state / "jobs" / (key + ".json")
        record = read_json(path)
        record["spec"]["params"] = {"sleep_seconds": 0.2}
        atomic_json(path, record)
        with self.assertRaisesRegex(Problem, "local_idempotency_conflict"):
            client.recover("upload", key)
        self.assertEqual(client.queue(), [])
        self.assertEqual(client.pending_operations()[0]["id"], key)

    def test_interrupted_before_create_and_changed_inputs_never_reserve_scratch(self):
        key = str(uuid.uuid4())

        def interrupt(*args, **kwargs):
            self.assertEqual(self.client.pending_operations(), [])
            with self.assertRaisesRegex(Problem, "recovery_in_progress"):
                self.reconnect().resume(key)
            raise InterruptedError("simulated_local_interruption")

        with mock.patch.object(self.client, "request", side_effect=interrupt):
            with self.assertRaises(InterruptedError):
                self.client.submit(self.source, job_id=key)
        original = (self.source / "numbers.json").read_bytes()
        atomic_json(self.source / "numbers.json", {"numbers": [123]})
        client = self.reconnect()
        with self.assertRaisesRegex(ApiError, "local_inputs_changed_use_new_job_id"):
            client.recover("upload", key)
        self.assertEqual(client.queue(), [])
        self.assertEqual(client.resources()["my_quota"]["scratch_reserved_mb"], 0)
        (self.source / "numbers.json").write_bytes(original)
        job = client.recover("upload", key)
        self.assertEqual(job.wait(10)["state"], "returning")
        self.assertEqual(client.pending_operations(), [])

    def test_lost_commit_resolves_without_duplicate_or_requiring_original_input(self):
        send = self.client.request
        committed = []

        def lose_ack(method, path, *args, **kwargs):
            if committed:
                raise ApiError("connection_unavailable", 503)
            reply = send(method, path, *args, **kwargs)
            if path.endswith("/commit"):
                committed.append(reply["id"])
                raise ApiError("connection_unavailable", 503)
            return reply

        with mock.patch.object(self.client, "request", side_effect=lose_ack), mock.patch("scs.sdk.time"):
            with self.assertRaisesRegex(ApiError, "connection_unavailable"):
                self.client.submit(self.source)
        identifier = committed[0]
        before = self.client.job(identifier).wait(10)
        atomic_json(self.source / "numbers.json", {"numbers": [99]})
        job = self.reconnect().recover("upload", identifier)
        self.assertEqual(job.status()["started"], before["started"])
        self.assertEqual(len(self.client.queue()), 1)
        self.assertEqual(self.client.pending_operations(), [])
        self.assertEqual(read_json(job.results(self.result) / "result.json")["sum"], 10)

    def test_partial_download_recovers_same_directory_offset_and_quota(self):
        job = self.client.submit(self.source)
        status = job.wait(10)
        index = next(i for i, f in enumerate(status["outputs"]) if f["path"] == "result.json")
        url = f"/v1/jobs/{job.id}/outputs/{index}?offset="
        send = self.client.request

        def cut(method, path, *args, **kwargs):
            if path == url + "0":
                return send(method, path, *args, **kwargs)[:7]
            if path == url + "7":
                raise ApiError("connection_unavailable", 503)
            return send(method, path, *args, **kwargs)

        interrupted = []
        with mock.patch.object(self.client, "request", side_effect=cut), mock.patch("scs.sdk.time"):
            with self.assertRaisesRegex(ApiError, "connection_unavailable"):
                job.results(self.result, local_quota_mb=4, progress=interrupted.append)
        self.assertEqual(interrupted[-1]["phase"], "retrying")
        ready = sum(f["size"] for f in status["outputs"][:index]) + 7
        self.assertEqual(interrupted[-1]["ready_bytes"], ready)
        client = self.reconnect()
        item, = client.pending_operations()
        self.assertEqual(item["kind"], "download")
        self.assertEqual(item["local_quota_mb"], 4)
        self.assertNotIn("result_dir", item)
        resumed = []
        with mock.patch.object(client, "request", wraps=client.request) as calls:
            folder = client.recover("download", job.id, progress=resumed.append)
        self.assertTrue(any(e["ready_bytes"] == ready and e["transferred_bytes"] == 0 for e in resumed))
        self.assertEqual(resumed[-1]["transferred_bytes"], resumed[-1]["total_bytes"] - ready)
        self.assertEqual(resumed[-1]["phase"], "complete")
        self.assertIn(url + "7", [call.args[1] for call in calls.call_args_list])
        self.assertEqual(folder, self.result / job.id)
        self.assertEqual(digest(folder / "result.json"), status["outputs"][index]["sha256"])
        self.assertEqual(job.status()["state"], "completed")
        self.assertEqual(client.pending_operations(), [])

    def test_saved_snapshot_and_lost_requeue_ack_are_reused(self):
        # Seed an editor and immutable snapshot only. No application window is opened.
        core = self.lab.core
        with mock.patch("scs.window_stream.desktop_available", return_value=True), \
                mock.patch("scs.forecast.Allocation.reason", return_value="interactive_session_limit"):
            editor = self.client.submit(self.lab.project / "input" / "model", software="model-editor",
                                        mode="interactive", resources={"scratch_mb": 8})
            request_id, revision_id, solve_id = (str(uuid.uuid4()) for _ in range(3))
            with core.lock:
                session = core.jobs[editor.id]
                folder = core.sessions.revision_directory(session, revision_id)
                atomic_json(folder / "model.json", {"length": 3, "points": 51, "source": 1.0})
                files = manifest(folder)
                session["revisions"] = {revision_id: {
                    "id": revision_id, "request_id": request_id, "session_id": editor.id, "manifest": files,
                    "manifest_sha256": hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest(),
                    "created": time.time(), "local_synced": False, "save_source": "example_api"}}
                session["control_device"] = self.client.device
                core.save(session)
            send = self.client.request

            def lose_ack(method, path, *args, **kwargs):
                response = send(method, path, *args, **kwargs)
                if path.endswith(("/ack", "/solve-revision")):
                    raise ApiError("connection_unavailable", 503)
                return response

            with mock.patch.object(self.client, "request", side_effect=lose_ack):
                with self.assertRaisesRegex(ApiError, "connection_unavailable"):
                    editor.save_model(self.lab.project / "models", request_id=request_id)
            client = self.reconnect()
            self.assertEqual(client.pending_operations()[0]["kind"], "save")
            revision = client.recover("save", request_id)
            self.assertEqual(revision["id"], revision_id)
            self.assertEqual(read_json(Path(revision["local_dir"]) / "model.json")["length"], 3)
            self.assertEqual(len(editor.status()["revisions"]), 1)
            self.assertEqual(len(client.queue()), 1)
            # Simulate only the active lease. The server creates the actual batch job.
            with mock.patch.object(core.sessions, "active", return_value=session), \
                    mock.patch.object(self.client, "request", side_effect=lose_ack):
                with self.assertRaisesRegex(ApiError, "connection_unavailable"):
                    editor.solve_revision(revision_id, job_id=solve_id)
            item, = client.pending_operations()
            self.assertEqual(item["kind"], "solve")
            self.assertEqual(item["revision_id"], revision_id)
            with self.assertRaisesRegex(ApiError, "local_idempotency_conflict"):
                editor.solve_revision(revision_id, job_id=solve_id, resources={"cpu": 2})
            solve = client.recover("solve", solve_id)
            self.assertEqual(solve.id, solve_id)
            self.assertEqual(len(client.queue()), 2)
            self.assertEqual(client.pending_operations(), [])
            editor.cancel()
        self.assertEqual(solve.wait(10)["state"], "returning")
        self.assertAlmostEqual(read_json(solve.results(self.result) / "result.json")["center_grid_value"], 1.125)

    def test_definite_rejections_and_successes_do_not_clutter_recovery(self):
        with self.assertRaisesRegex(ApiError, "request_exceeds_capacity_cpu"):
            self.client.submit(self.source, resources={"cpu": 9999})
        normal = self.client.submit(self.source)
        self.assertEqual(normal.wait(10)["state"], "returning")
        normal.results(self.result)
        self.assertEqual(self.client.pending_operations(), [])
        key = self.offline_submit()
        path = self.client._recovery.folder / ("upload-" + str(uuid.uuid4()) + ".json")
        path.write_text("{", encoding="utf-8")
        self.assertEqual([p["id"] for p in self.client.pending_operations()], [key])
        self.assertEqual(len(self.client.queue()), 1)

    def test_hidden_recovery_tab_requires_confirmation_and_binds_result(self):
        try:
            import tkinter as tk
            from scs.gui import Window
        except ImportError:
            self.skipTest("Tcl/Tk not installed")
        try:
            root = tk.Tk()
        except tk.TclError:
            self.skipTest("No display")
        root.withdraw()
        errors = []
        root.report_callback_exception = lambda _, error, tb: errors.append(error)
        key = self.offline_submit()
        ui = Window(root, client=self.reconnect(), settings=self.lab.base / "prefs.json")
        self.addCleanup(ui.close)
        tab = ui.recovery

        def until(condition):
            end = time.monotonic() + 12
            while time.monotonic() < end:
                root.update()
                if errors:
                    raise errors[0]
                if condition():
                    return
                time.sleep(0.04)
            self.fail(ui.notice.get())

        until(lambda: tab.selected() and ui.catalog)
        self.assertEqual(ui.tabs.tab(tab.panel, "text"), "断线恢复 (1)")
        self.assertEqual(tab.selected()["id"], key)
        ui.tabs.select(tab.panel)
        with mock.patch("scs.recovery_ui.messagebox.askyesno", return_value=False):
            tab.retry.invoke()
        self.assertFalse(self.client.queue())
        with mock.patch("scs.recovery_ui.messagebox.askyesno", return_value=True):
            tab.retry.invoke()
        until(lambda: ui.selected() and ui.selected()["state"] == "returning" and not tab.items)
        self.assertEqual(ui.selected()["id"], key)
        job = self.client.job(key)
        with mock.patch.object(self.client, "request", side_effect=ApiError("connection_unavailable", 503)):
            with self.assertRaisesRegex(ApiError, "connection_unavailable"):
                job.results(self.result, local_quota_mb=12)
        ui.refresh()
        until(lambda: tab.selected() and tab.selected()["kind"] == "download")
        ui.tabs.select(tab.panel)
        with mock.patch("scs.recovery_ui.messagebox.askyesno", return_value=True):
            tab.retry.invoke()
        until(lambda: ui.destinations.folder(key) and not tab.items)
        self.assertEqual(ui.destinations.folder(key), self.result / key)
        self.assertEqual(ui.destinations.items[key]["quota"], 12)
        self.assertEqual(ui.primary["text"], "查看结果")
        self.assertEqual(len(self.client.queue()), 1)
