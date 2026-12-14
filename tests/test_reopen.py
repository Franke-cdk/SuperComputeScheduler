"""Local revision reuse over the real HTTP/SDK stack, without starting a desktop."""
import hashlib
import json
import tempfile
import time
import unittest
import uuid
from pathlib import Path
from unittest import mock

from scs.common import atomic_json, manifest, read_json
from scs.local_lab import LocalLab
from scs.sdk import ApiError, Client


class ReopenTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="scs-version-")
        self.addCleanup(temp.cleanup)
        self.lab = LocalLab(Path(temp.name) / "lab")
        self.client, self.core = self.lab.client, self.lab.core
        # Stop at queue admission. No solver process or window is launched here.
        for patch in (mock.patch("scs.window_stream.desktop_available", return_value=True),
                      mock.patch("scs.forecast.Allocation.reason", return_value="interactive_session_limit")):
            patch.start()
            self.addCleanup(patch.stop)
        self.addCleanup(self.lab.close)
        self.editor = self.client.submit(self.lab.project / "input" / "model", software="model-editor",
                                         mode="interactive", params={"tag": "original"}, resources={"scratch_mb": 8})
        self.old = self.snapshot(2, 10)
        self.new = self.snapshot(3, 20)
        self.editor.cancel()

    def snapshot(self, length, stamp):
        # Seed only the immutable save side. Fetch, digest verification and ACK use the API.
        revision_id, request = str(uuid.uuid4()), str(uuid.uuid4())
        with self.core.lock:
            job = self.core.jobs[self.editor.id]
            folder = self.core.sessions.revision_directory(job, revision_id)
            atomic_json(folder / "model.json", {"length": length, "source": 1.0, "points": 51})
            files = manifest(folder)
            job.setdefault("revisions", {})[revision_id] = {
                "id": revision_id, "request_id": request, "session_id": self.editor.id,
                "manifest": files, "manifest_sha256": hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest(),
                "created": stamp, "local_synced": False, "save_source": "example_api"}
            self.core.save(job)
        return self.editor.save_model(self.lab.project / "models", request_id=request)

    def test_reopen_after_expiry_with_version_selection_and_idempotent_upload(self):
        with self.core.lock:
            self.core.jobs[self.editor.id]["finished"] = time.time() - 5000
            self.core.tick()
        self.assertEqual(self.editor.status()["state"], "expired")
        self.assertFalse((self.core.root / "jobs" / self.editor.id).exists())
        with mock.patch.object(self.client, "request", side_effect=ApiError("connection_unavailable", 503)):
            with self.assertRaisesRegex(ApiError, "connection_unavailable"):
                self.client.resume_save(self.old["request_id"])
        with self.assertRaisesRegex(ApiError, "local_idempotency_conflict"):
            self.editor.save_model(self.lab.project / "elsewhere", request_id=self.old["request_id"])
        self.assertEqual(self.client.resume_save(self.old["request_id"])["id"], self.old["id"])
        job_id = str(uuid.uuid4())
        reopened = self.editor.reopen_model(self.old["id"], job_id=job_id)
        # Test after a real dispatch pass, independent of the background tick's timing.
        with self.core.lock:
            self.core.tick()
            self.assertEqual(self.core.jobs[job_id]["reason"], "interactive_session_limit")
        self.assertEqual(reopened.status()["state"], "queued")
        self.assertEqual(reopened.status()["reopened_from"]["revision_id"], self.old["id"])
        self.assertEqual(self.editor.reopen_model(self.old["id"], job_id=job_id).id, reopened.id)
        self.assertEqual(self.client.resume(job_id).id, reopened.id)
        self.assertEqual(self.core.jobs[reopened.id]["params"]["tag"], "original")
        self.assertEqual(read_json(self.core.root / "jobs" / reopened.id / "input" / "model.json")["length"], 2)
        latest = self.editor.reopen_model()
        self.assertEqual(latest.status()["reopened_from"]["revision_id"], self.new["id"])
        self.assertEqual(read_json(self.core.root / "jobs" / latest.id / "input" / "model.json")["length"], 3)
        self.assertEqual(len(self.client.queue()), 3)

    def test_solve_uses_exact_snapshot_and_rechecks_quota(self):
        solve = self.client.submit(Path(self.old["local_dir"]), software="model-solve", resources={"scratch_mb": 8})
        with self.core.lock:
            self.core.jobs[solve.id]["source_revision"] = {
                "session_id": self.editor.id, "revision_id": self.old["id"], "manifest_sha256": self.old["manifest_sha256"]}
        with self.assertRaisesRegex(ApiError, "revision_source_mismatch"):
            solve.reopen_model(self.new["id"])
        with self.assertRaisesRegex(ApiError, "request_exceeds_capacity_cpu"):
            solve.reopen_model(resources={"cpu": 2000})
        self.lab.admin.update_policy({"users": {"demo": {"scratch_mb": 16}}})
        with self.assertRaisesRegex(ApiError, "user_scratch_quota"):
            solve.reopen_model()
        self.lab.admin.update_policy({"users": {"demo": {"scratch_mb": 32}}})
        again = solve.reopen_model()
        self.assertEqual(again.status()["software"], "model-editor")
        self.assertEqual(again.status()["reopened_from"]["revision_id"], self.old["id"])
        self.assertEqual(again.status()["licenses"], {"demo": 1})

    def test_deny_changed_files_missing_receipt_and_forged_parent(self):
        other = Client(self.client.url, self.client.token, self.lab.base / "new-device")
        with self.assertRaisesRegex(ApiError, "local_revision_unavailable"):
            other.job(self.editor.id).reopen_model()
        receipt = self.client.state / "saves" / (self.old["request_id"] + ".json")
        damaged = read_json(receipt)
        del damaged["revision"]["manifest"]
        atomic_json(receipt, damaged)
        with self.assertRaisesRegex(ApiError, "local_revision_unavailable"):
            self.editor.reopen_model(self.old["id"])
        directory = Path(self.new["local_dir"])
        atomic_json(directory / "additional.json", {"unexpected": True})
        with self.assertRaisesRegex(ApiError, "local_revision_changed"):
            self.editor.reopen_model()
        body = {"id": str(uuid.uuid4()), "client": "Sample", "project": "Fixture", "name": "Unbound",
                "software": "model-editor", "mode": "interactive", "version": "demo-1",
                "reopened_from": {"session_id": self.editor.id, "revision_id": self.new["id"]},
                "inputs": self.old["manifest"]}
        with self.assertRaisesRegex(ApiError, "revision_source_mismatch"):
            self.client.request("POST", "/v1/jobs", body)
        with self.assertRaisesRegex(ApiError, "revision_not_found"):
            self.lab.admin.request("POST", "/v1/jobs", body)
        self.assertEqual(len(self.client.queue()), 1)

    def test_hidden_picker_and_tracking_inherit_original_project(self):
        try:
            import tkinter as tk
            from tkinter import ttk
            from scs.gui import Window
        except ImportError:
            self.skipTest("Tcl/Tk not installed")
        try:
            root = tk.Tk()
        except tk.TclError:
            self.skipTest("No local display")
        root.withdraw()
        ui = Window(root, settings=self.lab.base / "preferences.json")
        self.addCleanup(ui.close)
        ui.client = self.client

        def render():
            ui.render(dict(jobs=self.client.queue(), resources=self.client.resources(), catalog=self.client.catalog()))

        def widgets(node):
            for widget in node.winfo_children():
                yield widget
                yield from widgets(widget)

        render()
        ui.destinations.set(self.editor.id, project=str(self.lab.project), result=str(self.lab.project / "result"),
                            quota=120, auto=True)
        ui.table.selection_set(self.editor.id)
        ui.selected_detail()
        self.assertTrue(ui.edit_again.instate(["!disabled"]))
        # Exercise the actual picker before the first draw. No visible windows or input grabs.
        with mock.patch.object(tk.Toplevel, "grab_set"):
            ui.edit_again.invoke()
        dialog = next(w for w in root.winfo_children() if isinstance(w, tk.Toplevel))
        dialog.withdraw()
        table = next(w for w in widgets(dialog) if isinstance(w, ttk.Treeview))
        self.assertEqual(table.get_children(), (self.new["id"], self.old["id"]))
        self.assertEqual(table.selection(), (self.new["id"],))
        table.selection_set(self.old["id"])
        next(w for w in widgets(dialog) if isinstance(w, ttk.Button) and w["text"] == "新建编辑任务").invoke()
        deadline = time.monotonic() + 8
        while "submit" in ui.busy and time.monotonic() < deadline:
            root.update()
            time.sleep(0.02)
        render()
        job = ui.selected()
        self.assertNotEqual(job["id"], self.editor.id, ui.notice.get())
        self.assertEqual(job["id"], ui.open_when_ready)
        self.assertEqual(job["reopened_from"]["revision_id"], self.old["id"])
        self.assertEqual(ui.destinations.items[job["id"]], ui.destinations.items[self.editor.id])
