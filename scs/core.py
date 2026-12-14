from __future__ import annotations

import copy
import hashlib
import hmac
import json
import math
import os
import re
import shutil
import signal
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

from . import config as configuration
from . import forecast
from . import model_files
from .common import MAX_FILE_BYTES
from . import preflight
from .common import ACTIVE, CHUNK, MIB, ROOT, Problem, atomic_json, child, digest, manifest, outside_checkout, positive, read_json, state_lock, submission_digest, tree_bytes
from .metrics import Metrics
from .neural import MAX_EPOCHS, checkpoint_info, continuation_inputs
from .policy import public_policy, review
from .winjob import JobObject
from . import __version__


class Core:
    def __init__(self, root: Path):
        self.root = outside_checkout(root)
        self.lockfile = state_lock(self.root)
        self.config = configuration.load(self.root)
        self.lock = threading.RLock()
        self.stop = threading.Event()
        self.processes = {}
        self.metrics = Metrics()
        self.db = sqlite3.connect(self.root / "scheduler.sqlite", check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, data TEXT NOT NULL)")
        self.db.execute("CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY AUTOINCREMENT, owner TEXT, job TEXT, state TEXT, at REAL)")
        self.db.execute("CREATE TABLE IF NOT EXISTS devices (owner TEXT, device TEXT, seen REAL, PRIMARY KEY(owner,device))")
        self.jobs = {row[0]: json.loads(row[1]) for row in self.db.execute("SELECT id,data FROM jobs")}
        self.pool = None
        if "pool" in self.config:
            from .pool import Pool, VERSION
            if self.config["pool"] != VERSION:
                raise Problem("unsupported_pool_version")
            self.pool = Pool(self)
        for job in self.jobs.values():
            if job["state"] == "running":
                # Windows closes the previous controller's Job Object on death.
                job.update(state="interrupted", reason="controller_restart_no_automatic_rerun", finished=time.time())
                if job["software"] == "neural-demo" and os.name == "nt":
                    self.collect(job)
                self.save(job)
            elif job["software"] == "neural-demo" and job["outputs"] and "training_checkpoint" not in job:
                # Upgrade previously collected jobs only while their actual checkpoint is retained.
                self.index_checkpoint(job)
                self.save(job)
        from .sessions import Sessions
        self.sessions = Sessions(self)
        self.thread = threading.Thread(target=self.loop, name="scs-scheduler", daemon=True)
        self.thread.start()

    def save(self, job):
        job["updated"] = time.time()
        self.db.execute("INSERT OR REPLACE INTO jobs VALUES (?,?)", (job["id"], json.dumps(job, allow_nan=False)))
        self.db.execute("INSERT INTO events(owner,job,state,at) VALUES (?,?,?,?)",
                        (job["owner"], job["id"], job["state"], job["updated"]))
        self.db.commit()

    def authenticate(self, token, device=None):
        hashed = hashlib.sha256(token.encode()).hexdigest()
        with self.lock:
            for name, user in self.config["users"].items():
                if hmac.compare_digest(hashed, user["token_sha256"]):
                    if device:
                        try:
                            uuid.UUID(device)
                        except ValueError:
                            raise Problem("invalid_device", 400)
                        self.db.execute("INSERT OR REPLACE INTO devices VALUES (?,?,?)", (name, device, time.time()))
                        self.db.commit()
                    return name
        raise Problem("unauthorized", 401)

    def admin(self, owner):
        if self.config["users"][owner]["role"] != "admin":
            raise Problem("admin_required", 403)

    def get(self, owner, job_id):
        job = self.jobs.get(job_id)
        if job is None or (job["owner"] != owner and self.config["users"][owner]["role"] != "admin"):
            raise Problem("job_not_found", 404)
        return job

    def directory(self, job):
        return self.root / "jobs" / job["id"]

    def usage(self):
        used = {k: 0 for k in self.config["capacity"]}
        licenses = {k: 0 for k in self.config["licenses"]}
        for job in self.jobs.values():
            if job["state"] != "expired":
                used["scratch_mb"] += job["resources"]["scratch_mb"]
            if job["state"] == "running":
                for key in ("cpu", "ram_mb", "gpu", "vram_mb"):
                    used[key] += job["resources"][key]
                for key, count in job["licenses"].items():
                    licenses[key] = licenses.get(key, 0) + count
        return used, licenses

    def verify_submission(self, owner, job_id, body):
        """Check a previous submission without returning parameters or reserving new resources."""
        with self.lock:
            job = self.get(owner, job_id)
            if job["owner"] != owner:
                raise Problem("job_not_found", 404)
            if job["state"] == "uploading" or any(k in job for k in ("continued_from", "reopened_from", "source_revision")):
                raise Problem("draft_special_job", 409)
            sha = body.get("sha256")
            if (set(body) != {"sha256"} or not isinstance(sha, str) or not re.fullmatch("[0-9a-f]{64}", sha)
                    or not hmac.compare_digest(sha, job["fingerprint"])):
                raise Problem("draft_record_mismatch", 409)
            adapter = self.config["adapters"].get(job["software"])
            if (not adapter or not adapter["enabled"] or job["version"] != adapter["version"]
                    or (job["mode"] == "interactive" and not adapter.get("interactive"))
                    or (job["mode"] == "batch" and adapter.get("interactive_only"))
                    or not set(job["toolboxes"]).issubset(adapter["toolboxes"])):
                raise Problem("draft_adapter_changed", 409)
            return {"verified": True, "resources": dict(job["resources"])}

    def _requirements(self, body):
        if self.pool and (body.get("software") != "model-solve" or body.get("mode") != "batch"
                          or body.get("version") != self.config["pool"]):
            raise Problem("pool_solver_only", 403)
        adapter = self.config["adapters"].get(body.get("software"))
        if not adapter or not adapter["enabled"]:
            raise Problem("adapter_disabled", 409)
        mode = body.get("mode", "batch")
        if mode not in {"batch", "interactive"}:
            raise Problem("invalid_mode")
        if mode == "interactive":
            if not adapter.get("interactive"):
                raise Problem("interactive_broker_not_configured", 409)
            from .window_stream import desktop_available
            if not desktop_available():
                raise Problem("interactive_desktop_unavailable", 409)
            if adapter.get("gui_executable_env") and not Path(os.environ.get(adapter["gui_executable_env"], "")).is_file():
                raise Problem("gui_executable_unavailable", 409)
        elif adapter.get("interactive_only"):
            raise Problem("adapter_requires_interactive_mode", 409)
        if body.get("version") != adapter["version"]:
            raise Problem("exact_version_required", 409)
        requested_tools = body.get("toolboxes", [])
        if not isinstance(requested_tools, list) or any(t not in adapter["toolboxes"] for t in requested_tools):
            raise Problem("toolbox_not_declared", 409)
        if adapter.get("executable_env") and not Path(os.environ.get(adapter["executable_env"], "")).is_file():
            raise Problem("adapter_executable_unavailable", 409)
        resources = preflight.DEFAULT_RESOURCES.copy()
        supplied = body.get("resources", {})
        if not isinstance(supplied, dict) or set(supplied) - set(resources):
            raise Problem("invalid_resources")
        resources.update(supplied)
        for key, value in resources.items():
            positive(value, key, 0 if key in {"gpu", "vram_mb"} else 1)
            if value > self.config["capacity"][key]:
                raise Problem("request_exceeds_capacity_" + key, 409)
        if resources["ram_mb"] < 64:
            raise Problem("ram_minimum_64_mb")
        if resources["gpu"] and not resources["vram_mb"]:
            raise Problem("gpu_requires_vram_request")
        if resources["gpu"] or resources["vram_mb"]:
            raise Problem("gpu_device_assignment_not_implemented", 409)
        if self.pool:
            from .pool import check_request
            check_request(resources)
        licenses = dict(adapter.get("interactive_licenses", adapter["licenses"]) if mode == "interactive" else adapter["licenses"])
        if mode == "interactive":
            # A full GUI can use every capability exposed in this adapter.
            requested_tools = list(adapter["toolboxes"])
        for tool in set(requested_tools):
            pool = adapter.get("toolbox_licenses", {}).get(tool)
            if not pool:
                raise Problem("toolbox_license_mapping_required", 409)
            licenses[pool] = licenses.get(pool, 0) + 1
        return adapter, mode, resources, licenses, requested_tools

    def _check_licenses(self, licenses):
        for key, count in licenses.items():
            if count > self.config["licenses"].get(key, 0):
                raise Problem("license_capacity_unavailable_" + key, 409)

    def _check_scratch(self, owner, resources, total):
        if total > resources["scratch_mb"] * MIB // 2:
            raise Problem("inputs_exceed_half_scratch_budget", 409)
        user_scratch = sum(j["resources"]["scratch_mb"] for j in self.jobs.values() if j["owner"] == owner and j["state"] != "expired")
        used, _ = self.usage()
        if user_scratch + resources["scratch_mb"] > self.config["users"][owner]["scratch_mb"]:
            raise Problem("user_scratch_quota", 409)
        if used["scratch_mb"] + resources["scratch_mb"] > self.config["capacity"]["scratch_mb"]:
            raise Problem("server_scratch_quota", 409)
        if shutil.disk_usage(self.root).free < resources["scratch_mb"] * MIB:
            raise Problem("scratch_disk_full", 409)

    def preflight(self, owner, body):
        """Snapshot current constraints without entering the job creation or scheduling paths."""
        preflight.check_summary(body)
        with self.lock:
            used, held = self.usage()
            account = self.account_usage()[owner]
            policy = self.config["policy"]
            free = {k: cap - used[k] for k, cap in self.config["capacity"].items()}
            report = {
                "checked_at": time.time(), "file_count": body["file_count"], "input_bytes": body["input_bytes"],
                "max_files": policy["max_files"], "max_job_seconds": policy["max_job_seconds"],
                "estimated_seconds": body["estimated_seconds"],
                "minimum_scratch_mb": preflight.minimum_scratch_mb(body["input_bytes"], pool=bool(self.pool)),
                "user_scratch_free_mb": account["scratch_mb"] - account["scratch_reserved_mb"],
                "free_slots": account["max_running"] - account["running"],
                "requested": {**preflight.DEFAULT_RESOURCES, **body["resources"]},
                "free": free, "licenses": {},
            }
            try:
                _, mode, resources, licenses, _ = self._requirements(body)
                report["licenses"] = {pool: {"requested": n, "free": self.config["licenses"].get(pool, 0) - held.get(pool, 0)}
                                      for pool, n in licenses.items()}
                self._check_licenses(licenses)
                if body["file_count"] > policy["max_files"]:
                    raise Problem("input_file_count_exceeded")
                self._check_scratch(owner, resources, body["input_bytes"])
            except Problem as error:
                return dict(report, state="blocked", reason=error.code)
            reason = self.waiting({"owner": owner, "mode": mode, "resources": resources, "licenses": licenses})
            return dict(report, state="waiting" if reason else "ready", reason=reason)

    def create(self, owner, body):
        with self.lock:
            try:
                job_id = str(uuid.UUID(body["id"]))
            except (ValueError, KeyError, TypeError, AttributeError):
                raise Problem("invalid_job_id")
            fingerprint = submission_digest(body)
            if job_id in self.jobs:
                job = self.get(owner, job_id)
                if job["fingerprint"] != fingerprint:
                    raise Problem("idempotency_conflict", 409)
                return self.view(job, owner)
            adapter, mode, resources, licenses, requested_tools = self._requirements(body)
            self._check_licenses(licenses)
            labels = preflight.labels(body)
            inputs = body.get("inputs", [])
            if not isinstance(inputs, list) or len(inputs) > self.config["policy"]["max_files"]:
                raise Problem("invalid_manifest")
            seen = set()
            for entry in inputs:
                path = child(self.root / "validation", entry["path"])
                key = entry["path"].casefold()
                if key in seen or any(key.startswith(p + "/") or p.startswith(key + "/") for p in seen):
                    raise Problem("duplicate_or_overlapping_path")
                seen.add(key)
                positive(entry["size"], "file_size", 0, MAX_FILE_BYTES)
                if not re.fullmatch("[a-f0-9]{64}", entry["sha256"]):
                    raise Problem("invalid_sha256")
            total = sum(e["size"] for e in inputs)
            self._check_scratch(owner, resources, total)
            estimated = positive(body.get("estimated_seconds", 10), "estimated_seconds", 1, 7 * 86400)
            params = preflight.parameters(body)
            if self.pool:
                self.pool.validate_job(owner, inputs, params, resources)
            previous = body.get("continued_from")
            if previous is not None:
                if (not isinstance(previous, dict) or set(previous) != {"job_id", "additional_epochs"}
                        or mode != "batch" or body["software"] != "neural-demo" or adapter["backend"] != "neural-demo"
                        or params or body.get("reopened_from") is not None):
                    raise Problem("invalid_training_source")
                prior = self.get(owner, str(uuid.UUID(previous["job_id"])))
                if (prior["owner"] != owner or prior["software"] != body["software"] or prior["version"] != body["version"]
                        or prior["state"] in ACTIVE or not prior.get("training_checkpoint")):
                    raise Problem("training_checkpoint_unavailable", 409)
                if inputs != continuation_inputs(prior) or requested_tools != prior["toolboxes"]:
                    raise Problem("training_source_mismatch", 409)
                start = prior["training_checkpoint"]["epoch"]
                target = start + positive(previous["additional_epochs"], "additional_epochs", 1, MAX_EPOCHS - start)
                params = dict(prior["params"], epochs=target, resume_checkpoint="checkpoint.json")
            parent = body.get("reopened_from")
            if parent is not None:
                if mode != "interactive" or not isinstance(parent, dict) or set(parent) != {"session_id", "revision_id"}:
                    raise Problem("invalid_revision_source")
                original = self.get(owner, str(uuid.UUID(parent["session_id"])))
                revision = original.get("revisions", {}).get(str(uuid.UUID(parent["revision_id"])))
                if original["owner"] != owner or original["mode"] != "interactive" or not revision:
                    raise Problem("revision_not_found", 404)
                if not revision["local_synced"]:
                    raise Problem("revision_not_synced_to_client", 409)
                # A retained manifest is sufficient even after the server copy expired.
                # commit() checks the actual uploaded bytes against these hashes.
                if (inputs != revision["manifest"] or params or original["software"] != body["software"]
                        or original["version"] != body["version"]):
                    raise Problem("revision_source_mismatch", 409)
                params = copy.deepcopy(original["params"])
                if adapter.get("gui_backend") == "lumerical":
                    params["entry"] = "model.fsp" if adapter["backend"] == "fdtd" else "model.lms"
            job = dict(labels, id=job_id, owner=owner, fingerprint=fingerprint, software=body["software"],
                       version=body["version"], mode=mode, resources=resources, licenses=licenses,
                       toolboxes=requested_tools, inputs=inputs, params=params, estimated_seconds=estimated,
                       state="uploading", created=time.time(), reason="awaiting_verified_inputs", outputs=[])
            if previous is not None:
                job["continued_from"] = {"job_id": prior["id"], "epoch": start, "target_epoch": target}
            if parent is not None:
                job["reopened_from"] = {"session_id": original["id"], "revision_id": revision["id"],
                                        "manifest_sha256": revision["manifest_sha256"]}
            for name in ("input", "output", "run"):
                (self.directory(job) / name).mkdir(parents=True, exist_ok=True)
            self.jobs[job_id] = job
            self.save(job)
            return self.view(job, owner)

    def offsets(self, job):
        return [(child(self.directory(job) / "input", e["path"]).stat().st_size
                 if child(self.directory(job) / "input", e["path"]).exists() else 0) for e in job["inputs"]]

    def upload(self, owner, job_id, index, offset, data):
        with self.lock:
            job = self.get(owner, job_id)
            if job["state"] != "uploading":
                raise Problem("not_uploading", 409)
            if not 0 <= index < len(job["inputs"]):
                raise Problem("file_not_found", 404)
            entry = job["inputs"][index]
            path = child(self.directory(job) / "input", entry["path"])
            current = path.stat().st_size if path.exists() else 0
            if offset != current:
                raise Problem("offset_conflict", 409)
            if len(data) > CHUNK or current + len(data) > entry["size"]:
                raise Problem("chunk_exceeds_manifest", 413)
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("ab") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            # Persist activity, not local path or body in logs.
            self.save(job)
            return {"offset": current + len(data)}

    def commit(self, owner, job_id):
        with self.lock:
            job = self.get(owner, job_id)
            if job["state"] != "uploading":
                return self.view(job, owner)
            for entry in job["inputs"]:
                path = child(self.directory(job) / "input", entry["path"])
                if entry["size"] == 0 and not path.exists():
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.touch()
                if not path.exists() or path.stat().st_size != entry["size"]:
                    raise Problem("input_incomplete", 409)
                if digest(path) != entry["sha256"]:
                    # Allow a clean resend of a corrupted file with the same job ID.
                    path.unlink()
                    raise Problem("whole_sha256_mismatch_file_reset", 409)
            if self.pool:
                from .pool import read_model
                read_model(self.directory(job) / "input" / "model.json")
                self.pool.validate_job(owner, job["inputs"], job["params"], job["resources"])
            reason = (self.waiting(job) or self.pool.queue_reason(job, time.time())) if self.pool else "scheduler_pending"
            job.update(state="queued", reason=reason)
            self.save(job)
            return self.view(job, owner)

    def ranked(self, now=None):
        if now is None:
            now = time.time()
        usage = {}
        for job in self.jobs.values():
            if job.get("started", 0) > now - 86400:
                elapsed = max(0, job.get("finished", now) - job["started"])
                usage[job["owner"]] = usage.get(job["owner"], 0) + elapsed * job["resources"]["cpu"]
        def rank(j):
            user = self.config["users"][j["owner"]]
            return (-(user["priority"] + min(200, int((now - j["created"]) / 60))),
                    usage.get(j["owner"], 0) / user["weight"], j["created"])
        return sorted((j for j in self.jobs.values() if j["state"] == "queued"), key=rank)

    def running(self):
        return (j for j in self.jobs.values() if j["state"] == "running")

    def waiting(self, job):
        return forecast.Allocation(self.config, self.running()).reason(job)

    def projection(self, now):
        if self.pool:
            # A contributor can pause at any moment. Use the actual global allocation
            # for all rows, without simulating starts on an idealized local host.
            ranked = self.ranked(now)
            allocation = forecast.Allocation(self.config, self.running())
            return {j["id"]: {"queue_position": i, "queue_size": len(ranked),
                              "constraint": allocation.reason(j), "wait_seconds": None}
                    for i,j in enumerate(ranked,1)}
        return forecast.project(self.config, self.running(), self.ranked(now), now)

    def launch(self, job):
        folder = self.directory(job)
        adapter = copy.deepcopy(self.config["adapters"][job["software"]])
        if adapter.get("executable_env"):
            adapter["executable"] = os.environ.get(adapter["executable_env"], "")
        if adapter.get("gui_executable_env"):
            adapter["gui_executable"] = os.environ.get(adapter["gui_executable_env"], "")
        env = {k: v for k, v in os.environ.items() if k.upper() in {
            "PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "PROGRAMFILES", "PROGRAMFILES(X86)",
            "PROGRAMDATA", "USERPROFILE", "LOCALAPPDATA", "APPDATA", "HOMEDRIVE", "HOMEPATH"}}
        for key in adapter.get("env_names", []):
            if key in os.environ:
                env[key] = os.environ[key]
        env.update(PYTHONPATH=str(ROOT), PYTHONIOENCODING="utf-8", TEMP=str(folder / "run"), TMP=str(folder / "run"))
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        atomic_json(folder / "task.json", {"job": job, "adapter": adapter})
        gate = folder / "gate"
        gate.unlink(missing_ok=True)
        log = (folder / "output" / "stdout.log").open("wb")
        err = (folder / "output" / "stderr.log").open("wb")
        process = None
        winjob = None
        try:
            module = "scs.interactive_worker" if job["mode"] == "interactive" else "scs.worker"
            # A desktop controller may be pythonw, which can discard inherited standard handles.
            # Use its console sibling with the console hidden and explicit log handles.
            interpreter = Path(sys.executable)
            if interpreter.name.casefold() == "pythonw.exe":
                interpreter = interpreter.with_name("python.exe")
            process = subprocess.Popen([str(interpreter), "-m", module, str(folder)], cwd=folder / "run",
                                       stdin=subprocess.DEVNULL, stdout=log, stderr=err, env=env, start_new_session=os.name != "nt",
                                       creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
            winjob = JobObject(process, job["resources"]["ram_mb"], job["resources"]["cpu"])
            self.processes[job["id"]] = (process, winjob)
            job.update(state="running", reason=None, started=time.time())
            self.save(job)
            gate.touch()
        except Exception:
            if process:
                process.kill()
                process.wait(timeout=10)
            if winjob:
                winjob.close()
            job.update(state="failed", reason="process_launch_failed", finished=time.time())
            self.collect(job)
            self.save(job)
        finally:
            log.close()
            err.close()

    def kill(self, job):
        pair = self.processes.get(job["id"])
        if pair:
            process, winjob = pair
            if os.name == "nt":
                winjob.terminate()
            else:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            process.wait(timeout=10)
            winjob.close()
            self.processes.pop(job["id"], None)

    def cancel(self, owner, job_id):
        with self.lock:
            job = self.get(owner, job_id)
            if job["state"] in ACTIVE:
                self.kill(job)
                job.update(state="canceled", reason="user_canceled", finished=time.time())
                self.collect(job)
                self.save(job)
            return self.view(job, owner)

    def index_checkpoint(self, job):
        if job["software"] == "neural-demo":
            job["training_checkpoint"] = checkpoint_info(self.directory(job) / "output", job["outputs"], job["params"])

    def collect(self, job):
        try:
            outputs = manifest(self.directory(job) / "output")
            if len(outputs) > self.config["policy"]["max_files"]:
                raise Problem("too_many_output_files")
            job["outputs"] = outputs
            backend = self.config["adapters"].get(job["software"], {}).get("backend")
            if job["state"] == "returning" and job["mode"] == "batch" and backend in model_files.OUTPUTS:
                job["model_backend"] = backend
                if not model_files.artifact(job):
                    job.update(state="failed", reason="native_model_missing")
            if job["state"] in {"failed", "interrupted"} and len(outputs) < self.config["policy"]["max_files"]:
                root = self.directory(job) / "output"
                error = child(root, "scs-error.json")
                if root.is_dir() and not error.exists():
                    atomic_json(error, {"state": job["state"], "reason": job.get("reason"),
                                        "exit_code": job.get("exit_code")})
                    outputs.append({"path": error.name, "size": error.stat().st_size, "sha256": digest(error)})
            self.index_checkpoint(job)
        except (Problem, OSError):
            job.update(state="failed", reason="unsafe_output_manifest", outputs=[])

    def tick(self):
        now = time.time()
        if self.pool:
            self.pool.sweep(now)
        for job in list(self.jobs.values()):
            if job["state"] == "running":
                self.read_progress(job)
                pair = self.processes.get(job["id"])
                if pair and pair[0].poll() is not None:
                    code = pair[0].returncode
                    pair[1].close()  # Kill any descendants left by a returning launcher.
                    self.processes.pop(job["id"], None)
                    job.update(state="returning" if code == 0 else "failed", reason=None if code == 0 else "solver_exit_nonzero",
                               exit_code=code, finished=now)
                    if tree_bytes(self.directory(job)) > job["resources"]["scratch_mb"] * MIB:
                        for name in ("output", "run"):
                            shutil.rmtree(self.directory(job) / name)
                            (self.directory(job) / name).mkdir()
                        job.update(state="failed", reason="scratch_limit_exceeded_outputs_removed")
                    self.collect(job)
                    self.save(job)
                elif now - job["started"] > self.config["policy"]["max_job_seconds"] or tree_bytes(self.directory(job)) > job["resources"]["scratch_mb"] * MIB:
                    self.kill(job)
                    job.update(state="failed", reason="runtime_or_scratch_limit", finished=now)
                    self.collect(job)
                    self.save(job)
            if job["state"] != "expired" and job["state"] != "running":
                ttl = self.config["policy"]["upload_ttl_seconds"] if job["state"] == "uploading" else self.config["policy"]["retention_seconds"]
                if job["state"] != "queued" and now - job.get("finished", job["updated"]) > ttl:
                    folder = self.directory(job).resolve()
                    if folder.parent != (self.root / "jobs").resolve():
                        raise Problem("cleanup_target_invalid")
                    shutil.rmtree(folder)
                    job.update(state="expired", reason="retention_expired", outputs=[])
                    self.save(job)
        ranked = self.ranked()
        if not ranked:
            return
        allocated = forecast.Allocation(self.config, self.running())
        for job in ranked:
            reason = allocated.reason(job)
            if self.pool:
                reason = reason or self.pool.queue_reason(job, now)
            if reason:
                if job["reason"] != reason:
                    job["reason"] = reason
                    self.save(job)
            else:
                self.launch(job)
                if job["state"] == "running":
                    allocated.change(job, 1)

    def read_progress(self, job):
        path = self.directory(job) / "output" / "progress.json"
        try:
            if not path.exists() or path.is_symlink() or path.stat().st_size > 16384:
                return
            source = read_json(path)
            values = {k: v for k, v in source.items() if k in {"epoch", "epochs", "step", "steps", "loss", "accuracy", "learning_rate"}
                      and type(v) in {int, float} and math.isfinite(v)}
            if values and values != job.get("progress"):
                job["progress"] = values
                self.save(job)
        except (OSError, ValueError, TypeError, AttributeError):
            pass  # Never fail a job because a non-atomic custom progress file is incomplete.

    def loop(self):
        while not self.stop.wait(self.config["policy"]["tick_seconds"]):
            try:
                with self.lock:
                    self.tick()
            except Exception:
                # Never serialize exception text (could contain secrets or real paths).
                with (self.root / "controller.log").open("a", encoding="utf-8") as stream:
                    stream.write(json.dumps({"at": time.time(), "code": "scheduler_tick_error"}) + "\n")

    def view(self, job, owner, *, now=None, projection=None):
        view = {k: copy.deepcopy(v) for k, v in job.items() if k not in {"owner", "fingerprint", "params", "control_device", "session_operation", "solve_requests"}}
        view["mine"] = owner == job["owner"]
        if job["state"] not in ACTIVE and job["state"] != "expired":
            view["expires_at"] = job.get("finished", job["updated"]) + self.config["policy"]["retention_seconds"]
        if owner != job["owner"] and self.config["users"][owner]["role"] != "admin":
            view.pop("progress", None)
            view.pop("model_backend", None)
            view.pop("revisions", None)
            view.pop("source_revision", None)
            view.pop("reopened_from", None)
            view.pop("training_checkpoint", None)
            view.pop("continued_from", None)
            for key in ("client", "project", "name", "inputs", "outputs"):
                view[key] = "[private]" if key in {"client", "project", "name"} else []
        if job["state"] == "uploading" and (owner == job["owner"] or self.config["users"][owner]["role"] == "admin"):
            view["upload_offsets"] = self.offsets(job)
        if now is None:
            now = time.time()
        if projection is None and job["state"] == "queued":
            projection = self.projection(now)
        view["eta"] = forecast.estimate(job, now, projection)
        if self.pool and job["state"] == "queued":
            # An observer should not learn whether a specific peer is contributing or busy.
            # Read the current offer even if a poll arrived between scheduler ticks.
            view["reason"] = (view["eta"]["constraint"] or self.pool.queue_reason(job, now)) if view["mine"] else "pool_waiting"
            view["eta"].update(estimated_start=None, wait_seconds=None, completion_range=None, start_range=None,
                               confidence="unknown", constraint=view["reason"], source="peer availability")
        if job["mode"] == "interactive":
            view["ui"] = {"available": job["state"] == "running" and (self.directory(job) / "run" / "ui-ready.json").exists(),
                          "transport": "owned-window-stream", "reason": "open_session_to_verify_window_ownership",
                          "reopen_from_local": True, "save_mode": self.config["adapters"][job["software"]].get("gui_save", "api")}
        else:
            view["ui"] = {"available": False, "reason": "batch_has_no_attached_interactive_session"}
        return view

    def queue(self, owner):
        with self.lock:
            now = time.time()
            projection = self.projection(now)
            return [self.view(j, owner, now=now, projection=projection)
                    for j in sorted(self.jobs.values(), key=lambda j: j["created"], reverse=True)]

    def account_usage(self):
        counts = {name: {"running": 0, "scratch_reserved_mb": 0, "max_running": user["max_running"],
                         "scratch_mb": user["scratch_mb"]} for name, user in self.config["users"].items()}
        for job in self.jobs.values():
            if job["state"] != "expired" and job["owner"] in counts:
                item = counts[job["owner"]]
                item["scratch_reserved_mb"] += job["resources"]["scratch_mb"]
                item["running"] += int(job["state"] == "running")
        return counts

    def resources(self, owner=None):
        with self.lock:
            used, licenses = self.usage()
            return {"capacity": self.config["capacity"], "reserved": used,
                    **({"pool": {"online": len(self.pool.online), "running": len(self.pool.leases),
                                 "offered": {k:sum(values[k] for _,values in self.pool.online.values())
                                             for k in ("cpu","ram_mb","scratch_mb")}}} if self.pool else {}),
                    "my_quota": self.account_usage().get(owner),
                    "interactive_sessions": {"capacity": self.config["policy"].get("max_interactive_sessions", 2),
                                             "reserved": sum(j["mode"] == "interactive" and j["state"] == "running" for j in self.jobs.values())},
                    "licenses": {k: {"capacity": v, "reserved": licenses.get(k, 0), "source": "admin budget; not live license checkout"} for k, v in self.config["licenses"].items()},
                    "observed": self.metrics.sample(self.root), "scratch_observed_mb": tree_bytes(self.root / "jobs") / MIB,
                    "updated": time.time(), "enforcement": "Windows process-tree CPU rate cap/RAM; license budget; GPU rejected; scratch polling"}

    def catalog(self):
        return [{"id": key, "category": a.get("category", "compute"), "interactive": a.get("interactive", False),
                 "interactive_licenses": a.get("interactive_licenses", a["licenses"]),
                 "interactive_only": a.get("interactive_only", False), **{k: a[k] for k in ("enabled", "backend", "version", "licenses", "toolboxes")}}
                for key, a in self.config["adapters"].items()]

    def events(self, owner, after):
        with self.lock:
            if self.config["users"][owner]["role"] == "admin":
                rows = self.db.execute("SELECT id,job,state,at FROM events WHERE id>? ORDER BY id LIMIT 100", (after,)).fetchall()
            else:
                rows = self.db.execute("SELECT id,job,state,at FROM events WHERE id>? AND owner=? ORDER BY id LIMIT 100", (after, owner)).fetchall()
            return [{"id": r[0], "job": r[1], "state": r[2], "at": r[3]} for r in rows]

    def acknowledge(self, owner, job_id):
        with self.lock:
            job = self.get(owner, job_id)
            if job["state"] == "returning":
                job.update(state="completed", delivered=time.time())
                self.save(job)
            return self.view(job, owner)

    def read_policy(self, owner):
        """Admin-only allowlist; never serialize authentication or adapter paths."""
        with self.lock:
            self.admin(owner)
            return {**public_policy(self.config), "usage": self.account_usage()}

    def preview_policy(self, owner, body):
        with self.lock:
            self.admin(owner)
            if not isinstance(body, dict) or "patch" not in body or set(body) - {"patch", "expected_revision"}:
                raise Problem("invalid_policy_preview")
            _, report = review(self.config, self.jobs.values(), *self.usage(), body["patch"], time.time(),
                               body.get("expected_revision"))
            return report

    def update_policy(self, owner, body, *, guarded=False):
        with self.lock:
            self.admin(owner)
            if guarded and (not isinstance(body, dict) or set(body) != {"patch", "preview_id"}
                            or not isinstance(body["preview_id"], str) or not body["preview_id"]):
                raise Problem("invalid_policy_preview")
            patch = body["patch"] if guarded else body
            updated, report = review(self.config, self.jobs.values(), *self.usage(), patch, time.time())
            if report["blockers"]:
                raise Problem(report["blockers"][0]["code"], 409)
            if guarded and body["preview_id"] != report["preview_id"]:
                raise Problem("policy_preview_stale", 409)
            if report["changes"]:
                atomic_json(self.root / "config.json", updated)
                self.config = updated
            if guarded:
                return {"updated": True, "revision": public_policy(self.config)["revision"]}
            return {"updated": True}

    def support_export(self, owner):
        self.admin(owner)
        with self.lock:
            counts = {}
            for job in self.jobs.values():
                counts[job["state"]] = counts.get(job["state"], 0) + 1
            return {"schema": 1, "product": "SuperComputeScheduler", "version": __version__, "state_counts": counts,
                    "redaction": "allowlist-only: no identities, paths, host data, tokens, models, logs or job IDs"}

    def close(self):
        self.stop.set()
        self.thread.join(timeout=15)
        with self.lock:
            for job in self.jobs.values():
                if job["state"] == "running":
                    self.kill(job)
                    job.update(state="interrupted", reason="controller_shutdown", finished=time.time())
                    self.collect(job)
                    self.save(job)
            self.db.close()
        self.lockfile.close()
