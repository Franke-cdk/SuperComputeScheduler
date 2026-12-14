import copy
import hashlib
import json
import os
import secrets
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
import uuid
from pathlib import Path

from scs.common import CHUNK, ROOT, Problem, atomic_json, child, digest, outside_checkout, read_json, relative_name
from scs.config import initialize, provision, upgrade
from scs.core import Core
from scs.sdk import ApiError, Client
from scs.server import Server
from scs.worker import command


class SystemTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="scs-test-")
        self.base = Path(self.temp.name)
        self.state = self.base / "controller"
        self.state.mkdir()
        initialize(self.state)
        config = read_json(self.state / "config.json")
        token = secrets.token_urlsafe(32)
        config["users"]["other"] = dict(config["users"]["demo"], token_sha256=hashlib.sha256(token.encode()).hexdigest())
        atomic_json(self.state / "config.json", config)
        self.core = Core(self.state)
        self.server = Server(("localhost", 0), self.core)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.url = f"http://localhost:{self.server.server_port}"
        self.client = Client(self.url, read_json(self.state / "client.json")["token"], self.base / "client")
        self.admin = Client(self.url, read_json(self.state / "admin.json")["token"], self.base / "admin")
        self.other = Client(self.url, token, self.base / "other")
        self.source = self.base / "project" / "input"
        self.source.mkdir(parents=True)
        atomic_json(self.source / "numbers.json", {"numbers": [1, 2, 3, 4]})

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.core.close()
        self.thread.join(timeout=5)
        self.temp.cleanup()

    def until(self, predicate, timeout=8):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            answer = predicate()
            if answer:
                return answer
            time.sleep(0.05)
        self.fail("condition_timeout")

    def spec(self, data=b"abc"):
        return {"id": str(uuid.uuid4()), "client": "Fictional Client", "project": "Example", "name": "Example",
                "software": "mock", "version": "demo-1", "inputs": [{"path": "blob.bin", "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}]}

    def test_real_process_end_to_end_and_verified_results(self):
        job = self.client.submit(self.source, software="python-demo")
        self.assertEqual(job.wait(10)["state"], "returning")
        target = job.results(self.base / "results")
        self.assertEqual(read_json(target / "result.json")["sum_squares"], 30)
        self.assertEqual(job.status()["state"], "completed")
        for item in job.status()["outputs"]:
            self.assertEqual(digest(target / item["path"]), item["sha256"])
        job.results(self.base / "results", local_quota_mb=1)

    def test_single_controller_and_offline_provision_lock(self):
        with self.assertRaisesRegex(Problem, "controller_already_running"):
            Core(self.state)
        with self.assertRaisesRegex(Problem, "controller_already_running"):
            provision(self.state, "customer-a")
        with self.assertRaisesRegex(Problem, "outside_checkout"):
            outside_checkout(ROOT / "private-test")

    def test_multichunk_sdk_retry_after_lost_upload_response(self):
        (self.source / "large.bin").write_bytes(b"x" * (CHUNK + 31))
        original = self.client.request
        dropped = []
        def flaky(method, path, body=None, raw=False):
            result = original(method, path, body, raw)
            if method == "PUT" and not dropped:
                dropped.append(True)
                raise ApiError("connection_unavailable", 503)
            return result
        self.client.request = flaky
        job = self.client.submit(self.source)
        self.assertEqual(job.wait(10)["state"], "returning")
        remote = self.core.directory(self.core.jobs[job.id]) / "input" / "large.bin"
        self.assertEqual(digest(remote), digest(self.source / "large.bin"))
        self.assertEqual(len([j for j in self.core.jobs.values() if j["id"] == job.id]), 1)

    def test_partial_upload_and_same_id_after_disconnect(self):
        spec = self.spec(b"abcdef")
        created = self.client.request("POST", "/v1/jobs", spec)
        endpoint = f"/v1/jobs/{spec['id']}"
        self.client.request("PUT", endpoint + "/inputs/0?offset=0", b"abc")
        reopened = Client(self.url, self.client.token, self.base / "client")
        self.assertEqual(reopened.request("POST", "/v1/jobs", spec)["upload_offsets"], [3])
        with self.assertRaisesRegex(ApiError, "offset_conflict"):
            reopened.request("PUT", endpoint + "/inputs/0?offset=0", b"abc")
        reopened.request("PUT", endpoint + "/inputs/0?offset=3", b"def")
        reopened.request("POST", endpoint + "/commit", {})
        self.assertEqual(reopened.job(spec["id"]).wait(10)["state"], "returning")
        changed = dict(spec, name="Changed")
        with self.assertRaisesRegex(ApiError, "idempotency_conflict"):
            reopened.request("POST", "/v1/jobs", changed)

    def test_corrupt_upload_is_reset_before_queue(self):
        spec = self.spec()
        self.client.request("POST", "/v1/jobs", spec)
        endpoint = f"/v1/jobs/{spec['id']}"
        self.client.request("PUT", endpoint + "/inputs/0?offset=0", b"bad")
        with self.assertRaisesRegex(ApiError, "whole_sha256_mismatch"):
            self.client.request("POST", endpoint + "/commit", {})
        self.assertEqual(self.client.job(spec["id"]).status()["upload_offsets"], [0])
        self.assertEqual(self.client.job(spec["id"]).status()["state"], "uploading")

    def test_license_and_cpu_queue_reasons_and_cancel_tree(self):
        self.admin.request("POST", "/v1/admin/policy", {"licenses": {"demo": 1}})
        first = self.client.submit(self.source, params={"sleep_seconds": 30})
        self.until(lambda: first.status()["state"] == "running")
        second = self.client.submit(self.source)
        self.until(lambda: second.status()["reason"] == "waiting_license_demo")
        process = self.core.processes[first.id][0]
        self.assertEqual(first.cancel()["state"], "canceled")
        self.assertIsNotNone(process.poll())
        self.assertEqual(second.wait(10)["state"], "returning")
        self.assertEqual(self.client.resources()["licenses"]["demo"]["reserved"], 0)

    def test_scratch_quota_and_user_concurrency(self):
        self.admin.request("POST", "/v1/admin/policy", {"users": {"demo": {"scratch_mb": 64, "max_running": 1}}})
        first = self.client.submit(self.source, params={"sleep_seconds": 30})
        with self.assertRaisesRegex(ApiError, "user_scratch_quota"):
            self.client.submit(self.source, name="Second")
        self.admin.request("POST", "/v1/admin/policy", {"users": {"demo": {"scratch_mb": 128}}})
        second = self.client.submit(self.source, name="Second")
        self.until(lambda: second.status()["reason"] == "user_concurrency_limit")
        first.cancel()
        second.cancel()

    def test_auth_ownership_and_safe_support_export(self):
        job = self.client.submit(self.source, client="Fictional Private Label", params={"sleep_seconds": 10})
        with self.assertRaisesRegex(ApiError, "job_not_found"):
            self.other.job(job.id).status()
        shared = next(j for j in self.other.queue() if j["id"] == job.id)
        self.assertEqual(shared["client"], "[private]")
        with self.assertRaisesRegex(ApiError, "admin_required"):
            self.client.request("GET", "/v1/admin/support-export")
        text = json.dumps(self.admin.request("GET", "/v1/admin/support-export"))
        for forbidden in (job.id, self.client.token, "Fictional Private Label", str(self.base)):
            self.assertNotIn(forbidden, text)
        bad = Client(self.url, "invalid", self.base / "bad")
        with self.assertRaisesRegex(ApiError, "unauthorized"):
            bad.queue()

    def test_path_manifest_rejection_and_version_ui_boundaries(self):
        for name in ("../escape", "/root", "a\\b", "CON.txt", "a/../b", "a.", "a//b"):
            with self.subTest(path=name), self.assertRaises(Problem):
                relative_name(name)
        spec = self.spec()
        spec["inputs"][0]["path"] = "../escape"
        with self.assertRaisesRegex(ApiError, "invalid_relative_path"):
            self.client.request("POST", "/v1/jobs", spec)
        with self.assertRaisesRegex(ApiError, "exact_version_required"):
            self.client.submit(self.source, version="other")
        with self.assertRaisesRegex(ApiError, "interactive_broker_not_configured"):
            self.client.submit(self.source, mode="interactive")
        job = self.client.submit(self.source)
        with self.assertRaisesRegex(ApiError, "batch_has_no_attached_interactive_session"):
            job.open_ui()

    def test_sse_event_replay(self):
        job = self.client.submit(self.source)
        stop = threading.Event()
        stream = self.client.events(stop=stop)
        event = next(stream)
        self.assertEqual(event["job"], job.id)
        stop.set()
        stream.close()
        next_events = self.core.events("demo", event["id"])
        self.assertTrue(all(e["id"] > event["id"] for e in next_events))

    def test_result_partial_download_and_corruption(self):
        job = self.client.submit(self.source)
        status = job.wait(10)
        out = self.base / "results"
        stage = out / ("." + job.id + ".scs-parts")
        stage.mkdir(parents=True)
        index = next(i for i, item in enumerate(status["outputs"]) if item["path"] == "result.json")
        remote = self.core.directory(self.core.jobs[job.id]) / "output" / "result.json"
        (stage / f"{index}.part").write_bytes(remote.read_bytes()[:7])
        target = job.results(out)
        self.assertEqual(digest(target / "result.json"), digest(remote))
        (target / "result.json").unlink()
        stage.mkdir()
        (stage / f"{index}.part").write_bytes(b"corrupt")
        with self.assertRaisesRegex(ApiError, "result_whole_sha256_mismatch"):
            job.results(out)
        self.assertTrue((job.results(out) / "result.json").exists())

    def test_timeout_retention_and_capacity_update_validation(self):
        self.admin.request("POST", "/v1/admin/policy", {"policy": {"max_job_seconds": 1}})
        job = self.client.submit(self.source, params={"sleep_seconds": 30})
        self.until(lambda: job.status()["state"] == "running")
        with self.assertRaisesRegex(ApiError, "new_capacity_below_reservations"):
            self.admin.request("POST", "/v1/admin/policy", {"capacity": {"cpu": 0}})
        self.assertEqual(job.wait(10)["reason"], "runtime_or_scratch_limit")
        self.admin.request("POST", "/v1/admin/policy", {"policy": {"retention_seconds": 1}})
        self.until(lambda: job.status()["state"] == "expired")
        self.assertFalse(self.core.directory(self.core.jobs[job.id]).exists())

    def test_restart_persists_upload_and_does_not_rerun(self):
        spec = self.spec()
        self.client.request("POST", "/v1/jobs", spec)
        first = self.client.submit(self.source, params={"sleep_seconds": 30})
        self.until(lambda: first.status()["state"] == "running")
        self.server.shutdown()
        self.server.server_close()
        self.core.close()
        self.thread.join(timeout=5)
        self.core = Core(self.state)
        self.server = Server(("localhost", 0), self.core)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.client = Client(f"http://localhost:{self.server.server_port}", self.client.token, self.base / "client")
        self.assertEqual(self.client.job(spec["id"]).status()["state"], "uploading")
        self.assertEqual(self.client.job(first.id).status()["state"], "interrupted")
        self.assertEqual(len(self.core.processes), 0)

    def test_admin_enabled_python_uses_same_api_and_logs(self):
        with self.core.lock:
            self.core.config["adapters"]["python-trusted"].update(enabled=True, version="test-python")
        with mock.patch.dict(os.environ, {"SCS_PYTHON_EXE": sys.executable}):
            (self.source / "main.py").write_text("import os\nfrom pathlib import Path\nPath(os.environ['SCS_OUTPUT_DIR'],'value.txt').write_text('42')\nprint('finished')\n", encoding="utf-8")
            job = self.client.submit(self.source, software="python-trusted", version="test-python")
            self.assertEqual(job.wait(10)["state"], "returning")
            target = job.results(self.base / "results")
            self.assertEqual((target / "value.txt").read_text(), "42")
            self.assertIn("finished", (target / "stdout.log").read_text())


class AdapterTests(unittest.TestCase):
    def test_offline_additive_config_upgrade_preserves_private_settings(self):
        with tempfile.TemporaryDirectory(prefix="scs-upgrade-") as temp:
            root = Path(temp)
            initialize(root)
            config = read_json(root / "config.json")
            config["adapters"].pop("model-editor")
            config["adapters"]["fdtd"].pop("gui_backend")
            config["capacity"]["cpu"] = 7
            config["licenses"]["demo"] = 1
            before = copy.deepcopy(config["users"])
            atomic_json(root / "config.json", config)
            self.assertEqual(upgrade(root), ["model-editor"])
            upgraded = read_json(root / "config.json")
            self.assertEqual(upgraded["users"], before)
            self.assertEqual(upgraded["capacity"]["cpu"], 7)
            self.assertEqual(upgraded["licenses"]["demo"], 1)
            self.assertEqual(upgraded["adapters"]["fdtd"]["gui_backend"], "lumerical")
            self.assertFalse(upgraded["adapters"]["fdtd"]["interactive"])

    def test_offline_user_provision_and_rotation(self):
        with tempfile.TemporaryDirectory(prefix="scs-provision-") as temp:
            root = Path(temp)
            initialize(root)
            path = provision(root, "customer-a")
            token = read_json(path)["token"]
            with self.assertRaisesRegex(Problem, "user_exists"):
                provision(root, "customer-a")
            provision(root, "customer-a", rotate=True)
            self.assertNotEqual(token, read_json(path)["token"])
            self.assertEqual(read_json(root / "config.json")["users"]["customer-a"]["role"], "user")

    def test_privacy_scanner_and_allowlist_files(self):
        from scs.privacy import scan
        with tempfile.TemporaryDirectory(prefix="scs-scan-") as temp:
            root = Path(temp)
            (root / "config.json").write_text("{}")
            (root / "example.py").write_text("path=" + "Q" + ":" + "/private/input\n" + "token='" + "a" * 32 + "'\n")
            rules = {f["rule"] for f in scan(root)}
            self.assertEqual(rules, {"private_artifact", "absolute_device_path", "credential_literal"})
        self.assertEqual(scan(ROOT), [])

    def test_matlab_function_and_comsol_argv_without_shell(self):
        with tempfile.TemporaryDirectory(prefix="scs-adapter-") as temp:
            root = Path(temp)
            for name in ("input", "output", "run"):
                (root / name).mkdir()
            job = {"params": {"call": "function", "entry": "scs_add", "args": [2, 3]}, "resources": {"cpu": 2}}
            argv = command(root, job, {"backend": "matlab", "executable": sys.executable})
            self.assertIn("-batch", argv)
            self.assertIn("-wait", argv)
            wrapper = (root / "run" / "scs_run.m").read_text()
            self.assertIn("feval('scs_add'", wrapper)
            self.assertIn("result.mat", wrapper)
            job["params"]["entry"] = "x;system('bad')"
            with self.assertRaises(ValueError):
                command(root, job, {"backend": "matlab", "executable": sys.executable})
            (root / "input" / "model.mph").touch()
            job["params"] = {}
            argv = command(root, job, {"backend": "comsol", "executable": sys.executable})
            self.assertIn("-inputfile", argv)
            self.assertEqual(argv[argv.index("-np") + 1], "2")


if __name__ == "__main__":
    unittest.main()
