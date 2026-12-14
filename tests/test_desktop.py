"""Exercise actual Tk actions against a temporary HTTP controller."""
import os
import tempfile
import time
import tkinter as tk
import unittest
from pathlib import Path
from types import SimpleNamespace

from scs.common import Problem, read_json
from scs.desktop import Destinations
from scs.gui import Window
from scs.local_lab import LocalLab
from scs.preview import series
from scs.sdk import Client
from scs.window_stream import desktop_available


class DesktopFlow(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="scs-centre-")
        self.addCleanup(temp.cleanup)
        self.lab = LocalLab(Path(temp.name) / "lab")
        self.addCleanup(self.lab.close)
        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        self.errors = []
        self.root.report_callback_exception = lambda _, e, tb: self.errors.append(e)
        self.connect()
        self.addCleanup(lambda: self.ui.close())

    def connect(self):
        top = tk.Toplevel(self.root)
        top.withdraw()
        self.ui = Window(top, client=self.lab.client, settings=self.lab.base / "ui.json", presets=self.lab.presets())
        self.until(lambda: self.ui.catalog)

    def until(self, condition, timeout=15):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            self.root.update()
            if self.errors:
                raise self.errors[0]
            if condition():
                return
            time.sleep(0.04)
        self.fail(self.ui.notice.get() + " " + self.ui.details.get())

    def delivered(self, software):
        job = self.ui.selected()
        return job and job["software"] == software and self.ui.destinations.items.get(job["id"], {}).get("delivered")

    def test_quick_train_preserves_form_and_preview_survives_cleanup(self):
        self.ui.fields["name"].set("unsent")
        self.ui.quick_buttons[1].invoke()
        self.until(lambda: self.delivered("neural-demo"))
        self.assertEqual(self.ui.fields["name"].get(), "unsent")
        job = self.ui.selected()
        key = job["id"]
        folder = self.ui.destinations.folder(key)
        self.assertEqual(read_json(folder / "predictions.json")["accuracy"], 1)
        self.assertIn("准确率", self.ui.details.get())
        self.ui.search.set("missing-key")
        self.assertFalse(self.ui.selected())
        self.ui.clear_filter()
        self.assertEqual(self.ui.selected()["id"], key)
        # Same device storage but a different principal must not inherit this binding.
        other = Client(self.lab.url, self.lab.admin.token, self.lab.client.state)
        self.assertNotIn(key, Destinations(other).items)
        with self.lab.core.lock:
            self.lab.core.jobs[key]["finished"] = time.time() - 5000
        self.until(lambda: self.ui.selected()["state"] == "expired")
        self.ui.close()
        self.connect()
        self.assertEqual(self.ui.primary["text"], "查看结果")
        self.ui.primary.invoke()
        self.root.update()
        panels = self.ui.root.winfo_children()
        self.assertTrue(any(isinstance(p, tk.Toplevel) for p in panels))
        files = self.ui.destinations.items[key]["files"]
        points = series(folder, "neural-demo", files)[1]
        self.assertGreater(points[0][1], points[-1][1])
        (folder / "metrics.csv").write_text("broken", encoding="utf-8")
        with self.assertRaisesRegex(Problem, "result_whole_sha256_mismatch"):
            series(folder, "neural-demo", files)

    def test_download_after_reconnect_uses_original_destination_and_manual_stays_manual(self):
        self.ui.apply_preset(self.lab.presets()["Python 计算"])
        self.ui.auto.set(True)
        self.ui.fields["params"].set('{"sleep_seconds": 1.2}')
        self.ui.submit_button.invoke()
        self.until(lambda: self.ui.selected() and self.ui.selected()["state"] == "running")
        key = self.ui.selected()["id"]
        other_folder = self.lab.project / "other-results"
        self.ui.fields["result_dir"].set(str(other_folder))
        self.ui.close()
        self.lab.client.job(key).wait(10)
        self.connect()
        self.until(lambda: self.delivered("python-demo"))
        self.assertTrue((self.lab.project / "result" / key / "result.json").is_file())
        self.assertFalse(other_folder.exists())
        self.ui.auto.set(False)
        self.ui.fields["params"].set("{}")
        self.ui.submit_button.invoke()
        self.until(lambda: self.ui.selected()["id"] != key and self.ui.selected()["state"] == "returning")
        self.assertEqual(self.ui.primary["text"], "取回结果")
        self.assertFalse(other_folder.exists())
        self.ui.primary.invoke()
        self.until(lambda: self.delivered("python-demo"))
        self.assertTrue((other_folder / self.ui.selected()["id"] / "result.json").exists())

    @unittest.skipUnless(os.name == "nt" and desktop_available(), "requires an interactive Windows desktop")
    def test_edit_opens_viewer_and_follows_new_solve(self):
        self.ui.quick_buttons[2].invoke()
        self.until(lambda: self.ui.viewers and next(iter(self.ui.viewers.values())).photo)
        editor, viewer = next(iter(self.ui.viewers.items()))
        viewer.pointer(SimpleNamespace(x=180, y=121), "click")
        viewer.key(SimpleNamespace(keysym="a", state=4, char=""))
        viewer.key(SimpleNamespace(keysym="2", state=0, char="2"))
        viewer.solve_button.invoke()
        self.until(lambda: self.delivered("model-solve"))
        job = self.ui.selected()
        self.assertEqual(job["source_revision"]["session_id"], editor)
        self.assertFalse(viewer.top.winfo_exists())
        self.assertIn("中心网格值 0.5", self.ui.details.get())
        self.assertTrue((self.ui.destinations.folder(job["id"]) / "solution.csv").exists())
