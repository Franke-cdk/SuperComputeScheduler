"""Isolated CPU runs and a hidden Tk confirmation dialog. No framework installation."""
import csv
import shutil
import tempfile
import time
import unittest
import uuid
from pathlib import Path
from unittest import mock

from scs.common import atomic_json, read_json
from scs.local_lab import LocalLab
from scs.sdk import ApiError, Client


class ContinueTrainingTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="scs-continue-")
        self.addCleanup(temp.cleanup)
        self.lab = LocalLab(Path(temp.name) / "lab")
        self.addCleanup(lambda: self.lab.close())
        self.client = self.lab.client
        self.source = self.lab.project / "input" / "neural"
        self.out = self.lab.project / "result"

    def train(self, epochs=100, **params):
        job = self.client.submit(self.source, software="neural-demo", params=dict(params, epochs=epochs),
                                 name="XOR", resources={"scratch_mb": 16})
        self.assertEqual(job.wait(15)["state"], "returning")
        return job, job.results(self.out)

    def expire(self, job):
        with self.lab.core.lock:
            self.lab.core.jobs[job.id]["finished"] = time.time() - 5000
            self.lab.core.tick()
        self.assertEqual(job.status()["state"], "expired")
        self.assertEqual(job.status()["outputs"], [])

    def test_expired_checkpoint_chain_matches_uninterrupted_and_uses_only_named_files(self):
        settings = dict(learning_rate=0.75, checkpoint_every=125)
        first, original = self.train(1000, **settings)
        untouched = (original / "checkpoint.json").read_bytes()
        self.expire(first)
        self.assertEqual(first.status()["training_checkpoint"]["epoch"], 1000)
        atomic_json(self.source / "unused.json", {"extra": 1})
        atomic_json(self.source / "checkpoint.json", {"ignored": True})
        atomic_json(original / "not-an-input.json", {"ignored": True})
        identifier = str(uuid.uuid4())
        second = first.continue_training(original, additional_epochs=500, job_id=identifier)
        self.assertEqual(first.continue_training(original, additional_epochs=500, job_id=identifier).id, second.id)
        self.assertEqual(self.client.resume(identifier).id, second.id)
        self.assertEqual(len(self.client.queue()), 2)
        state = second.wait(15)
        self.assertEqual(state["state"], "returning")
        self.assertEqual(state["continued_from"], {"job_id": first.id, "epoch": 1000, "target_epoch": 1500})
        self.assertEqual(state["progress"]["learning_rate"], settings["learning_rate"])
        self.assertEqual({f["path"] for f in state["inputs"]}, {"checkpoint.json", "dataset.json"})
        self.assertEqual(state["resources"], first.status()["resources"])
        middle = second.results(self.out)
        with (middle / "metrics.csv").open(encoding="utf-8") as stream:
            self.assertEqual([int(r["epoch"]) for r in csv.DictReader(stream)], [1000, 1125, 1250, 1375, 1500])
        third = second.continue_training(middle, additional_epochs=500)
        self.assertEqual(third.wait(15)["state"], "returning")
        self.assertEqual(third.status()["name"], "XOR / 2000 轮")
        last = third.results(self.out)
        _, full = self.train(2000, **settings)
        for filename in ("checkpoint.json", "model.json", "predictions.json"):
            self.assertEqual(read_json(last / filename), read_json(full / filename))
        self.assertEqual((original / "checkpoint.json").read_bytes(), untouched)

    def test_changes_rejected_before_submission_and_relocation_supported(self):
        first, result = self.train()
        for invalid in (0, -1, 99901, True, "2", 0.5):
            with self.assertRaisesRegex(ApiError, "invalid_additional_epochs"):
                first.continue_training(result, additional_epochs=invalid)
        checkpoint = result / "checkpoint.json"
        backup = checkpoint.read_bytes()
        checkpoint.write_bytes(backup.replace(b"100", b"200", 1))
        with self.assertRaisesRegex(ApiError, "local_checkpoint_changed"):
            first.continue_training(result, additional_epochs=10)
        checkpoint.write_bytes(backup)
        relocated = self.lab.project / "copy"
        relocated.mkdir()
        shutil.copyfile(self.source / "dataset.json", relocated / "dataset.json")
        atomic_json(self.source / "dataset.json", {"x": [[1, 1]], "y": [1]})
        with self.assertRaisesRegex(ApiError, "local_dataset_changed"):
            first.continue_training(result, additional_epochs=10)
        self.assertEqual(len(self.client.queue()), 1)
        other = Client(self.client.url, self.client.token, self.lab.base / "other-device")
        with self.assertRaisesRegex(ApiError, "local_dataset_changed"):
            other.job(first.id).continue_training(result, additional_epochs=10)
        next_job = other.job(first.id).continue_training(result, additional_epochs=10, dataset_dir=relocated)
        self.assertEqual(next_job.wait(15)["training_checkpoint"]["epoch"], 110)

    def test_restart_indexes_retained_legacy_outputs_and_preserves_expired_metadata(self):
        old, original = self.train(50)
        expired, offline = self.train(35)
        self.expire(expired)
        with self.lab.core.lock:
            job = self.lab.core.jobs[old.id]
            del job["training_checkpoint"]
            self.lab.core.save(job)
        base = self.lab.base
        self.lab.close()
        self.lab = LocalLab(base)
        for source, folder, epoch in ((old, original, 50), (expired, offline, 35)):
            parent = self.lab.client.job(source.id)
            self.assertEqual(parent.status()["training_checkpoint"]["epoch"], epoch)
            resumed = parent.continue_training(folder, additional_epochs=2)
            self.assertEqual(resumed.wait(15)["training_checkpoint"]["epoch"], epoch + 2)

    def test_server_enforces_source_ownership_manifest_and_quota(self):
        parent, result = self.train()
        state = parent.status()
        body = {k: state[k] for k in ("client", "project", "name", "software", "mode", "version", "resources")}
        body.update(id=str(uuid.uuid4()), continued_from={"job_id": parent.id, "additional_epochs": 3},
                    inputs=[state["training_checkpoint"]["file"], *state["inputs"]])
        with self.assertRaisesRegex(ApiError, "training_checkpoint_unavailable"):
            self.lab.admin.request("POST", "/v1/jobs", body)
        with self.assertRaisesRegex(ApiError, "invalid_training_source"):
            self.client.request("POST", "/v1/jobs", dict(body, params={"learning_rate": 2}))
        with self.assertRaisesRegex(ApiError, "invalid_additional_epochs"):
            self.client.request("POST", "/v1/jobs", dict(body, continued_from={"job_id": parent.id, "additional_epochs": 100000}))
        body["inputs"][0]["sha256"] = "0" * 64
        with self.assertRaisesRegex(ApiError, "training_source_mismatch"):
            self.client.request("POST", "/v1/jobs", body)
        self.lab.admin.update_policy({"users": {"demo": {"scratch_mb": 16}}})
        with self.assertRaisesRegex(ApiError, "user_scratch_quota"):
            parent.continue_training(result, additional_epochs=1)
        self.assertEqual(len(self.client.queue()), 1)

    def test_builtin_dataset_and_resume_after_dropped_upload(self):
        empty = self.lab.project / "empty"
        empty.mkdir()
        first = self.client.submit(empty, software="neural-demo", params={"epochs": 5})
        self.assertEqual(first.wait(15)["state"], "returning")
        result = first.results(self.out)
        original = self.client.request
        identifier = str(uuid.uuid4())

        def offline(method, *args, **kwargs):
            if method == "PUT":
                raise ApiError("connection_unavailable", 503)
            return original(method, *args, **kwargs)

        with mock.patch.object(self.client, "request", side_effect=offline), mock.patch("scs.sdk.time"):
            with self.assertRaisesRegex(ApiError, "connection_unavailable"):
                first.continue_training(result, additional_epochs=10, job_id=identifier)
        self.assertEqual(self.client.job(identifier).status()["state"], "uploading")
        atomic_json(result / "dataset.json", {"ignored": True})
        resumed = self.client.resume(identifier)
        state = resumed.wait(15)
        self.assertEqual([f["path"] for f in state["inputs"]], ["checkpoint.json"])
        self.assertEqual(state["training_checkpoint"]["epoch"], 15)
        self.assertEqual(len(self.client.queue()), 2)

    def test_cancel_then_continue_from_the_actual_saved_epoch(self):
        sample = read_json(self.source / "dataset.json")
        atomic_json(self.source / "dataset.json", {k: values * 32 for k, values in sample.items()})
        parent = self.client.submit(self.source, software="neural-demo", params={"epochs": 100000, "checkpoint_every": 20})
        end = time.monotonic() + 10
        while time.monotonic() < end and parent.status().get("progress", {}).get("epoch", 0) < 1:
            time.sleep(0.04)
        state = parent.cancel()
        self.assertEqual(state["state"], "canceled")
        result = parent.results(self.out)
        saved = read_json(result / "checkpoint.json")["epoch"]
        self.assertGreater(saved, 0)
        self.assertEqual(saved, state["training_checkpoint"]["epoch"])
        resumed = parent.continue_training(result, additional_epochs=5)
        self.assertEqual(resumed.wait(15)["training_checkpoint"]["epoch"], saved + 5)

    def test_hidden_dialog_live_target_and_automatic_retrieval(self):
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
        errors = []
        root.report_callback_exception = lambda _, e, tb: errors.append(e)
        ui = Window(root, client=self.client, settings=self.lab.base / "prefs.json", presets=self.lab.presets())
        self.addCleanup(ui.close)

        def until(condition):
            end = time.monotonic() + 15
            while time.monotonic() < end:
                root.update()
                if errors:
                    raise errors[0]
                if condition():
                    return
                time.sleep(0.04)
            self.fail(ui.notice.get())

        def widgets(node):
            for item in node.winfo_children():
                yield item
                yield from widgets(item)

        until(lambda: ui.catalog)
        ui.quick_buttons[1].invoke()
        until(lambda: ui.selected() and ui.destinations.folder(ui.selected()["id"]))
        first = ui.selected()["id"]
        ui.fields["name"].set("unsent")
        ui.fields["result_dir"].set(str(self.lab.project / "other"))
        self.assertEqual(ui.edit_again["text"], "继续训练…")
        with mock.patch.object(tk.Toplevel, "grab_set"):
            ui.edit_again.invoke()
        dialog = next(w for w in root.winfo_children() if isinstance(w, tk.Toplevel))
        dialog.withdraw()
        controls = list(widgets(dialog))
        field = next(w for w in controls if isinstance(w, ttk.Entry))
        submit = next(w for w in controls if isinstance(w, ttk.Button) and w["text"] == "提交续训")
        self.assertEqual(field.get(), "1000")
        self.assertTrue(any("目标 3,000 轮" in w["text"] for w in controls if isinstance(w, ttk.Label)))
        field.delete(0, "end")
        field.insert(0, "98001")
        self.assertTrue(submit.instate(["disabled"]))
        field.delete(0, "end")
        field.insert(0, "1000")
        submit.invoke()
        until(lambda: ui.selected() and ui.selected()["id"] != first and ui.destinations.folder(ui.selected()["id"]))
        second = ui.selected()
        self.assertEqual(second["continued_from"]["job_id"], first)
        self.assertEqual(second["training_checkpoint"]["epoch"], 3000)
        self.assertIn("续训 2000 → 3000", ui.detail_title["text"])
        self.assertEqual(ui.fields["name"].get(), "unsent")
        self.assertEqual(ui.destinations.folder(second["id"]).parent, self.out)
        before, after = (read_json(ui.destinations.folder(key) / "predictions.json") for key in (first, second["id"]))
        self.assertLess(after["loss"], before["loss"])
        self.assertTrue(ui.destinations.items[second["id"]]["auto"])
