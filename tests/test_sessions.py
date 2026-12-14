import copy
import hashlib
import json
import os
import tempfile
import threading
import time
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from scs.common import atomic_json, read_json
from scs.config import initialize
from scs.core import Core
from scs.sdk import ApiError, Client
from scs.server import Server
from scs.window_stream import desktop_available


@unittest.skipUnless(os.name == "nt" and desktop_available(), "requires an unlocked Windows user desktop")
class SessionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="scs-session-test-")
        self.base = Path(self.temp.name)
        self.state = self.base / "controller"
        self.state.mkdir()
        initialize(self.state)
        self.core = Core(self.state)
        self.server = Server(("localhost", 0), self.core)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        url = f"http://localhost:{self.server.server_port}"
        self.client = Client(url, read_json(self.state / "client.json")["token"], self.base / "client")
        self.admin = Client(url, read_json(self.state / "admin.json")["token"], self.base / "admin")
        self.source = self.base / "input"
        self.source.mkdir()
        atomic_json(self.source / "model.json", {"length": 2.0, "source": 1.0, "points": 51})

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.core.close()
        self.thread.join(5)
        self.temp.cleanup()

    def editor(self):
        job = self.client.submit(self.source, software="model-editor", mode="interactive")
        descriptor = job.wait_ui(timeout=15)
        return job, descriptor

    def test_live_owned_pixels_save_local_revision_and_licensed_requeue(self):
        self.admin.request("POST", "/v1/admin/policy", {"licenses": {"demo": 1}})
        job, descriptor = self.editor()
        self.assertEqual(descriptor["transport"], "owned-window-stream")
        png = job.ui_frame()
        self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertGreater(len(png), 1000)
        self.assertEqual(self.client.resources()["licenses"]["demo"]["reserved"], 1)
        limit = self.core.processes[job.id][1].cpu_limit()
        self.assertEqual(limit["control_flags"] & 0x5, 0x5)
        self.assertGreater(limit["rate_per_10000"], 0)
        self.assertLessEqual(limit["rate_per_10000"], 10000)
        # Coordinates belong to the fixed original example editor's input field,
        # not another app. Events travel through the same public API as the viewer.
        job.ui_input({"kind": "pointer", "x": 180, "y": 121, "action": "click"})
        job.ui_input({"kind": "key", "key": "Home"})
        for _ in range(3):
            job.ui_input({"kind": "key", "key": "Delete"})
        job.ui_input({"kind": "text", "text": "3.0"})
        save_id = str(uuid.uuid4())
        revision = job.save_model(self.base / "models", request_id=save_id)
        self.assertTrue(revision["local_synced"])
        self.assertEqual(read_json(Path(revision["local_dir"]) / "model.json")["length"], 3)
        repeated = job.save_model(self.base / "models", request_id=save_id)
        self.assertEqual(repeated["id"], revision["id"])
        self.assertEqual(self.client.resume_save(save_id)["id"], revision["id"])
        solve_id = str(uuid.uuid4())
        solve = job.solve_revision(revision["id"], job_id=solve_id)
        self.assertEqual(job.status()["state"], "completed")
        self.assertEqual(solve.wait(10)["state"], "returning")
        result = read_json(solve.results(self.base / "result") / "result.json")
        self.assertAlmostEqual(result["center_grid_value"], 1.125, places=10)
        self.assertEqual(solve.status()["source_revision"]["revision_id"], revision["id"])
        self.assertEqual(job.solve_revision(revision["id"], job_id=solve_id).id, solve_id)
        self.assertEqual(self.client.resume_solve(solve_id).id, solve_id)
        self.assertEqual(self.client.resources()["licenses"]["demo"]["reserved"], 0)
        reopened = solve.reopen_model()
        reopened.wait_ui(timeout=15)
        self.assertEqual(self.client.resources()["licenses"]["demo"]["reserved"], 1)
        copy = reopened.save_model(self.base / "models")
        self.assertEqual(read_json(Path(copy["local_dir"]) / "model.json")["length"], 3)
        self.assertNotEqual(copy["id"], revision["id"])
        reopened.cancel()
        self.assertEqual(self.client.resources()["licenses"]["demo"]["reserved"], 0)

    def test_foreign_window_control_device_and_unsynced_revision_are_rejected(self):
        job, descriptor = self.editor()
        other_device = Client(self.client.url, self.client.token, self.base / "other-device")
        foreign = other_device.job(job.id)
        self.assertFalse(foreign.open_ui()["can_control"])
        with self.assertRaisesRegex(ApiError, "control_owned_by_another_device"):
            foreign.ui_input({"kind": "text", "text": "2"})
        with self.assertRaisesRegex(ApiError, "window_not_owned_by_session"):
            job.ui_input({"kind": "pointer", "window": 1, "x": 0, "y": 0})
        revision = self.client.request("POST", f"/v1/jobs/{job.id}/revisions", {"request_id": str(uuid.uuid4())})
        with self.assertRaisesRegex(ApiError, "revision_not_synced"):
            job.solve_revision(revision["id"])
        self.assertTrue(foreign.open_ui(take_control=True)["can_control"])
        with self.assertRaisesRegex(ApiError, "control_owned_by_another_device"):
            job.ui_input({"kind": "text", "text": "2"})

    def test_requeue_admission_failure_leaves_editor_alive_and_revision_immutable(self):
        job, _ = self.editor()
        revision = job.save_model(self.base / "models")
        with self.assertRaisesRegex(ApiError, "request_exceeds_capacity_cpu"):
            job.solve_revision(revision["id"], resources={"cpu": 999})
        self.assertEqual(job.status()["state"], "running")
        saved = self.core.sessions.revision_directory(self.core.jobs[job.id], revision["id"]) / "model.json"
        saved.write_text("{}")
        with self.assertRaisesRegex(ApiError, "revision_integrity_failed"):
            job.solve_revision(revision["id"])
        self.assertEqual(job.status()["state"], "running")

    def test_interactive_session_slot_waiting_and_cleanup(self):
        self.admin.request("POST", "/v1/admin/policy", {"policy": {"max_interactive_sessions": 1}})
        first, _ = self.editor()
        second = self.client.submit(self.source, software="model-editor", mode="interactive")
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and second.status()["reason"] != "interactive_session_limit":
            time.sleep(0.05)
        self.assertEqual(second.status()["reason"], "interactive_session_limit")
        first.cancel()
        second.wait_ui(15)
        self.assertEqual(self.client.resources()["interactive_sessions"]["reserved"], 1)
        second.cancel()
        self.assertEqual(self.client.resources()["interactive_sessions"]["reserved"], 0)

    def test_client_viewer_flushes_real_edits_before_save_and_queue(self):
        import tkinter as tk
        from scs.viewer import SessionViewer
        job, descriptor = self.editor()
        root = tk.Tk()
        root.withdraw()
        viewer = None
        try:
            viewer = SessionViewer(root, job, descriptor, self.base / "models")
            deadline = time.monotonic() + 8
            while viewer.photo is None and time.monotonic() < deadline:
                root.update()
                time.sleep(0.03)
            self.assertIsNotNone(viewer.photo)
            self.assertEqual(viewer.photo.width(), 640)
            viewer.pointer(SimpleNamespace(x=180, y=121), "down")
            viewer.pointer(SimpleNamespace(x=180, y=121), "up")
            viewer.key(SimpleNamespace(keysym="Home", char=""))
            for _ in range(3):
                viewer.key(SimpleNamespace(keysym="Delete", char=""))
            for character in "4.0":
                viewer.key(SimpleNamespace(keysym=character, char=character))
            viewer.save(True)  # Intentionally immediately after typing: input barrier must flush.
            deadline = time.monotonic() + 12
            child = None
            while time.monotonic() < deadline:
                root.update()
                with self.core.lock:
                    child = next((j for j in self.core.jobs.values() if j.get("source_revision", {}).get("session_id") == job.id), None)
                if child and child["state"] == "returning":
                    break
                time.sleep(0.03)
            self.assertIsNotNone(child, viewer.status.get())
            self.assertEqual(child["state"], "returning")
            result = read_json(self.client.job(child["id"]).results(self.base / "results") / "result.json")
            self.assertEqual(result["model"]["length"], 4.0)
            self.assertAlmostEqual(result["center_grid_value"], 2.0, places=10)
        finally:
            if viewer:
                viewer.close()
            root.destroy()

    def test_external_launcher_descendant_and_manual_save_contract(self):
        import sys
        with self.core.lock:
            self.core.config["adapters"]["comsol"].update(enabled=True, interactive=True, version="fixture-only")
            self.core.config["licenses"]["comsol"] = 1
        # Original fixture code stored only in private temporary input. It is
        # intentionally NOT a COMSOL model and proves only launcher lifecycle.
        child_code = "import tkinter as t;r=t.Tk();r.title('External adapter fixture');r.geometry('320x180');t.Label(r,text='Original lifecycle test fixture').pack();r.mainloop()"
        (self.source / "model.mph").write_text("import subprocess,sys\nsubprocess.Popen([sys.executable,'-c'," + repr(child_code) + "])\n", encoding="utf-8")
        with mock.patch.dict(os.environ, {"SCS_COMSOL_EXE": sys.executable, "SCS_COMSOL_GUI_EXE": sys.executable}):
            job = self.client.submit(self.source, software="comsol", version="fixture-only", mode="interactive")
            descriptor = job.wait_ui(15)
            self.assertEqual(descriptor["save_mode"], "manual")
            time.sleep(0.3)
            self.assertEqual(job.status()["state"], "running")
            with self.assertRaisesRegex(ApiError, "save_in_real_gui_and_confirm_required"):
                job.save_model(self.base / "models")
            saved = job.save_model(self.base / "models", confirm_saved_on_disk=True)
            self.assertEqual(saved["save_source"], "user_confirmed_disk_snapshot")
            self.assertTrue(job.ui_frame().startswith(b"\x89PNG"))
            job.cancel()
