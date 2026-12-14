"""Disposable loopback controllers and hidden Tk controls only."""
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from scs.common import MIB, manifest
from scs.local_lab import LocalLab
from scs.sdk import ApiError


class PreflightTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="scs-preflight-")
        self.addCleanup(temp.cleanup)
        self.lab = LocalLab(Path(temp.name) / "lab")
        self.addCleanup(self.lab.close)
        self.client = self.lab.client
        self.source = self.lab.project / "input" / "python"

    def empty(self):
        self.assertEqual(self.client.queue(), [])
        self.assertEqual(self.lab.core.events("admin", 0), [])
        self.assertEqual(self.client.pending_operations(), [])
        self.assertFalse((self.client.state / "jobs").exists())
        self.assertFalse(any((self.lab.core.root / "jobs").glob("*")))
        self.assertFalse(any(self.client.resources()["reserved"].values()))

    def test_only_summary_on_wire_no_hashing_or_reservation(self):
        with mock.patch("scs.preflight.digest", side_effect=AssertionError), \
                mock.patch.object(self.client, "request", wraps=self.client.request) as send:
            report = self.client.preflight(self.source, client="Example", name="Example task",
                                           project="Lesson", params={"key": "sample"})
        expected = {"software": "mock", "version": "demo-1", "mode": "batch", "resources": {},
                    "toolboxes": [], "estimated_seconds": 10, "file_count": 1,
                    "input_bytes": (self.source / "numbers.json").stat().st_size}
        send.assert_called_once_with("POST", "/v1/preflight", expected)
        self.assertEqual((report["state"], report["reason"]), ("ready", None))
        self.assertEqual(report["minimum_scratch_mb"], 1)
        self.assertEqual(report["free"]["scratch_mb"], 512)
        self.assertEqual(report["user_scratch_free_mb"], 384)
        self.assertEqual(report["licenses"], {"demo": {"requested": 1, "free": 1}})
        self.assertEqual(report["free_slots"], 1)
        for text in ("numbers.json", "Example", "Lesson", "sample", "admin"):
            self.assertNotIn(text, json.dumps(report))
        self.empty()

    def test_boundary_rounding_file_count_and_quota(self):
        folder = self.lab.project / "boundary"
        folder.mkdir()
        payload = folder / "input.dat"
        payload.write_bytes(b"x" * (MIB // 2))
        options = {"resources": {"scratch_mb": 1}}
        self.assertEqual(self.client.preflight(folder, **options)["state"], "ready")
        with payload.open("ab") as stream:
            stream.write(b"x")
        report = self.client.preflight(folder, **options)
        self.assertEqual(report["state"], "blocked")
        self.assertEqual(report["reason"], "inputs_exceed_half_scratch_budget")
        self.assertEqual(report["minimum_scratch_mb"], 2)
        self.assertEqual(self.client.preflight(folder, resources={"scratch_mb": 2})["state"], "ready")
        self.assertEqual(self.client.preflight(folder, resources={"scratch_mb": 385})["reason"], "user_scratch_quota")
        self.lab.admin.update_policy({"policy": {"max_files": 1}})
        (folder / "extra").touch()
        self.assertEqual(self.client.preflight(folder)["reason"], "input_file_count_exceeded")
        self.empty()

    def test_adapter_resources_and_toolbox_budget(self):
        for options, reason in [
            ({"software": "disabled"}, "adapter_disabled"),
            ({"version": "unsupported"}, "exact_version_required"),
            ({"toolboxes": ["sample"]}, "toolbox_not_declared"),
            ({"software": "model-editor"}, "adapter_requires_interactive_mode"),
            ({"resources": {"cpu": 3}}, "request_exceeds_capacity_cpu"),
            ({"resources": {"ram_mb": 16}}, "ram_minimum_64_mb"),
            ({"resources": {"gpu": 1, "vram_mb": 1}}, "request_exceeds_capacity_gpu"),
        ]:
            with self.subTest(reason=reason):
                report = self.client.preflight(self.source, **options)
                self.assertEqual((report["state"], report["reason"]), ("blocked", reason))
        with self.lab.core.lock:
            self.lab.core.config["adapters"]["mock"].update(
                toolboxes=["sample"], toolbox_licenses={"sample": "demo"})
        report = self.client.preflight(self.source, toolboxes=["sample"])
        self.assertEqual(report["reason"], "license_capacity_unavailable_demo")
        self.assertEqual(report["licenses"]["demo"]["requested"], 2)
        self.empty()

    def test_interactive_preview_checks_desktop_and_full_toolbox_budget_without_launch(self):
        options = {"software": "model-editor", "mode": "interactive"}
        with mock.patch("scs.window_stream.desktop_available", return_value=False):
            report = self.client.preflight(self.source, **options)
            self.assertEqual(report["reason"], "interactive_desktop_unavailable")
        with self.lab.core.lock:
            adapter = self.lab.core.config["adapters"]["model-editor"]
            adapter.update(toolboxes=["sample"], toolbox_licenses={"sample": "demo"})
        with mock.patch("scs.window_stream.desktop_available", return_value=True):
            report = self.client.preflight(self.source, **options)
            self.assertEqual(report["licenses"]["demo"]["requested"], 2)
            self.assertEqual(report["reason"], "license_capacity_unavailable_demo")
        self.empty()

    def test_running_job_shows_waiting_and_release_changes_snapshot(self):
        job = self.lab.admin.submit(self.source, params={"sleep_seconds": 8})
        end = time.monotonic() + 5
        while job.status()["state"] != "running":
            self.assertLess(time.monotonic(), end)
            time.sleep(0.03)
        report = self.client.preflight(self.source)
        self.assertEqual((report["state"], report["reason"]), ("waiting", "waiting_license_demo"))
        self.assertEqual(report["licenses"]["demo"]["free"], 0)
        self.assertEqual(self.client.preflight(self.source, resources={"cpu": 2})["reason"], "waiting_cpu")
        self.assertEqual(self.lab.admin.preflight(self.source)["reason"], "user_concurrency_limit")
        self.assertEqual([(j["id"], j["mine"]) for j in self.client.queue()], [(job.id, False)])
        job.cancel()
        self.assertEqual(self.client.preflight(self.source)["state"], "ready")
        self.assertEqual(len(self.lab.admin.queue()), 1)

    def test_policy_is_rechecked_on_submit(self):
        options = {"software": "neural-demo", "resources": {"cpu": 2}, "estimated_seconds": 601}
        report = self.client.preflight(self.source, **options)
        self.assertEqual(report["state"], "ready")
        self.assertEqual(report["max_job_seconds"], 600)
        self.lab.admin.update_policy({"capacity": {"cpu": 1}})
        with self.assertRaisesRegex(ApiError, "request_exceeds_capacity_cpu"):
            self.client.submit(self.source, **options)
        self.assertFalse(self.lab.core.jobs)

    def test_local_invalid_or_changed_draft_never_sent(self):
        reference = manifest(self.source)
        self.assertEqual(self.client.preflight(self.source, expected_inputs=reference)["state"], "ready")
        (self.source / "numbers.json").write_bytes(b"a" * reference[0]["size"])
        with mock.patch.object(self.client, "request") as send:
            for options, reason in [
                ({"expected_inputs": reference}, "draft_inputs_changed"),
                ({"params": {"value": float("nan")}}, "invalid_params"),
                ({"name": "a" * 101}, "invalid_name"),
                ({"resources": {"cpu": "text"}}, "invalid_resources"),
                ({"resources": {"other": 1}}, "invalid_resources"),
                ({"toolboxes": ["a" * (128 * 1024)]}, "request_too_large"),
            ]:
                with self.subTest(reason=reason), self.assertRaisesRegex(ApiError, reason):
                    self.client.preflight(self.source, **options)
            send.assert_not_called()
        self.empty()

    def test_endpoint_rejects_extra_keys_and_inconsistent_totals_and_handles_old_servers(self):
        data = {"software": "mock", "version": "demo-1", "mode": "batch", "resources": {},
                "toolboxes": [], "estimated_seconds": 5, "file_count": 0, "input_bytes": 0}
        for patch in ({"name": "Example"}, {"owner": "admin"}, {"params": {}}, {"inputs": []},
                      {"file_count": True}, {"input_bytes": 1}, {"resources": {"cpu": []}}):
            with self.subTest(patch=patch), self.assertRaises(ApiError):
                self.client.request("POST", "/v1/preflight", dict(data, **patch))
        with mock.patch.object(self.client, "request", side_effect=ApiError("route_not_found", 404)):
            with self.assertRaisesRegex(ApiError, "preflight_server_unsupported"):
                self.client.preflight(self.source)
        self.empty()

    def connect(self):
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
        self.ui = ui = Window(root, client=self.client, settings=self.lab.base / "prefs.json",
                              presets=self.lab.presets())
        self.addCleanup(ui.close)
        self.until(lambda: ui.catalog)
        ui.tabs.select(ui.form)
        ui.apply_preset(self.lab.presets()["Python 计算"])
        return ui

    def until(self, condition):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            self.ui.root.update()
            if self.errors:
                raise self.errors[0]
            if condition():
                return
            time.sleep(0.03)
        self.fail("check timed out")

    def test_hidden_form_minimum_only_updates_form_and_second_check_succeeds(self):
        ui = self.connect()
        import tkinter as tk
        from tkinter import ttk

        class Hidden(tk.Toplevel):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self.withdraw()

            def grab_set(self):
                pass

        def widgets(parent):
            for widget in parent.winfo_children():
                yield widget
                yield from widgets(widget)

        (self.source / "extra.dat").write_bytes(b"x" * (MIB // 2))
        ui.fields["scratch_mb"].set("1")
        ui.fields["result_dir"].set(str(self.lab.project / "other-results"))
        before = ui.form_snapshot()
        with mock.patch.object(tk, "Toplevel", Hidden):
            ui.precheck.invoke()
            self.assertTrue(ui.submit_button.instate(["disabled"]))
            self.until(lambda: "submit" not in ui.busy)
            top = next(w for w in ui.root.winfo_children() if isinstance(w, Hidden))
            self.assertEqual(top.state(), "withdrawn")
            button = next(w for w in widgets(top) if isinstance(w, ttk.Button) and "填入最低" in w["text"])
            button.invoke()
            self.assertEqual(ui.form_snapshot(), dict(before, scratch_mb="2"))
            self.assertEqual(ui.form_pages.index("current"), 1)
            with mock.patch("scs.preflight_ui.show_report") as show:
                ui.precheck.invoke()
                self.until(lambda: "submit" not in ui.busy)
                self.assertEqual(show.call_args.args[1]["state"], "ready")
        self.assertEqual(ui.destinations.items, {})
        self.assertFalse(Path(before["result_dir"]).exists())
        self.empty()

    def test_hidden_form_invalid_folders_stale_form_and_local_result_limit(self):
        ui = self.connect()
        with mock.patch("scs.preflight_ui.show_report") as show:
            ui.fields["result_dir"].set(str(self.source))
            ui.precheck.invoke()
            self.until(lambda: "submit" not in ui.busy)
            self.assertIn("input_output_overlap", ui.notice.get())
            target = self.lab.project / "result"
            target.mkdir(exist_ok=True)
            (target / "sample.dat").write_bytes(b"x" * MIB)
            ui.fields["result_dir"].set(str(target))
            ui.fields["local_quota_mb"].set("1")
            ui.precheck.invoke()
            ui.fields["name"].set("Changed")
            self.until(lambda: "submit" not in ui.busy)
            show.assert_not_called()
            self.assertIn("重新检查", ui.notice.get())
            ui.precheck.invoke()
            self.until(lambda: "submit" not in ui.busy)
            _, report, fill = show.call_args.args
            self.assertEqual(report["local_used"], report["local_quota"])
            ui.fields["scratch_mb"].set("10")
            fill(2)
            self.assertEqual(ui.fields["scratch_mb"].get(), "10")
        self.empty()
