"""Existing-project adaptation, native model delivery and the two-role Windows workflow."""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid
from pathlib import Path
from unittest import mock

from scs import solver_bridge
from scs.common import CHUNK, MIB, Problem, atomic_json, digest, read_json
from scs.host import Host, prepare_server
from scs.linked import CONFIG, SCRIPT, RESULTS, LinkedFolder
from scs.model_files import open_native, working_copy
from scs.sdk import ApiError

PROGRAM = """from pathlib import Path
import sys
print("linked_started", flush=True)
Path("results").mkdir()
Path("results/data.txt").write_text(str(int(Path("data.txt").read_text()) * 2))
Path("other.txt").write_text("unselected")
if "fail" in sys.argv:
    raise ValueError("synthetic_failure")
"""


class ProjectTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="scs-linked-")
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.project = self.base / "client project"
        self.project.mkdir()
        (self.project / "main.py").write_text(PROGRAM, encoding="utf-8")
        (self.project / "data.txt").write_text("21")
        (self.project / "ignored.txt").write_text("never upload")
        (self.project / ".env").write_text("unrelated")
        self.env = mock.patch.dict(os.environ)
        self.env.start()
        self.addCleanup(self.env.stop)
        self.server = prepare_server(self.base / "station", trusted=True)
        self.host = Host(self.server, 0)
        self.addCleanup(self.host.close)
        self.client = self.host.client("client")
        self.link = self.client.link(self.project)

    def init(self, **kwargs):
        self.link.initialize("main.py", files=["data.txt"], **kwargs)

    def test_generated_adapter_runs_selected_files_only_and_collects_outputs(self):
        self.init()
        review = self.link.inspect()
        self.assertEqual(self.client.queue(), [])
        with self.assertRaisesRegex(ApiError, "use_linked_folder"):
            self.client.submit(self.project)
        self.assertEqual(review["report"]["file_count"], 3)
        job = self.link.submit(reviewed=review)
        self.assertEqual(job.wait(10)["state"], "returning")
        self.assertEqual({f["path"] for f in job.status()["inputs"]}, {"data.txt", "main.py", SCRIPT})
        out = self.link.collect(job.id)
        self.assertEqual(out, self.project / RESULTS / job.id)
        self.assertEqual((out / "files/results/data.txt").read_text(), "42")
        self.assertFalse((out / "files/other.txt").exists())
        self.assertIn("linked_started", (out / "stdout.log").read_text())
        self.assertTrue(job.verify_results()["ok"])
        with self.assertRaisesRegex(ApiError, "use_linked_folder"):
            job.draft()
        self.assertEqual(self.link.inspect()["report"]["file_count"], 3)

    def test_scratch_estimate_uses_allowlist_and_exact_half_mb_boundary_offline(self):
        self.init(resources={"scratch_mb": 1})
        original = self.link.config.read_bytes()
        size = sum((self.project/name).stat().st_size for name in ("main.py", SCRIPT))
        payload = self.project/"data.txt"
        payload.write_bytes(b"x" * (MIB//2 - size))
        (self.project/"ignored.txt").write_bytes(b"x" * MIB)
        offline = LinkedFolder(None, self.project)
        with mock.patch.object(self.client, "request", side_effect=AssertionError), \
                mock.patch("scs.linked.digest", side_effect=AssertionError):
            first = offline.scratch_plan(output_mb=20, extra_mb=4)
            self.assertEqual(first["kind"], "template_python")
            self.assertEqual(first["input_bytes"], MIB//2)
            self.assertEqual(first["working_copy_bytes"], MIB//2)
            self.assertEqual(first["minimum_scratch_mb"], 1)
            self.assertEqual(first["suggested_mb"], 45)
            self.assertEqual(first["shortfall_mb"], 44)
            self.assertEqual(offline.scratch_plan(output_mb=20, extra_mb=4, direct_output=True)["suggested_mb"], 25)
            with payload.open("ab") as stream:
                stream.write(b"x")
            self.assertEqual(offline.scratch_plan(output_mb=20, extra_mb=4)["suggested_mb"], 46)
        self.assertEqual(self.link.config.read_bytes(), original)
        self.assertFalse(self.link.result_dir.exists())
        self.assertFalse(self.client.queue())
        for key in (str(self.project), "main.py", SCRIPT, "data.txt", self.client.token):
            self.assertNotIn(key, json.dumps(first))

    def test_scratch_estimate_only_knows_unmodified_template_and_valid_inputs(self):
        self.init(return_files=[])
        script = self.project / SCRIPT
        original = script.read_bytes()
        script.write_bytes(original.replace(b"\n", b"\r\n"))
        plan = self.link.scratch_plan(output_mb=6)
        self.assertEqual(plan["kind"], "template_python")
        self.assertEqual(plan["output_copies"], 1)
        script.write_bytes(original.replace(b"copytree", b"workcopy"))
        plan = self.link.scratch_plan(output_mb=6)
        self.assertEqual(plan["kind"], "custom_python")
        self.assertEqual(self.link.inspect(output_mb=6)["scratch_plan"], plan)
        self.assertIsNone(plan["working_copy_bytes"])
        for params in ({"output_mb": True}, {"extra_mb": -1}, {"output_mb": 1.5}, {"direct_output": 1}):
            with self.subTest(params=params), self.assertRaises(Problem):
                self.link.scratch_plan(**params)
        (self.project/"data.txt").unlink()
        with self.assertRaisesRegex(Problem, "linked_file_missing_or_duplicate"):
            self.link.scratch_plan()
        self.assertEqual(self.client.queue(), [])

    def test_scratch_estimate_does_not_change_admission_or_disclose_predictions(self):
        self.init(resources={"scratch_mb": 2})
        with mock.patch.object(self.client, "request", wraps=self.client.request) as send:
            preview = self.link.inspect(output_mb=87, extra_mb=13)
        self.assertEqual(preview["report"]["state"], "ready")
        self.assertEqual(preview["scratch_plan"]["suggested_mb"], 188)
        self.assertEqual(preview["scratch_plan"], self.link.scratch_plan(output_mb=87, extra_mb=13))
        body, = [c.args[2] for c in send.call_args_list if c.args[1] == "/v1/preflight"]
        self.assertEqual(set(body), {"software", "version", "mode", "resources", "toolboxes",
                                     "estimated_seconds", "file_count", "input_bytes"})
        self.assertEqual(body["resources"], {"scratch_mb": 2})
        self.assertEqual(preview["spec"], self.link.inspect()["spec"])
        self.assertFalse(self.client.queue())
        self.assertFalse(self.client.pending_operations())
        with (self.project/"data.txt").open("ab") as stream:
            stream.write(b"x"*MIB)
        blocked = self.link.inspect()
        self.assertEqual(blocked["report"]["reason"], "inputs_exceed_half_scratch_budget")
        self.assertEqual(blocked["report"]["minimum_scratch_mb"], blocked["scratch_plan"]["minimum_scratch_mb"])
        with self.assertRaisesRegex(Problem, "inputs_exceed_half_scratch_budget"):
            self.link.submit(reviewed=blocked)
        self.assertFalse(self.client.queue())

    def test_offline_estimate_cli_never_creates_device_or_accepts_submission_flags(self):
        self.init()
        state = self.base / "offline-device"
        env = dict(os.environ, SCS_CLIENT_STATE_DIR=str(state), SCS_PRIVATE_DIR=str(self.base/"private"))
        command = [sys.executable, "-B", "-m", "scs", "link"]
        options = [str(self.project), "--output-mb", "25", "--extra-mb", "9", "--direct-output"]
        run = subprocess.run([*command, "estimate", *options], env=env, capture_output=True, timeout=10)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(json.loads(run.stdout), self.link.scratch_plan(output_mb=25, extra_mb=9, direct_output=True))
        run = subprocess.run([*command, "submit", *options], env=env, capture_output=True, timeout=10)
        self.assertEqual(run.returncode, 2)
        self.assertIn(b"only apply to link estimate", run.stderr)
        self.assertFalse(state.exists())
        self.assertFalse((self.base/"private").exists())
        self.assertFalse(self.client.queue())

    def large_outputs(self):
        (self.project / "main.py").write_text(
            "from pathlib import Path\n"
            "Path('results').mkdir()\n"
            f"Path('results/data.bin').write_bytes(b'Z' * {2*CHUNK + 97})\n"
            "Path('results/empty.bin').touch()\n")
        self.init()

    def test_multichunk_and_empty_files_report_only_counts_then_reuse_verified_result(self):
        self.large_outputs()
        events = []
        target = self.link.run(timeout=15, progress=events.append)
        expected = sum(p.stat().st_size for p in target.rglob("*") if p.is_file())
        self.assertGreater(expected, 2 * CHUNK)
        self.assertEqual((target/"files/results/empty.bin").stat().st_size, 0)
        self.assertEqual(events[0]["phase"], "checking")
        self.assertEqual([e["phase"] for e in events[-2:]], ["confirming", "complete"])
        self.assertTrue(any(e["phase"] == "receiving" and CHUNK <= e["ready_bytes"] < expected for e in events))
        for e in events:
            self.assertEqual(set(e), {"job_id", "phase", "ready_bytes", "total_bytes",
                                      "transferred_bytes", "verified_files", "total_files"})
            self.assertEqual(e["job_id"], target.name)
            self.assertEqual(e["total_bytes"], expected)
            self.assertLessEqual(e["transferred_bytes"], e["ready_bytes"])
            self.assertLessEqual(e["ready_bytes"], expected)
        for field in ("ready_bytes", "verified_files", "transferred_bytes"):
            self.assertEqual([e[field] for e in events], sorted(e[field] for e in events))
        self.assertEqual(events[-1]["transferred_bytes"], expected)
        self.assertEqual(events[-1]["verified_files"], events[-1]["total_files"])
        reused = []
        self.assertEqual(self.link.collect(target.name, progress=reused.append), target)
        self.assertEqual(reused[-1]["ready_bytes"], expected)
        self.assertEqual(reused[-1]["transferred_bytes"], 0)
        self.assertEqual(reused[-1]["phase"], "complete")

    def test_progress_observer_failure_never_interrupts_delivery(self):
        self.init()
        observer = mock.Mock(side_effect=RuntimeError("display closed"))
        target = self.link.run(timeout=12, progress=observer)
        observer.assert_called_once()
        self.assertTrue(self.client.job(target.name).verify_results()["ok"])
        self.assertFalse(self.client.pending_operations())

    def test_corrupt_transfer_never_reports_complete_or_acknowledges(self):
        self.init()
        job = self.link.submit()
        status = job.wait(12)
        index = next(i for i, f in enumerate(status["outputs"]) if f["path"].endswith("data.txt"))
        send = self.client.request
        def corrupt(method, path, *args, **kwargs):
            result = send(method, path, *args, **kwargs)
            if f"/outputs/{index}?" in path:
                return b"X" * len(result)
            return result
        events = []
        with mock.patch.object(self.client, "request", side_effect=corrupt):
            with self.assertRaisesRegex(ApiError, "result_whole_sha256_mismatch"):
                self.link.collect(job.id, progress=events.append)
        self.assertEqual(events[-1]["phase"], "verifying")
        self.assertEqual(events[-1]["verified_files"], index)
        self.assertEqual(job.status()["state"], "returning")
        self.assertEqual(self.client.recover("download", job.id), self.link.result_dir/job.id)
        self.assertTrue(job.verify_results()["ok"])

    def test_custom_adapter_and_return_rules(self):
        script = self.project / SCRIPT
        script.write_text("import os\nfrom pathlib import Path\nPath(os.environ['SCS_OUTPUT_DIR'],'own.txt').write_text('ok')\n")
        original = digest(script)
        self.init()
        self.assertEqual(digest(script), original)
        out = self.link.run(timeout=10)
        self.assertEqual((out / "own.txt").read_text(), "ok")
        with self.assertRaisesRegex(Problem, "link_file_exists"):
            self.init()

    def test_failure_returns_partial_output_and_private_diagnostics(self):
        self.init(arguments=["fail"], return_files=["results/*.txt"])
        out = self.link.run(timeout=10)
        self.assertIn("synthetic_failure", (out / "stderr.log").read_text())
        self.assertEqual(read_json(out / "scs-error.json")["reason"], "solver_exit_nonzero")
        self.assertEqual((out / "files/results/data.txt").read_text(), "42")
        self.assertEqual(self.client.job(out.name).status()["state"], "failed")
        self.assertTrue(self.client.job(out.name).verify_results()["ok"])

    def test_reject_private_missing_or_escaping_inputs_and_stale_plan(self):
        for path in (".env", "../file", RESULTS + "/old.txt", "folder/../file", "data.txt.key", "admin.json"):
            with self.subTest(path=path), self.assertRaises(Problem):
                self.link.initialize("main.py", files=[path])
        self.init()
        review = self.link.inspect()
        (self.project / "data.txt").write_text("23")
        with self.assertRaisesRegex(Problem, "linked_project_changed"):
            self.link.submit(reviewed=review)
        self.assertFalse(self.client.queue())
        data = read_json(self.link.config)
        data["return_files"] = ["../*"]
        atomic_json(self.link.config, data)
        with self.assertRaisesRegex(Problem, "invalid_link_config"):
            self.link.inspect()

    def test_retry_uses_selected_manifest_and_same_id_with_unrelated_changes(self):
        self.init()
        key = str(uuid.uuid4())
        original = self.client.request
        def cutoff(method, path, *args, **kwargs):
            if path == "/v1/jobs":
                raise ApiError("connection_unavailable", 503)
            return original(method, path, *args, **kwargs)
        with mock.patch.object(self.client, "request", side_effect=cutoff), mock.patch("scs.sdk.time.sleep"):
            with self.assertRaisesRegex(ApiError, "connection_unavailable"):
                self.link.submit(job_id=key)
        (self.project / "ignored.txt").write_text("different")
        job = self.client.recover("upload", key)
        self.assertEqual(job.wait(10)["state"], "returning")
        self.assertEqual(len(self.client.queue()), 1)
        with self.assertRaisesRegex(Problem, "linked_job_mismatch"):
            self.client.link(self.base).collect(job.id)
        self.assertTrue(self.link.collect(job.id).is_dir())

    def test_cli_uses_same_credentials_and_manifest(self):
        connection = self.base / "profile.json"
        atomic_json(connection, {"url": self.client.url, "token": self.client.token})
        env = dict(os.environ, SCS_CLIENT_STATE_DIR=str(self.base / "cli-state"))
        def command(action, *extra):
            run = subprocess.run([sys.executable, "-B", "-m", "scs", "link", action, str(self.project),
                                  "--credentials", str(connection), *extra], env=env,
                                 capture_output=True, text=True, timeout=20)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertNotIn(self.client.token, run.stdout)
            return run.stdout
        command("init", "--entry", "main.py", "--file", "data.txt")
        self.assertEqual(json.loads(command("check"))["file_count"], 3)
        estimate = json.loads(command("check", "--output-mb", "25"))["scratch_plan"]
        self.assertEqual(estimate, self.link.scratch_plan(output_mb=25))
        report = json.loads(command("run").splitlines()[-1])
        self.assertEqual(report["state"], "completed")
        self.assertTrue((self.project / report["folder"] / "files/results/data.txt").exists())

    def test_matlab_link_uses_function_name_and_declared_parameters(self):
        (self.project / "example.m").write_text("function x = example(a)\nx = a * 2;\nend")
        self.link.initialize("example.m", params={"call": "function", "args": [2]})
        review = self.link.inspect()
        self.assertEqual(review["spec"]["params"], {"entry": "example", "call": "function", "args": [2]})
        self.assertEqual(review["report"]["reason"], "adapter_disabled")
        self.assertEqual(review["scratch_plan"]["kind"], "solver")
        self.assertIsNone(review["scratch_plan"]["working_copy_bytes"])
        self.assertEqual(self.client.queue(), [])

    def test_offline_repair_renamed_files_preserves_settings_and_adapter(self):
        self.link.initialize("main.py", files=["data.txt", "ignored.txt"], arguments=["ok"],
                             return_files=["results/*.txt"], estimated_seconds=125)
        original = self.link.settings()
        adapter = digest(self.project / SCRIPT)
        (self.project / "main.py").rename(self.project / "renamed.py")
        (self.project / "data.txt").rename(self.project / "input file.txt")
        (self.project / "ignored.txt").rename(self.project / "old file.txt")
        with mock.patch.object(self.client, "request", side_effect=AssertionError("network access")):
            review = self.link.diagnose()
            self.assertFalse(review["ready"])
            self.assertEqual([i["role"] for i in review["missing"]], ["entry", "dependency", "dependency"])
            self.assertNotIn(str(self.project), json.dumps(review))
            with self.assertRaisesRegex(Problem, "linked_file_missing_or_duplicate"):
                self.link.submit()
            result = self.link.repair({"main.py": "renamed.py", "data.txt": "input file.txt"},
                                      remove=["ignored.txt"], revision=review["revision"])
        self.assertTrue(result["ready"])
        self.assertEqual(self.link.settings(), dict(original, entry="renamed.py",
                         files=["renamed.py", "input file.txt", SCRIPT]))
        self.assertEqual(digest(self.project / SCRIPT), adapter)
        self.assertTrue((self.project / "old file.txt").exists())
        self.assertEqual(self.client.queue(), [])

    def test_repair_rejects_incomplete_incompatible_and_unsafe_choices(self):
        self.init()
        original = self.link.config.read_bytes()
        (self.project / "main.py").rename(self.project / "other.py")
        (self.project / "data.txt").rename(self.project / "other.txt")
        (self.project / "model.fsp").write_bytes(b"placeholder")
        revision = self.link.diagnose()["revision"]
        for changes, removed in [
                ({"main.py": "other.py"}, []), ({}, ["main.py", "data.txt"]),
                ({"main.py": "model.fsp"}, ["data.txt"]), ({"main.py": "other.py", "data.txt": ".env"}, []),
                ({"main.py": "other.py", "data.txt": "../outside.txt"}, []),
                ({"main.py": "other.py", "data.txt": SCRIPT}, []),
                ({"main.py": "other.py", "data.txt": "other.txt"}, ["data.txt"]),
                ({"main.py": "other.py", "data.txt": "unknown.txt"}, []),
                ({"main.py": "other.py", "data.txt": RESULTS + "/out.txt"}, [])]:
            with self.subTest(changes=changes), self.assertRaises(Problem):
                self.link.repair(changes, remove=removed, revision=revision)
            self.assertEqual(self.link.config.read_bytes(), original)
        data = read_json(self.link.config)
        for invalid in (".env", "../secret", "MAIN.py", "admin.json"):
            atomic_json(self.link.config, dict(data, files=[*data["files"], invalid]))
            with self.assertRaises(Problem):
                self.link.diagnose()

    def test_repair_rechecks_revision_and_missing_set_before_write(self):
        self.init()
        (self.project / "data.txt").rename(self.project / "different.txt")
        old = self.link.diagnose()["revision"]
        atomic_json(self.link.config, dict(read_json(self.link.config), name="external edit"))
        with self.assertRaisesRegex(Problem, "link_repair_stale"):
            self.link.repair({"data.txt": "different.txt"}, revision=old)
        fresh = self.link.diagnose()["revision"]
        snapshot = self.link.config.read_bytes()
        (self.project / "data.txt").write_text("restored")
        with self.assertRaisesRegex(Problem, "link_repair_stale"):
            self.link.repair({"data.txt": "different.txt"}, revision=fresh)
        self.assertEqual(self.link.config.read_bytes(), snapshot)
        self.assertEqual(self.link.settings()["name"], "external edit")

    def test_missing_adapter_is_never_recreated_or_replaced(self):
        script = self.project / SCRIPT
        script.write_text("print('custom')")
        self.init()
        script.rename(self.project / "backup.py")
        report = self.link.diagnose()
        self.assertEqual(report["missing"], [{"path": SCRIPT, "role": "adapter"}])
        with self.assertRaisesRegex(Problem, "link_restore_adapter"):
            self.link.repair({SCRIPT: "backup.py"}, revision=report["revision"])
        self.assertFalse(script.exists())
        (self.project / "backup.py").rename(script)
        self.assertTrue(self.link.diagnose()["ready"])
        self.assertEqual(script.read_text(), "print('custom')")

    def test_cli_diagnose_and_repair_do_not_require_a_connection(self):
        self.init()
        (self.project / "main.py").rename(self.project / "run job.py")
        private = self.base / "unused"
        def command(action, code, *params):
            result = subprocess.run([sys.executable, "-B", "-m", "scs", "link", action, str(self.project), *params],
                                    env=dict(os.environ, SCS_PRIVATE_DIR=str(private), SCS_CLIENT_STATE_DIR=str(private)),
                                    capture_output=True, text=True, timeout=12)
            self.assertEqual(result.returncode, code, result.stderr)
            return json.loads(result.stdout)
        report = command("diagnose", 2)
        self.assertEqual(report["missing"], [{"path": "main.py", "role": "entry"}])
        done = command("repair", 0, "--revision", report["revision"], "--replace", "main.py", "run job.py")
        self.assertTrue(done["ready"])
        self.assertFalse(private.exists())
        self.assertEqual(self.client.queue(), [])
        invalid = subprocess.run([sys.executable, "-B", "-m", "scs", "link", "submit", str(self.project),
                                  "--remove", "data.txt", "--credentials", str(self.server / "client.json")],
                                 env=dict(os.environ, SCS_PRIVATE_DIR=str(private), SCS_CLIENT_STATE_DIR=str(private)),
                                 capture_output=True, text=True, timeout=12)
        self.assertEqual(invalid.returncode, 2)
        self.assertIn("only apply to link repair", invalid.stderr)
        self.assertFalse(private.exists())

    def test_hidden_repair_after_restart_then_submit_same_project(self):
        from scs.linked_ui import RepairDialog
        self.link.initialize("main.py", files=["data.txt", "ignored.txt"])
        panel = self.window().linked
        panel.populate(self.link)
        with mock.patch("scs.linked_ui.messagebox.askyesno", return_value=True):
            panel.submit.invoke()
            self.until(lambda: self.delivered(panel.identifier))
        original = panel.identifier
        (self.project / "main.py").rename(self.project / "run.py")
        (self.project / "ignored.txt").rename(self.project / "not needed.txt")
        panel.reset()
        self.assertEqual(panel.identifier, original)
        self.assertEqual(panel.submit["text"], "修复清单…")
        self.assertTrue(panel.buttons[3].instate(["!disabled"]))
        self.assertEqual(sum("missing" in panel.files.item(k, "tags") for k in panel.files.get_children()), 2)
        with mock.patch.object(RepairDialog, "grab_set", lambda w: w.withdraw()):
            panel.submit.invoke()
            dialog = next(w for w in panel.winfo_children() if isinstance(w, RepairDialog))
            self.assertTrue(dialog.remove.instate(["disabled"]))
            with mock.patch("scs.linked_ui.filedialog.askopenfilename", return_value=str(self.project / "run.py")):
                dialog.replace.invoke()
            self.assertTrue(dialog.save.instate(["disabled"]))
            dialog.table.selection_set("1")
            dialog.select()
            dialog.remove.invoke()
            dialog.undo.invoke()
            self.assertTrue(dialog.save.instate(["disabled"]))
            dialog.remove.invoke()
            dialog.save.invoke()
            self.assertFalse(dialog.winfo_exists())
        self.assertEqual(self.link.settings()["files"], ["run.py", "data.txt", SCRIPT])
        self.assertEqual(panel.submit["text"], "检查并提交…")
        self.assertEqual(len(self.client.queue()), 1)
        with mock.patch("scs.linked_ui.messagebox.askyesno", return_value=True):
            panel.submit.invoke()
            self.until(lambda: panel.identifier != original and self.delivered(panel.identifier))
        for key in (original, panel.identifier):
            self.assertTrue(self.client.job(key).verify_results()["ok"])
            self.assertEqual((self.link.result_dir / key / "files/results/data.txt").read_text(), "42")

    def test_hidden_recheck_restores_without_submitting_or_overwriting(self):
        from scs.linked_ui import RepairDialog
        self.init()
        panel = self.window().linked
        panel.populate(self.link)
        original = self.link.config.read_bytes()
        script = self.project / SCRIPT
        saved = self.project / "saved.py"
        script.rename(saved)
        with mock.patch.object(RepairDialog, "grab_set", lambda w: w.withdraw()):
            panel.submit.invoke()
            dialog = next(w for w in panel.winfo_children() if isinstance(w, RepairDialog))
            self.assertTrue(dialog.replace.instate(["disabled"]))
            self.assertTrue(dialog.save.instate(["disabled"]))
            self.assertIn("scs_adapter.py", dialog.note.get())
            saved.rename(script)
            dialog.reload.invoke()
        self.assertEqual(panel.submit["text"], "检查并提交…")
        self.assertEqual(self.client.queue(), [])
        self.assertEqual(original, self.link.config.read_bytes())
        self.assertFalse(self.errors, self.errors)

    def test_hidden_scratch_planner_handles_drafts_rechecks_and_applies_only_on_save(self):
        self.link.initialize("main.py", resources={"scratch_mb": 1})
        original = self.link.config.read_bytes()
        panel = self.window().linked
        panel.populate(self.link)
        top = panel.settings()
        top.withdraw()
        planner = top.planner
        with mock.patch("scs.linked_ui.filedialog.askopenfilenames", return_value=[str(self.project / "data.txt")]):
            top.add_files.invoke()
        planner.master.select(planner)
        self.until(lambda: planner.plan)
        planner.output.set("bad")
        planner.refresh.invoke()
        self.assertTrue(planner.apply.instate(["disabled"]))
        planner.output.set("25")
        planner.refresh.invoke()
        self.assertEqual(planner.plan["suggested_mb"], 59)
        planner.direct.set(True)
        self.assertTrue(planner.apply.instate(["disabled"]))
        planner.refresh.invoke()
        self.assertEqual(planner.plan["suggested_mb"], 34)
        planner.direct.set(False)
        planner.refresh.invoke()
        (self.project/"data.txt").write_bytes(b"T" * MIB)
        planner.apply.invoke()
        self.assertIn("有变化", planner.note.get())
        self.assertEqual(planner.scratch.get(), "1")
        planner.apply.invoke()
        self.assertEqual(planner.scratch.get(), "61")
        self.assertTrue(planner.apply.instate(["disabled"]))
        self.assertEqual(self.link.config.read_bytes(), original)
        (self.project/"data.txt").write_text("21")
        top.save.invoke()
        self.assertEqual(self.link.settings()["resources"], {"scratch_mb": 61})
        self.assertIn("data.txt", self.link.settings()["files"])
        self.assertEqual(self.link.settings()["local_quota_mb"], 4096)
        self.assertFalse(self.client.queue())
        review = self.link.inspect()
        self.assertEqual(review["report"]["requested"]["scratch_mb"], 61)
        target = self.link.run(timeout=12, reviewed=review)
        self.assertEqual((target/"files/results/data.txt").read_text(), "42")
        self.assertTrue(self.client.job(target.name).verify_results()["ok"])

    def test_hidden_scratch_planner_does_not_reduce_budget_or_overwrite_concurrent_edits(self):
        self.init()
        panel = self.window().linked
        panel.populate(self.link)
        top = panel.settings()
        top.withdraw()
        planner = top.planner
        planner.master.select(planner)
        self.until(lambda: planner.plan)
        self.assertTrue(planner.apply.instate(["disabled"]))
        self.assertEqual(planner.scratch.get(), "64")
        planner.output.set("80")
        planner.refresh.invoke()
        self.assertTrue(planner.apply.instate(["!disabled"]))
        atomic_json(self.link.config, dict(self.link.settings(), name="external"))
        planner.apply.invoke()
        self.assertIsNone(planner.plan)
        self.assertEqual(planner.scratch.get(), "64")
        top.save.invoke()
        self.assertTrue(top.winfo_exists())
        self.assertEqual(self.link.settings()["name"], "external")
        top.destroy()
        self.assertFalse(self.client.queue())

    def test_hidden_project_settings_adds_dependencies_and_preserves_reviews(self):
        import tkinter as tk
        class Hidden(tk.Toplevel):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self.withdraw()
        self.link.initialize("main.py")
        panel = self.window().linked
        panel.populate(self.link)
        with mock.patch.object(tk, "Toplevel", Hidden):
            top = panel.settings()
            with mock.patch("scs.linked_ui.filedialog.askopenfilenames", return_value=[str(self.project / "data.txt")]):
                top.add_files.invoke()
            top.rules["arguments"].insert("1.0", "fail")
            top.rules["return_files"].delete("1.0", "end")
            top.rules["return_files"].insert("1.0", "results/*.txt")
            top.save.invoke()
            self.assertFalse(self.errors, self.errors)
            self.assertFalse(top.winfo_exists())
            self.assertEqual(self.link.settings()["files"], ["main.py", SCRIPT, "data.txt"])
            self.assertEqual(self.link.settings()["arguments"], ["fail"])
            self.assertEqual(self.link.settings()["return_files"], ["results/*.txt"])
            again = panel.settings()
            atomic_json(self.link.config, dict(self.link.settings(), name="changed externally"))
            again.save.invoke()
            self.assertTrue(again.winfo_exists())
            self.assertEqual(self.link.settings()["name"], "changed externally")
            again.destroy()
        self.assertFalse(self.client.queue())

    def test_hidden_link_panel_download_and_ack_are_separate_stages(self):
        self.large_outputs()
        ui = self.window()
        panel = ui.linked
        panel.populate(self.link)
        send = self.client.request
        chunk, ack = threading.Event(), threading.Event()
        def pause(method, path, *args, **kwargs):
            if "/outputs/" in path and path.endswith(f"offset={CHUNK}"):
                if not chunk.wait(18):
                    raise TimeoutError()
            if path.endswith("/ack") and not ack.wait(18):
                raise TimeoutError()
            return send(method, path, *args, **kwargs)
        with mock.patch.object(self.client, "request", side_effect=pause), \
                mock.patch("scs.linked_ui.messagebox.askyesno", return_value=True):
            try:
                panel.submit.invoke()
                self.until(lambda: ui.transfer and ui.transfer["transferred_bytes"] >= CHUNK)
                key = panel.identifier
                self.assertEqual(ui.downloading, key)
                self.assertIn("回传中", panel.detail.get())
                self.assertIn("本次接收", ui.table.set(key, "action"))
                self.assertTrue(0 < panel.transfer_bar["value"] < 100)
                self.assertTrue(panel.transfer_bar.grid_info())
                self.assertFalse(self.delivered(key))
                chunk.set()
                self.until(lambda: "等待服务确认" in panel.detail.get())
                self.assertEqual(panel.transfer_bar["value"], 100)
                self.assertFalse(self.delivered(key))
                self.assertIn("100%", panel.detail.get())
            finally:
                chunk.set()
                ack.set()
            self.until(lambda: self.delivered(key))
        self.assertFalse(panel.transfer_bar.grid_info())
        self.assertIn("回传完成", panel.detail.get())
        self.assertIsNone(ui.transfer)

    def test_hidden_recovery_preserves_failed_delivery_and_reuses_local_bytes(self):
        self.init(arguments=["fail"])
        job = self.link.submit()
        self.assertEqual(job.wait(12)["state"], "failed")
        send = self.client.request
        def drop_ack(method, path, *args, **kwargs):
            if path.endswith("/ack"):
                raise ApiError("connection_unavailable", 503)
            return send(method, path, *args, **kwargs)
        events = []
        with mock.patch.object(self.client, "request", side_effect=drop_ack):
            with self.assertRaisesRegex(ApiError, "connection_unavailable"):
                self.link.collect(job.id, progress=events.append)
        self.assertEqual(events[-1]["phase"], "confirming")
        ui = self.window()
        ui.destinations.set(job.id, result=str(self.link.result_dir), quota=64,
                            project=str(self.project), linked=True, auto=False)
        ui.linked.populate(self.link)
        self.until(lambda: ui.recovery.selected())
        with mock.patch("scs.recovery_ui.messagebox.askyesno", return_value=True), \
                mock.patch.object(self.client, "request", wraps=send) as calls:
            ui.recovery.retry.invoke()
            self.until(lambda: self.delivered(job.id))
            self.assertFalse(any("/outputs/" in c.args[1] for c in calls.call_args_list))
        self.assertIn("报错文件已取回", ui.linked.detail.get())
        self.assertEqual(ui.destinations.items[job.id]["delivery_state"], "failed")
        self.assertTrue(job.verify_results()["ok"])

    def test_hidden_link_panel_success_error_and_stored_folder(self):
        self.init()
        ui = self.window()
        panel = ui.linked
        panel.populate(self.link)
        self.assertEqual(len(panel.files.get_children()), 3)
        with mock.patch("scs.linked_ui.messagebox.askyesno", return_value=True):
            panel.submit.invoke()
            self.until(lambda: self.delivered(panel.identifier))
            first = panel.identifier
            self.assertIn("回传完成", panel.detail.get())
            changed = self.link.settings()
            changed["arguments"] = ["fail"]
            atomic_json(self.link.config, changed)
            panel.submit.invoke()
            self.until(lambda: panel.identifier != first and self.delivered(panel.identifier))
        self.assertIn("报错文件已取回", panel.detail.get())
        self.assertTrue((self.link.result_dir / panel.identifier / "scs-error.json").is_file())
        latest = panel.identifier
        self.until(lambda: len(panel.history.get_children()) == 2)
        self.assertEqual(panel.history.get_children(), (latest, first))
        panel.history.selection_set(first)
        self.until(lambda: panel.identifier == first)
        self.assertIn("回传完成", panel.detail.get())
        panel.history.selection_set(latest)
        self.until(lambda: panel.identifier == latest)
        self.assertIn("报错文件已取回", panel.detail.get())
        panel.reset()
        self.assertEqual(panel.identifier, latest)
        self.assertTrue(panel.buttons[3].instate(["!disabled"]))
        self.assertEqual(len(self.client.queue()), 2)

    def window(self, presets=None):
        try:
            import tkinter as tk
            root = tk.Tk()
        except ImportError:
            self.skipTest("Tk unavailable")
        except tk.TclError:
            self.skipTest("Display unavailable")
        from scs.gui import Window
        root.withdraw()
        self.errors = []
        root.report_callback_exception = lambda _, e, tb: self.errors.append(e)
        self.ui = Window(root, settings=self.base / "ui.json", client=self.client, presets=presets)
        self.addCleanup(self.ui.close)
        self.until(lambda: self.ui.catalog)
        return self.ui

    def delivered(self, key):
        return key and self.ui.destinations.items.get(key, {}).get("delivered")

    def until(self, condition):
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            self.ui.root.update()
            if self.errors:
                raise self.errors[0]
            if condition():
                return
            time.sleep(0.03)
        self.fail(self.ui.notice.get())

    def test_local_editor_does_not_allocate_server_gui_then_batch_returns_verified_model(self):
        (self.project / "input/model").mkdir(parents=True)
        source = self.project / "input/model/model.json"
        atomic_json(source, {"length": 1, "source": 1, "points": 51})
        ui = self.window({"交互模型": {"project_dir": self.project}})
        import tkinter as tk
        class Hidden(tk.Toplevel):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self.withdraw()
        panel = ui.linked
        with mock.patch.object(tk, "Toplevel", Hidden):
            panel.example.invoke()
            self.until(lambda: any(isinstance(w, Hidden) for w in panel.winfo_children()))
            editor = next(w for w in panel.winfo_children() if isinstance(w, Hidden))
            self.assertEqual(self.client.queue(), [])
            editor.fields["length"].set("2")
            editor.save.invoke()
            self.assertEqual(read_json(source)["length"], 1)
            with mock.patch("scs.linked_ui.messagebox.askyesno", return_value=True):
                panel.submit.invoke()
                self.until(lambda: self.delivered(panel.identifier))
        job = self.client.job(panel.identifier)
        self.assertEqual(job.status()["mode"], "batch")
        self.assertTrue(panel.buttons[4].instate(["!disabled"]))
        self.assertAlmostEqual(read_json(job.local_result_dir() / "result.json")["center_grid_value"], 0.5)
        with mock.patch.object(self.client, "request", side_effect=AssertionError("offline")):
            new = job.copy_local_model(self.project)
            self.assertEqual(read_json(new)["length"], 2)
            atomic_json(new, {"length": 3, "source": 1, "points": 51})
            self.assertTrue(job.verify_results()["ok"])
            original = job.local_result_dir() / "model.json"
            atomic_json(original, {"length": 4, "source": 1, "points": 51})
            with self.assertRaisesRegex(Problem, "result_whole_sha256"):
                job.copy_local_model(self.project)

    def test_missing_native_artifact_cannot_be_success_and_unsafe_open_refused(self):
        for name, ext in (("fdtd", ".fsp"), ("mode", ".lms"), ("comsol", ".mph")):
            base = self.base / (name + ext)
            base.write_bytes(b"synthetic placeholder")
            target = working_copy(base, self.project)
            self.assertEqual(target.name, "model" + ext)
            with mock.patch("scs.model_files.os.startfile", create=True) as launch:
                if os.name == "nt":
                    open_native(target)
                    launch.assert_called_once_with(str(target), "open")
                with self.assertRaisesRegex(Problem, "unsupported_local_model"):
                    open_native(self.project / "main.py")
            with self.host.core.lock:
                job = dict(id=str(uuid.uuid4()), state="returning", software=name, mode="batch")
                folder = self.host.core.directory(job) / "output"
                folder.mkdir(parents=True)
                (folder / "stderr.log").touch()
                self.host.core.collect(job)
                self.assertEqual(job["reason"], "native_model_missing")
                self.assertEqual(job["state"], "failed")

    def test_hidden_review_uses_new_copy_in_same_linked_folder(self):
        import tkinter as tk
        class Hidden(tk.Toplevel):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self.withdraw()
        source = self.project / "model.json"
        atomic_json(source, {"length": 2, "source": 1, "points": 51})
        self.link.initialize("model.json", estimated_seconds=42, files=["data.txt"])
        panel = self.window().linked
        panel.populate(self.link)
        with mock.patch.object(tk, "Toplevel", Hidden), mock.patch("scs.linked_ui.messagebox.askyesno", return_value=True):
            panel.submit.invoke()
            self.until(lambda: self.delivered(panel.identifier))
            first = panel.identifier
            panel.buttons[4].invoke()
            self.until(lambda: panel.pending_copy)
            editor = next(w for w in panel.winfo_children() if isinstance(w, Hidden))
            editor.fields["length"].set("1")
            editor.save.invoke()
            panel.use_copy.invoke()
            self.assertFalse(self.errors, self.errors)
            self.assertEqual(len(self.client.queue()), 1)
            data = self.link.settings()
            self.assertTrue(data["entry"].startswith("models/local-"))
            self.assertEqual(data["files"], [data["entry"], "data.txt"])
            self.assertEqual(data["estimated_seconds"], 42)
            panel.submit.invoke()
            self.until(lambda: panel.identifier != first and self.delivered(panel.identifier))
        self.assertEqual(read_json(source)["length"], 2)
        for key, expected in ((first, 0.5), (panel.identifier, 0.125)):
            output = self.link.result_dir / key
            self.assertAlmostEqual(read_json(output / "result.json")["center_grid_value"], expected)
            self.assertTrue(self.client.job(key).verify_results()["ok"])
        with self.assertRaises(Problem):
            self.link.use_model_copy(self.link.result_dir / first / "model.json")

    def test_native_save_precedes_optional_exports_with_synthetic_session(self):
        for product, ext in (("fdtd", ".fsp"), ("mode", ".lms")):
            name = "model" + ext
            (self.project / name).write_bytes(b"synthetic")
            session = mock.MagicMock()
            session.layoutmode.return_value = 0
            session.findmodes.return_value = 2
            session.getresult.side_effect = KeyError("missing monitor")
            session.getdata.side_effect = KeyError("no optional data")
            module = mock.MagicMock()
            module.FDTD.return_value.__enter__.return_value = session
            module.MODE.return_value.__enter__.return_value = session
            out = self.base / product
            out.mkdir()
            with mock.patch.dict(sys.modules, {"lumapi": module, "numpy": mock.MagicMock()}), \
                    mock.patch.object(sys, "argv", ["bridge", product, str(self.project), str(out), "1", name]), \
                    mock.patch.object(sys, "stderr"):
                solver_bridge.main()
            calls = [c[0] for c in session.method_calls]
            self.assertEqual(calls[:4], ["load", "layoutmode", "switchtolayout", "run" if product=="fdtd" else "findmodes"])
            self.assertEqual(calls[4], "save")
            session.save.assert_called_once_with(str(out / name))
