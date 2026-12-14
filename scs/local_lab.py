"""Persistent, loopback-only lab with distinct admin and normal-user identities."""
from __future__ import annotations

import json
import threading
import time
import tempfile
from pathlib import Path

from .common import Problem, atomic_json, outside_checkout, private_root, read_json
from .config import initialize, upgrade
from .core import Core
from .sdk import ApiError, Client
from .server import Server


def verify(condition):
    if not condition:
        raise Problem("local_lab_validation_failed")


class LocalLab:
    def __init__(self, base=None):
        self.base = outside_checkout(Path(base) if base else private_root() / "local-lab")
        marker = self.base / "lab.json"
        if marker.exists():
            info = read_json(marker)
            if info.get("kind") != "scs-isolated-local-lab" or info.get("schema") != 1:
                raise Problem("not_an_scs_local_lab")
        else:
            if any(self.base.iterdir()):
                raise Problem("local_lab_requires_empty_directory")
            info = {"schema": 1, "kind": "scs-isolated-local-lab"}
            atomic_json(marker, info)
        state = self.base / "controller"
        if not (state / "config.json").exists():
            initialize(state)
            config = read_json(state / "config.json")
            config["capacity"].update(cpu=2, ram_mb=1024, scratch_mb=512)
            config["licenses"]["demo"] = 1
            config["policy"].update(retention_seconds=3600, max_job_seconds=600)
            for user in config["users"].values():
                user.update(max_running=1, scratch_mb=384)
            atomic_json(state / "config.json", config)
        else:
            upgrade(state)
        self.check_lock = threading.Lock()
        self.core = Core(state)
        try:
            try:
                self.server = Server(("localhost", info.get("port", 0)), self.core)
            except OSError:
                raise Problem("local_lab_port_unavailable", 409) from None
            info["port"] = self.server.server_port
            atomic_json(marker, info)
            self.url = f"http://localhost:{self.server.server_port}"
            for name in ("client", "admin"):
                path = state / (name + ".json")
                connection = read_json(path)
                connection["url"] = self.url
                atomic_json(path, connection)
                setattr(self, name, Client.from_file(path, self.base / (name + "-state")))
            self.project = self.base / "project"
            self.examples = {"python": ("numbers.json", {"numbers": [1, 2, 3, 4]}),
                        "model": ("model.json", {"length": 1.0, "source": 1.0, "points": 51}),
                        "neural": ("dataset.json", {"x": [[0, 0], [0, 1], [1, 0], [1, 1]], "y": [0, 1, 1, 0]})}
            for name, (filename, data) in self.examples.items():
                path = self.project / "input" / name / filename
                if not path.exists():
                    atomic_json(path, data)
            self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
            self.thread.start()
        except BaseException:
            if hasattr(self, "server"):
                self.server.server_close()
            self.core.close()
            raise

    def presets(self):
        return {label: {"project_dir": self.project, "input_dir": self.project / "input" / kind,
                       "result_dir": self.project / "result", "software": software, "version": "demo-1",
                       "mode": mode, "params": "{}", "toolboxes": "", "cpu": 1, "ram_mb": 256,
                       "scratch_mb": 16, "gpu": 0, "vram_mb": 0, "name": label,
                       "client": "Example Client", "project": "Local lab"}
                for label, kind, software, mode in (("交互模型", "model", "model-editor", "interactive"),
                    ("Python 计算", "python", "python-demo", "batch"), ("神经网络", "neural", "neural-demo", "batch"))}

    def checks(self):
        if not self.check_lock.acquire(blocking=False):
            raise Problem("local_lab_checks_already_running", 409)
        jobs = []
        inputs = None
        report = {"schema": 1, "product": "SuperComputeScheduler", "scope": "isolated local lab; synthetic inputs",
                  "checks": {}, "commercial_solvers": "not tested", "gpu": "not implemented"}
        try:
            if any(j["state"] in {"uploading", "queued", "running"} for j in self.admin.queue()):
                raise Problem("finish_local_lab_tasks_before_checks", 409)
            policy = self.admin.admin_policy()
            verify(all("token" not in json.dumps(user) for user in policy["users"].values()))
            if policy["capacity"]["cpu"] < 2 or policy["capacity"]["ram_mb"] < 512 or policy["licenses"].get("demo") != 1:
                raise Problem("local_lab_policy_incompatible")
            quota = policy["usage"]
            if (any(quota[name]["scratch_mb"] - quota[name]["scratch_reserved_mb"] < needed
                    for name, needed in (("demo", 40), ("admin", 8))) or
                    policy["capacity"]["scratch_mb"] - self.admin.resources()["reserved"]["scratch_mb"] < 48):
                raise Problem("local_lab_check_space")
            # Acceptance cannot depend on an editable project or upload its extra files.
            inputs = tempfile.TemporaryDirectory(prefix="acceptance-", dir=self.base)
            for name, (filename, data) in self.examples.items():
                atomic_json(Path(inputs.name) / name / filename, data)
            for method, body in (("GET", None), ("POST", {"licenses": {"demo": 2}})):
                try:
                    self.client.request(method, "/v1/admin/policy", body)
                except ApiError as error:
                    verify(error.status == 403)
                else:
                    raise AssertionError("normal_user_reached_admin_policy")
            self.admin.update_policy({})
            report["checks"]["admin_user_separation"] = "passed"
            resources = {"cpu": 1, "ram_mb": 256, "scratch_mb": 8}

            def submit(kind, software, client=None, **kwargs):
                job = (client or self.client).submit(Path(inputs.name) / kind, software=software,
                    resources=resources, name="Local lab acceptance", **kwargs)
                jobs.append(job)
                return job

            def retrieve(job):
                if job.wait(30)["state"] != "returning":
                    raise Problem("local_lab_job_failed")
                return job.results(self.project / "result")

            python = submit("python", "python-demo")
            value = read_json(retrieve(python) / "result.json")
            verify(value["sum"] == 10 and value["sum_squares"] == 30)
            report["checks"]["python_upload_solve_verified_results"] = "passed"
            neural = submit("neural", "neural-demo")
            prediction = read_json(retrieve(neural) / "predictions.json")
            verify(prediction["labels"] == [0, 1, 1, 0] and prediction["loss"] < 0.05)
            report["checks"]["real_cpu_neural_training"] = {"status": "passed", "accuracy": prediction["accuracy"], "loss": prediction["loss"]}

            first = submit("python", "mock", params={"sleep_seconds": 4})
            deadline = time.monotonic() + 10
            while first.status()["state"] != "running":
                if time.monotonic() > deadline:
                    raise Problem("local_lab_queue_timeout")
                time.sleep(0.1)
            second = submit("python", "mock", client=self.admin, params={"sleep_seconds": 0.2})
            deadline = time.monotonic() + 3
            while True:
                queued = second.status()
                if queued["state"] == "queued" and queued.get("reason") == "waiting_license_demo":
                    break
                if time.monotonic() > deadline:
                    raise Problem("local_lab_wait_reason_not_observed")
                time.sleep(0.1)
            report["checks"]["queue_and_independent_license_budget"] = {"status": "passed", "observed_reason": queued["reason"]}
            retrieve(first)
            retrieve(second)
            try:
                self.client.submit(Path(inputs.name) / "python", software="python-demo",
                    resources={"scratch_mb": policy["users"]["demo"]["scratch_mb"] + 1})
            except ApiError as error:
                verify(error.code in {"user_scratch_quota", "request_exceeds_capacity_scratch_mb"})
            else:
                raise AssertionError("quota_not_enforced")
            report["checks"]["scratch_quota_rejection"] = "passed"

            from .window_stream import desktop_available
            can_edit = desktop_available()
            if can_edit:
                editor = submit("model", "model-editor", mode="interactive")
                editor.wait_ui(20)
                # A mapped window can be enumerated before its first paint.
                # Wait for actual pixels; never substitute an image or desktop.
                deadline = time.monotonic() + 10
                while True:
                    try:
                        if not editor.ui_frame().startswith(b"\x89PNG"):
                            raise Problem("local_lab_invalid_live_frame")
                        break
                    except ApiError as error:
                        if error.code not in {"blank_window_capture_unsupported", "frame_rate_limit"} or time.monotonic() > deadline:
                            raise
                        time.sleep(0.25)
                editor.ui_input({"kind": "pointer", "x": 180, "y": 121, "action": "click"})
                editor.ui_input({"kind": "key", "key": "Home"})
                for _ in range(3):
                    editor.ui_input({"kind": "key", "key": "Delete"})
                editor.ui_input({"kind": "text", "text": "2.0"})
                revision = editor.save_model(self.project / "models")
                verify(read_json(Path(revision["local_dir"]) / "model.json")["length"] == 2)
                solve = editor.solve_revision(revision["id"])
                jobs.append(solve)
                value = read_json(retrieve(solve) / "result.json")
                verify(abs(value["center_grid_value"] - 0.5) < 1e-10)
                verify(solve.status()["source_revision"]["revision_id"] == revision["id"])
                report["checks"]["real_gui_edit_save_sync_requeue"] = {"status": "passed", "length": 2,
                    "center_grid_value": value["center_grid_value"], "local_sha_verified": revision["local_synced"]}
            else:
                report["checks"]["real_gui_edit_save_sync_requeue"] = "skipped: unlocked Windows desktop required"
            report["status"] = "passed" if can_edit else "partial"
            atomic_json(self.base / "lab-report.json", report)
            return report
        except Exception as error:
            report.update(status="failed", error=getattr(error, "code", "local_lab_validation_failed"))
            atomic_json(self.base / "lab-report.json", report)
            raise
        finally:
            for job in jobs:
                try:
                    if job.status()["state"] in {"uploading", "queued", "running"}:
                        job.cancel()
                except ApiError:
                    pass
            self.check_lock.release()
            if inputs:
                inputs.cleanup()

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.core.close()
        self.thread.join(timeout=5)


def main(base=None, check=False):
    lab = LocalLab(base)
    try:
        if check:
            print(json.dumps(lab.checks(), ensure_ascii=False, indent=2))
            return
        import tkinter as tk
        from .admin_gui import AdminWindow
        from .gui import Window
        root = tk.Tk()
        windows = []
        def open_client():
            for window in windows:
                if window.root.winfo_exists():
                    window.root.deiconify()
                    window.root.lift()
                    return
            top = tk.Toplevel(root)
            windows.clear()
            window = Window(top, client=lab.client, settings=lab.base / "client-desktop.json", presets=lab.presets())
            if not window.fields["project_dir"].get():
                window.apply_preset(lab.presets()["Python 计算"])
            windows.append(window)
        admin = AdminWindow(root, lab.admin, open_client=open_client, run_checks=lab.checks)
        report = lab.base / "lab-report.json"
        if report.exists():
            admin.show_report(read_json(report))
        def close():
            if lab.check_lock.locked():
                admin.notice.set("本机验收正在运行，请等待完成后关闭。")
                return
            with lab.core.lock:
                active = sum(job["state"] in {"running", "queued", "uploading"} for job in lab.core.jobs.values())
            if active:
                from tkinter import messagebox
                if not messagebox.askyesno("停止本机实验室", f"还有 {active} 项活动任务。关闭将中断正在运行的任务，未保存的编辑会丢失。确定关闭吗？",
                                           parent=root, default="no"):
                    return
            for window in windows:
                if window.root.winfo_exists():
                    window.close()
            admin.close()
        root.protocol("WM_DELETE_WINDOW", close)
        print("Local lab running: admin + normal client, loopback only. Closing admin stops this lab; project data persists.", flush=True)
        open_client()
        try:
            root.mainloop()
        finally:
            admin.closed = True
    finally:
        lab.close()
