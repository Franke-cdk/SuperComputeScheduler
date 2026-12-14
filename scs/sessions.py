"""Interactive leases, live-window transport, immutable saved revisions and requeue."""
from __future__ import annotations

import copy
import hashlib
import json
import os
import shutil
import time
import threading
import uuid

from .common import MIB, Problem, atomic_json, child, digest, manifest, read_json, tree_bytes
from .window_stream import WindowStream


class Sessions:
    def __init__(self, core):
        self.core = core
        self.streams = {}
        self.last_frame = {}
        self.input_locks = {}

    def active(self, owner, job_id):
        job = self.core.get(owner, job_id)
        if job["mode"] != "interactive":
            raise Problem("batch_has_no_attached_interactive_session", 409)
        if job["state"] != "running" or job_id not in self.core.processes:
            raise Problem("interactive_session_not_running", 409)
        return job

    def stream(self, job):
        pair = self.core.processes[job["id"]]
        if job["id"] not in self.streams:
            self.streams[job["id"]] = WindowStream(pair[1])
        return self.streams[job["id"]]

    def control(self, job, device):
        if not device or job.get("control_device") != device:
            raise Problem("interactive_control_owned_by_another_device", 409)
        if job.get("session_operation"):
            raise Problem("interactive_session_busy", 409)

    def open(self, owner, job_id, device, take_control=False):
        with self.core.lock:
            job = self.active(owner, job_id)
            ready = self.core.directory(job) / "run" / "ui-ready.json"
            if not ready.exists():
                raise Problem("session_window_not_ready_or_capture_unavailable", 409)
            stream = self.stream(job)
            windows = stream.windows()
            if not windows:
                raise Problem("session_window_not_ready_or_capture_unavailable", 409)
            if not job.get("control_device") or take_control:
                if not device or job.get("session_operation"):
                    raise Problem("interactive_session_busy_or_device_required", 409)
                job["control_device"] = device
                self.core.save(job)
            adapter = self.core.config["adapters"][job["software"]]
            return {"available": True, "session_id": job_id, "transport": "owned-window-stream", "windows": windows,
                    "can_control": device == job.get("control_device"), "save_mode": adapter.get("gui_save", "api"),
                    "select_all": adapter.get("gui_backend") == "example",
                    "lease": "full requested CPU/RAM/license held while editing; released before queued solve",
                    "capture": "live owned application client area; no desktop fallback"}

    def frame(self, owner, job_id, window=None):
        with self.core.lock:
            job = self.active(owner, job_id)
            stream = self.stream(job)
            now = time.monotonic()
            if now - self.last_frame.get(job_id, 0) < 0.15:
                raise Problem("frame_rate_limit", 429)
            self.last_frame[job_id] = now
        png, info = stream.frame(window)
        if not stream.owned(info["window"]):
            raise Problem("window_ownership_changed", 409)
        return png, info

    def input(self, owner, job_id, device, body):
        with self.core.lock:
            job = self.active(owner, job_id)
            self.control(job, device)
            stream = self.stream(job)
            info = stream.validate(body.get("window"))
            if self.core.config["adapters"][job["software"]].get("gui_backend") != "example":
                return stream.input(body)
            kind = body.get("kind")
            if kind == "pointer":
                from .common import positive
                positive(body.get("x"), "x", 0, info["width"]-1)
                positive(body.get("y"), "y", 0, info["height"]-1)
                if body.get("action", "click") not in {"click", "down", "up", "move", "right", "double"}:
                    raise Problem("invalid_pointer_action")
            elif kind == "text":
                if not isinstance(body.get("text"), str) or not 1 <= len(body["text"]) <= 2048 or "\x00" in body["text"]:
                    raise Problem("invalid_text")
            elif kind == "key":
                if body.get("key") not in {"SelectAll", "Home", "End", "Left", "Right", "Delete", "BackSpace", "Return", "Tab", "Escape", "Up", "Down"}:
                    raise Problem("unsupported_key")
            else:
                raise Problem("invalid_input_kind")
            input_lock = self.input_locks.setdefault(job_id, threading.Lock())
            folder = self.core.directory(job) / "run" / "ui-events"
        with input_lock:
            with self.core.lock:
                self.control(self.active(owner, job_id), device)
            event_id = str(uuid.uuid4())
            request = folder / (event_id + ".request.json")
            reply = folder / (event_id + ".reply.json")
            atomic_json(request, {"id": event_id, "input": body})
            try:
                deadline = time.monotonic() + 3
                while time.monotonic() < deadline:
                    if reply.exists():
                        if not read_json(reply).get("ok"):
                            raise Problem("application_input_failed", 409)
                        return {"accepted": True, "window": info["window"], "transport": "application_native_input"}
                    if self.core.stop.wait(0.02):
                        break
                raise Problem("application_input_timeout", 409)
            finally:
                request.unlink(missing_ok=True)
                reply.unlink(missing_ok=True)

    def revision(self, owner, job_id, revision_id):
        job = self.core.get(owner, job_id)
        value = job.get("revisions", {}).get(revision_id)
        if value is None:
            raise Problem("revision_not_found", 404)
        if job["state"] == "expired":
            raise Problem("revision_expired", 410)
        return job, value

    def revision_directory(self, job, revision_id):
        return self.core.directory(job) / "run" / "revisions" / revision_id

    def save(self, owner, job_id, device, body):
        request_id = str(uuid.UUID(body["request_id"]))
        with self.core.lock:
            job = self.core.get(owner, job_id)
            for revision in job.get("revisions", {}).values():
                if revision["request_id"] == request_id:
                    return copy.deepcopy(revision)
            input_lock = self.input_locks.setdefault(job_id, threading.Lock())
        with input_lock:
            with self.core.lock:
                job = self.active(owner, job_id)
                self.control(job, device)
                if not (self.core.directory(job) / "run" / "ui-ready.json").exists():
                    raise Problem("session_not_ready", 409)
                adapter = self.core.config["adapters"][job["software"]]
                if adapter.get("gui_save") == "manual" and body.get("confirm_saved_on_disk") is not True:
                    raise Problem("save_in_real_gui_and_confirm_required", 409)
                job["session_operation"] = request_id
                self.core.save(job)
                folder = self.core.directory(job)
                atomic_json(folder / "run" / "ui-command.json", {"id": request_id, "action": "save",
                            "confirm_saved_on_disk": body.get("confirm_saved_on_disk", False)})
        answer = None
        try:
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                path = folder / "run" / "ui-reply.json"
                try:
                    reply = read_json(path) if path.exists() else None
                    if reply and reply.get("id") == request_id:
                        answer = reply
                        break
                except (OSError, ValueError):
                    pass
                if self.core.stop.wait(0.05):
                    break
            with self.core.lock:
                job = self.active(owner, job_id)
                if answer is None:
                    # Late vendor saves cannot race a second write. Close the lease fail-closed.
                    self.core.kill(job)
                    job.update(state="interrupted", reason="interactive_save_timeout", finished=time.time())
                    self.core.collect(job)
                    self.core.save(job)
                    raise Problem("interactive_save_timeout_session_closed", 409)
                if not answer.get("ok"):
                    raise Problem("model_save_failed", 409)
                source = folder / "run" / "editable"
                entries = manifest(source)
                if not entries or len(entries) > self.core.config["policy"]["max_files"]:
                    raise Problem("invalid_revision_manifest", 409)
                if tree_bytes(folder) + sum(e["size"] for e in entries) > job["resources"]["scratch_mb"] * MIB:
                    raise Problem("revision_exceeds_scratch_budget", 409)
                revision_id = str(uuid.uuid4())
                destination = self.revision_directory(job, revision_id)
                destination.mkdir(parents=True)
                for entry in entries:
                    target = child(destination, entry["path"])
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(child(source, entry["path"]), target)
                if manifest(destination) != entries or manifest(source) != entries:
                    raise Problem("model_changed_during_snapshot_retry", 409)
                revision = {"id": revision_id, "request_id": request_id, "session_id": job_id,
                            "manifest": entries, "manifest_sha256": hashlib.sha256(json.dumps(entries, sort_keys=True).encode()).hexdigest(),
                            "created": time.time(), "save_source": answer["save_source"], "local_synced": False}
                job.setdefault("revisions", {})[revision_id] = revision
                self.core.save(job)
                return copy.deepcopy(revision)
        finally:
            with self.core.lock:
                if job_id in self.core.jobs:
                    current = self.core.jobs[job_id]
                    if current.get("session_operation") == request_id:
                        current.pop("session_operation", None)
                        self.core.save(current)

    def ack(self, owner, job_id, revision_id, body):
        with self.core.lock:
            job, revision = self.revision(owner, job_id, revision_id)
            if body.get("manifest_sha256") != revision["manifest_sha256"]:
                raise Problem("revision_manifest_mismatch", 409)
            revision.update(local_synced=True, local_synced_at=time.time())
            self.core.save(job)
            return copy.deepcopy(revision)

    def file(self, owner, job_id, revision_id, index, offset):
        with self.core.lock:
            job, revision = self.revision(owner, job_id, revision_id)
            if not 0 <= index < len(revision["manifest"]):
                raise Problem("file_not_found", 404)
            entry = revision["manifest"][index]
            if not 0 <= offset <= entry["size"]:
                raise Problem("invalid_offset", 416)
            from .common import CHUNK
            with child(self.revision_directory(job, revision_id), entry["path"]).open("rb") as stream:
                stream.seek(offset)
                return stream.read(CHUNK), entry

    def solve(self, owner, job_id, device, body):
        if set(body) - {"id", "revision_id", "resources", "estimated_seconds"}:
            raise Problem("unknown_revision_solve_field")
        solve_id = str(uuid.UUID(body["id"]))
        with self.core.lock:
            session = self.core.get(owner, job_id)
            requests = session.setdefault("solve_requests", {})
            fingerprint = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
            if solve_id in requests:
                if requests[solve_id] != fingerprint:
                    raise Problem("idempotency_conflict", 409)
                existing = self.core.get(owner, solve_id)
                if existing["state"] != "uploading":
                    return self.core.view(existing, owner)
            session, revision = self.revision(owner, job_id, body["revision_id"])
            if not revision["local_synced"]:
                raise Problem("revision_not_synced_to_client", 409)
            if solve_id not in requests:
                self.active(owner, job_id)
                self.control(session, device)
            source = self.revision_directory(session, revision["id"])
            if manifest(source) != revision["manifest"]:
                raise Problem("revision_integrity_failed", 409)
            adapter = self.core.config["adapters"][session["software"]]
            software = adapter.get("solve_software", session["software"])
            params = copy.deepcopy(session["params"])
            if adapter.get("gui_backend") == "lumerical":
                params["entry"] = "model.fsp" if adapter["backend"] == "fdtd" else "model.lms"
            spec = {"id": solve_id, "client": session["client"], "project": session["project"], "name": (session["name"] + " / solve")[:100],
                    "software": software, "version": session["version"], "mode": "batch", "inputs": revision["manifest"],
                    "resources": body.get("resources", session["resources"]), "toolboxes": session["toolboxes"],
                    "estimated_seconds": body.get("estimated_seconds", session["estimated_seconds"]), "params": params}
            self.core.create(owner, spec)  # All admission checks run BEFORE the editor is closed.
            target = self.core.get(owner, solve_id)
            target["source_revision"] = {"session_id": job_id, "revision_id": revision["id"], "manifest_sha256": revision["manifest_sha256"]}
            requests[solve_id] = fingerprint
            self.core.save(session)
            self.core.save(target)
            for entry in revision["manifest"]:
                destination = child(self.core.directory(target) / "input", entry["path"])
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(child(source, entry["path"]), destination)
            if session["state"] == "running":
                self.core.kill(session)
                session.update(state="completed", reason="interactive_lease_released_for_queued_solve", finished=time.time())
                self.core.collect(session)
                self.core.save(session)
            return self.core.commit(owner, solve_id)
