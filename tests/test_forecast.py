"""Resource forecasts, actual isolated dispatch and hidden Windows queue controls."""
import copy
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from scs import forecast
from scs.config import defaults
from scs.desktop import display_order, estimate, queue_hint, state_text
from scs.local_lab import LocalLab


def item(key, seconds=10, *, owner="demo", cpu=1, ram=128, licenses=None, interactive=False,
         started=None, created=1):
    return dict(id=key, created=created, state="running" if started is not None else "queued",
                mode="interactive" if interactive else "batch", owner=owner,
                resources=dict(cpu=cpu, ram_mb=ram, scratch_mb=80, gpu=0, vram_mb=0),
                licenses=licenses or {}, estimated_seconds=seconds, started=started)


class ForecastTests(unittest.TestCase):
    def setUp(self):
        self.config = defaults()
        self.config["users"] = {key: {"max_running": 6} for key in ("demo", "other")}
        self.config["licenses"]["demo"] = 1
        self.config["policy"]["max_interactive_sessions"] = 1
        self.now = 1000

    def times(self, running, ranked):
        before = copy.deepcopy((self.config, running, ranked))
        plan = forecast.project(self.config, running, ranked, self.now)
        self.assertEqual((self.config, running, ranked), before)
        return {job["id"]: forecast.estimate(job, self.now, plan) for job in running + ranked}

    def test_parallel_release_uses_first_free_slot_and_preserves_global_position(self):
        rows = self.times([item("long", 80, started=980), item("short", 30, started=980)],
                          [item("one", 5), item("two", 70)])
        self.assertEqual(rows["one"]["wait_seconds"], 10)
        self.assertEqual(rows["two"]["wait_seconds"], 15)
        self.assertEqual(rows["two"]["queue_position"], 2)
        self.assertEqual(rows["two"]["queue_size"], 2)
        self.assertEqual(rows["two"]["constraint"], "waiting_cpu")
        self.assertEqual(rows["long"]["estimated_start"], 980)
        self.assertNotIn("queue_position", rows["long"])
        for key in ("one", "two"):
            row = rows[key]
            self.assertLessEqual(row["start_range"][0], row["estimated_start"])
            self.assertGreaterEqual(row["start_range"][1], row["estimated_start"])
            self.assertGreater(row["completion_range"][0], row["start_range"][0])

    def test_backfill_can_delay_a_wide_job(self):
        rows = self.times([item("busy", 5, started=1000)], [item("wide", cpu=2), item("small", 18)])
        self.assertEqual(rows["small"]["queue_position"], 2)
        self.assertEqual(rows["small"]["wait_seconds"], 0)
        self.assertEqual(rows["wide"]["wait_seconds"], 18)
        self.assertEqual(rows["wide"]["constraint"], "waiting_cpu")

    def test_independent_licenses_and_session_limit(self):
        license_pool = {"demo": 1}
        self.config["capacity"]["cpu"] = 8
        rows = self.times([item("held", 7, started=1000, licenses=license_pool),
                           item("session", 11, started=1000, interactive=True)],
                          [item("licensed", licenses=license_pool), item("edit", interactive=True), item("free")])
        self.assertEqual(rows["licensed"]["constraint"], "waiting_license_demo")
        self.assertEqual(rows["licensed"]["wait_seconds"], 7)
        self.assertEqual(rows["edit"]["constraint"], "interactive_session_limit")
        self.assertEqual(rows["edit"]["wait_seconds"], 11)
        self.assertEqual(rows["free"]["wait_seconds"], 0)

    def test_memory_and_account_limits_and_simultaneous_releases(self):
        self.config["capacity"]["cpu"] = 4
        self.config["users"]["demo"]["max_running"] = 1
        rows = self.times([item("held", 20, started=990, ram=800),
                           item("other", 10, started=1000, ram=900, owner="other")],
                          [item("mine"), item("theirs", ram=1650, owner="other")])
        self.assertEqual(rows["mine"]["constraint"], "user_concurrency_limit")
        self.assertEqual(rows["theirs"]["constraint"], "waiting_ram_mb")
        self.assertEqual(rows["mine"]["wait_seconds"], 10)
        self.assertEqual(rows["theirs"]["wait_seconds"], 10)

    def test_overdue_blocks_only_affected_jobs_and_does_not_predict_now(self):
        rows = self.times([item("late", 5, started=980, licenses={"demo": 1})],
                          [item("needs", licenses={"demo": 1}), item("free")])
        self.assertIsNone(rows["late"]["completion_range"])
        self.assertEqual(rows["free"]["wait_seconds"], 0)
        self.assertEqual(rows["needs"]["confidence"], "unknown_overdue")
        for key in ("wait_seconds", "estimated_start", "start_range", "completion_range"):
            self.assertIsNone(rows["needs"][key])
        job = dict(item("needs"), eta=rows["needs"])
        self.assertIn("待定", estimate(job))
        self.assertIn("等待许可", queue_hint(job))
        self.assertIn("1/2", state_text(job))

    def test_large_queue_has_bounded_work_and_no_fabricated_start_time(self):
        bulk = [item(str(i), cpu=2) for i in range(400)]
        with mock.patch.object(forecast, "MAX_PROBES", 2000):
            rows = self.times([], bulk)
        self.assertEqual(rows["399"]["queue_position"], 400)
        self.assertEqual(rows["399"]["confidence"], "unknown_horizon")
        self.assertIsNone(rows["399"]["estimated_start"])
        self.assertEqual(rows["0"]["wait_seconds"], 0)
        self.assertIn("估算范围", estimate(dict(bulk[-1], eta=rows["399"])))

    def test_legacy_controller_and_finished_jobs(self):
        old = dict(item("old"), reason="waiting_cpu",
                   eta={"runtime_seconds": 25, "updated": 1000, "completion_range": [1020, 1050],
                        "estimated_start": 1010})
        self.assertIn("串行", estimate(old))
        self.assertIn("等待", queue_hint(old))
        self.assertEqual(state_text(old), "排队中")
        ended = dict(old, state="completed")
        self.assertLess(display_order(old), display_order(ended))
        self.assertIsNone(forecast.estimate(ended, self.now, None)["completion_range"])


class QueueIntegration(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="scs-queue-snapshot-")
        self.addCleanup(temp.cleanup)
        self.lab = LocalLab(Path(temp.name) / "lab")
        self.addCleanup(self.lab.close)
        self.core = self.lab.core
        # Step only this test's private scheduler, retaining the real loopback API.
        self.core.stop.set()
        self.core.thread.join(timeout=5)
        self.assertFalse(self.core.thread.is_alive())
        self.client, self.admin = self.lab.client, self.lab.admin
        self.source = self.lab.project / "input" / "python"

    def submit(self, client, name, software="mock"):
        return client.submit(self.source, software=software, name=name, resources={"scratch_mb": 8},
                             params={"sleep_seconds": 4}, estimated_seconds=30)

    def tick(self):
        with self.core.lock:
            self.core.tick()

    def test_snapshot_rank_once_privacy_and_priority_change_without_events(self):
        first = self.submit(self.admin, "Example private label")
        second = self.submit(self.client, "My task")
        self.admin.update_policy({"users": {"demo": {"priority": 15}}})
        before = self.core.events("admin", 0)
        with mock.patch.object(self.core, "ranked", wraps=self.core.ranked) as order:
            jobs = self.client.queue()
            order.assert_called_once()
        self.assertEqual(self.core.events("admin", 0), before)
        self.assertEqual(len({job["eta"]["updated"] for job in jobs}), 1)
        rows = {job["id"]: job for job in jobs}
        self.assertEqual(rows[first.id]["eta"]["queue_position"], 2)
        self.assertEqual(second.status()["eta"]["queue_position"], 1)
        self.assertNotIn("Example private label", json.dumps(jobs))
        self.assertNotIn("owner", json.dumps(rows[first.id]["eta"]))
        self.assertFalse(any("eta" in job for job in self.core.jobs.values()))
        self.admin.update_policy({"users": {"admin": {"priority": 30}}})
        self.assertEqual(second.status()["eta"]["queue_position"], 2)
        self.assertEqual(first.status()["eta"]["queue_position"], 1)
        self.assertEqual(self.client.resources()["reserved"]["cpu"], 0)

    def test_actual_tick_skips_blocked_license_then_dispatches_free_work(self):
        first = self.submit(self.admin, "Holder")
        self.tick()
        self.assertEqual(first.status()["state"], "running")
        blocked = self.submit(self.client, "Second")
        free = self.submit(self.client, "Independent", "python-demo")
        # Set a stable relative order even on clocks with coarse resolution.
        self.core.jobs[blocked.id]["created"] -= 1
        self.assertEqual(blocked.status()["eta"]["constraint"], "waiting_license_demo")
        self.assertEqual(free.status()["eta"]["queue_position"], 2)
        self.assertEqual(free.status()["eta"]["wait_seconds"], 0)
        self.tick()
        self.assertEqual(blocked.status()["reason"], "waiting_license_demo")
        self.assertEqual(free.status()["state"], "running")
        self.assertEqual(blocked.status()["eta"]["queue_size"], 1)
        self.assertEqual(self.client.resources()["reserved"]["cpu"], 2)
        free.cancel()
        first.cancel()
        self.assertEqual(blocked.status()["eta"]["wait_seconds"], 0)
        self.tick()
        self.assertEqual(blocked.status()["state"], "running")
        blocked.cancel()

    def test_dispatch_counts_successes_only_and_never_overbooks(self):
        self.admin.update_policy({"users": {"demo": {"max_running": 3}}})
        tasks = [self.submit(self.client, "Example " + str(i)) for i in range(3)]
        for i, task in enumerate(tasks):
            self.core.jobs[task.id]["created"] = time.time() - 5 + i
        launched = []

        def launch(job):
            launched.append(job["id"])
            job.update(state="failed" if len(launched) == 1 else "running", started=time.time())

        with mock.patch.object(self.core, "launch", side_effect=launch):
            self.tick()
        self.assertEqual(launched, [j.id for j in tasks[:2]])
        self.assertEqual(tasks[2].status()["reason"], "waiting_license_demo")
        self.core.jobs[tasks[1].id]["state"] = "failed"

    def test_hidden_client_and_admin_use_same_global_positions_and_keep_selection(self):
        try:
            import tkinter as tk
            root = tk.Tk()
        except ImportError:
            self.skipTest("Tk unavailable")
        except tk.TclError:
            self.skipTest("Display unavailable")
        root.withdraw()
        from scs.gui import Window
        from scs.admin_gui import AdminWindow
        first = self.submit(self.admin, "Holder")
        second = self.submit(self.client, "Mine")
        self.admin.update_policy({"users": {"admin": {"priority": 10}}})
        admin = AdminWindow(root, self.admin)
        top = tk.Toplevel(root)
        top.withdraw()
        ui = Window(top, settings=self.lab.base / "display.json", presets=self.lab.presets())
        self.addCleanup(admin.close)
        self.addCleanup(ui.close)
        ui.client = self.client
        errors = []
        root.report_callback_exception = lambda _, error, tb: errors.append(error)

        def refresh():
            snapshot = dict(resources=self.client.resources(), jobs=self.client.queue(), catalog=self.client.catalog())
            ui.render(snapshot)
            admin.messages.put(("snapshot", (self.admin.admin_policy(), self.admin.resources(), self.admin.queue())))
            end = time.monotonic() + 5
            expected = sorted(snapshot["jobs"], key=display_order)[0]["id"]
            while time.monotonic() < end:
                root.update()
                if errors:
                    raise errors[0]
                if admin.job_table.get_children()[:1] == (expected,):
                    return
                time.sleep(0.02)
            self.fail("hidden admin queue timed out")

        refresh()
        ui.filter.set("排队中")
        self.assertEqual(ui.table.get_children(), (second.id,))
        self.assertEqual(ui.table.set(second.id, "status"), "排队 2/2")
        self.assertIn("许可", ui.table.set(second.id, "action"))
        self.assertIn("预计开始", ui.details.get())
        self.assertIn("排队 2", admin.job_stamp.get())
        ui.mine.set(False)
        self.assertEqual(ui.table.get_children(), (first.id, second.id))
        self.assertEqual(ui.table.set(first.id, "name"), "其他用户")
        self.assertEqual(admin.job_table.set(first.id, "state"), "排队 1/2")
        self.admin.update_policy({"users": {"demo": {"priority": 30}}})
        refresh()
        self.assertEqual(ui.table.get_children(), (second.id, first.id))
        self.assertEqual(ui.selected()["id"], second.id)
        self.assertEqual(ui.table.set(second.id, "status"), admin.job_table.set(second.id, "state"))
        ui.filter.set("运行中")
        self.assertEqual(ui.table.get_children(), ())
