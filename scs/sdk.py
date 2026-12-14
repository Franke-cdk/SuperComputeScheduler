from __future__ import annotations

import json
import os
import shutil
import threading
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from urllib.parse import urlsplit

from .common import CHUNK, MIB, MAX_JSON, TERMINAL, Problem, atomic_json, child, digest, manifest, outside_checkout, private_root, read_json, submission_digest, tree_bytes
from .neural import MAX_EPOCHS, continuation_inputs
from .preflight import summarize
from . import model_files
from .recovery import Recovery
from .receipts import ResultIndex
from .observations import ObservationBoard


class ApiError(Problem):
    pass


class _DownloadProgress:
    """Position in the manifest is distinct from bytes written during this call."""
    def __init__(self, job_id, files, callback):
        self.job_id = job_id
        self.callback = callback
        self.total = sum(entry["size"] for entry in files)
        self.count = len(files)
        self.verified = self.finished = self.transferred = 0

    def emit(self, phase, offset=0):
        if self.callback is None:
            return
        event = {"job_id": self.job_id, "phase": phase, "ready_bytes": self.finished + offset,
                 "total_bytes": self.total, "transferred_bytes": self.transferred,
                 "verified_files": self.verified, "total_files": self.count}
        try:
            self.callback(event)
        except Exception:
            # An optional display must not interrupt persistence, verification or acknowledgement.
            self.callback = None

    def verified_file(self, size):
        self.verified += 1
        self.finished += size
        self.emit("verified")


def _training_files(source, checkpoint_dir, entries):
    """Select two named files directly. Do not copy or upload unrelated result files."""
    files = []
    for entry in entries:
        name = entry["path"]
        if name != "checkpoint.json" and name.casefold() != "dataset.json":
            raise ApiError("training_source_mismatch", 409)
        checkpoint = name == "checkpoint.json"
        try:
            path = child(checkpoint_dir if checkpoint else source, name)
            valid = path.is_file() and path.stat().st_size == entry["size"] and digest(path) == entry["sha256"]
        except (OSError, Problem):
            valid = False
        if not valid:
            raise ApiError("local_checkpoint_changed" if checkpoint else "local_dataset_changed", 409)
        files.append(path)
    return files


def waiting_results(jobs):
    """Own successful batch jobs awaiting delivery, earliest retention deadline first."""
    return sorted((job for job in jobs if job.get("mine") is True and job["state"] == "returning"
                   and job["mode"] == "batch" and job["outputs"]),
                  key=lambda job: (job.get("expires_at") or float("inf"), job["created"], job["id"]))


class Client:
    def __init__(self, url, token, state_dir=None):
        parsed = urlsplit(url)
        if parsed.username or parsed.password or parsed.query or parsed.fragment or parsed.path not in {"", "/"}:
            raise ValueError("endpoint_must_be_origin_without_credentials")
        if parsed.scheme != "https" and not (parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1", "::1"}):
            raise ValueError("https_required_for_remote_endpoint")
        # The local controller binds IPv4. Avoid an IPv6-first localhost timeout;
        # retain HTTPS hostnames unchanged for certificate verification.
        if parsed.scheme == "http" and parsed.hostname == "localhost":
            url = "http://127.0.0.1" + (":" + str(parsed.port) if parsed.port else "")
        self.url, self.token = url.rstrip("/"), token
        self.selected_peer = None
        self.state = outside_checkout(Path(state_dir or os.environ.get("SCS_CLIENT_STATE_DIR", str(private_root() / "client-state"))))
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
        device = self.state / "device.json"
        if not device.exists():
            atomic_json(device, {"id": str(uuid.uuid4())})
        self.device = read_json(device)["id"]
        self._recovery = Recovery(self)
        self._results_index = ResultIndex(self.state, self._recovery.scope)

    def peers(self, action="list", **body):
        """Manage this device's explicit grants on a dedicated, private pool."""
        if action not in {"join", "list", "request", "approve", "deny", "revoke"}:
            raise ApiError("invalid_pool_request")
        return self.request("POST", "/v1/pool/" + action, body)

    def select_peer(self, code):
        allowed = {r["kind"] for r in self.peers()["grants"]
                   if r["peer"] == code and r["direction"] == "out" and r["state"] == "approved"}
        if not {"compute", "storage"} <= allowed:
            raise ApiError("pool_grants_required", 403)
        self.selected_peer = code

    def _peer_preview(self, report, peer):
        """Combine an aggregate preflight with this account's authorized, live offer."""
        from .pool import LIMITS, capacity_reason, check_request
        report = dict(report, minimum_scratch_mb=max(report["minimum_scratch_mb"],LIMITS["scratch_mb"][0]))
        if report["state"] == "blocked":
            return report
        requested = report["requested"]
        try:
            check_request(requested)
        except Problem as exc:
            return dict(report, state="blocked", reason=exc.code)
        snapshot = self.peers()
        grants = {row["kind"]: row for row in snapshot["grants"]
                  if row["peer"] == peer and row["direction"] == "out" and row["state"] == "approved"
                  and row["expires"] > snapshot["now"] and row["kind"] in ("compute","storage")}
        if len(grants) != 2:
            return dict(report, state="blocked", reason="pool_grants_required")
        offered, available = {}, {}
        for grant in grants.values():
            offered.update(grant.get("offered", {}))
            available.update(grant.get("available", {}))
        if set(offered) != set(LIMITS):
            offered = {}
        if set(available) != set(LIMITS):
            available = None
        reason = capacity_reason(requested, offered, available)
        result = dict(report, peer_capacity={"offered": offered, "available": available,
                                            "reason": reason, "checked_at": snapshot["now"]})
        if reason and report["state"] == "ready":
            result.update(state="waiting", reason=reason)
        return result

    def contribute(self, *, cpu, ram_mb, scratch_mb, minutes):
        """Explicit opt-in for a bounded interval. Call stop() to drain and disconnect."""
        from .contributor import Contribution
        return Contribution(self, cpu, ram_mb, scratch_mb, minutes).start()

    def link(self, folder):
        """Bind a local project to this connection without transmitting its directory."""
        from .linked import LinkedFolder
        return LinkedFolder(self, folder)

    def prepare_model(self, model, project_dir, *, local_quota_mb=4096):
        """Create a private single-model input folder. No connection or job is required."""
        return model_files.working_copy(model, project_dir, local_quota_mb=local_quota_mb)

    def open_local_model(self, model):
        """Explicitly open a trusted input document in the locally associated Windows application."""
        return model_files.open_native(model)

    def local_results(self, query=""):
        """Find downloaded jobs by local labels or ID. Does not contact the controller."""
        return self._results_index.list(query)[0]

    def pending_operations(self):
        """List interrupted operations for this device and connection, without sending requests."""
        return self._recovery.list()

    def dismiss_operation(self, kind, identifier):
        """Remove a local reminder only. Never cancel the server job or delete local results."""
        self._recovery.dismiss(kind, identifier)

    def recover(self, kind, identifier, *, progress=None):
        """Retry one selected operation. Reuse its original request ID, destination and limits."""
        pending = self._recovery.read(kind, identifier)
        if kind == "upload":
            return self.resume(pending["id"])
        if kind == "save":
            return self.resume_save(pending["id"])
        if kind == "solve":
            return self.resume_solve(pending["id"])
        return self.job(pending["job_id"]).results(pending["result_dir"],
                                                   local_quota_mb=pending["local_quota_mb"], progress=progress)

    def _check_record(self, record, job_id):
        if record["endpoint"] != self.url:
            raise ApiError("resume_endpoint_mismatch", 409)
        if "scope" in record:
            if record["scope"] != self._recovery.scope:
                raise ApiError("resume_account_mismatch", 409)
        elif not self.job(job_id).status().get("mine"):
            # For legacy, unbound records, first verify the user owns an existing server job.
            raise ApiError("resume_account_mismatch", 409)

    @classmethod
    def from_file(cls, path, state_dir=None):
        data = read_json(Path(path))
        return cls(data["url"], data["token"], state_dir)

    def request(self, method, path, body=None, raw=False):
        data = body if isinstance(body, bytes) else (json.dumps(body, allow_nan=False).encode() if body is not None else None)
        request = urllib.request.Request(self.url + path, data=data, method=method,
            headers={"Authorization": "Bearer " + self.token, "X-SCS-Device": self.device,
                     "Content-Type": "application/octet-stream" if isinstance(body, bytes) else "application/json"})
        try:
            with self.opener.open(request, timeout=15) as response:
                content = response.read(MAX_JSON+1) if path.startswith("/v1/pool/") else response.read()
                if path.startswith("/v1/pool/") and len(content) > MAX_JSON:
                    raise ApiError("pool_response_too_large", 413)
                return content if raw else json.loads(content)
        except urllib.error.HTTPError as error:
            try:
                code = json.loads(error.read(MAX_JSON))["error"]
            except (ValueError, KeyError):
                code = "http_error"
            raise ApiError(code, error.code) from None
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError):
            raise ApiError("connection_unavailable", 503) from None

    def preflight(self, input_dir, *, client="Example Client", project="Tutorial", name="Demo task",
                  software="mock", version="demo-1", resources=None, estimated_seconds=10,
                  params=None, toolboxes=None, mode="batch", expected_inputs=None):
        """Check the current admission rules. Never upload files, create jobs or reserve resources."""
        spec = {"client": client, "project": project, "name": name, "software": software, "version": version,
                "resources": {} if resources is None else resources, "estimated_seconds": estimated_seconds,
                "params": {} if params is None else params, "toolboxes": [] if toolboxes is None else toolboxes,
                "mode": mode}
        try:
            if (Path(input_dir) / "scs-link.json").is_file():
                raise Problem("use_linked_folder")
            summary = summarize(Path(input_dir).resolve(), spec, expected_inputs)
        except Problem as error:
            raise ApiError(error.code, error.status) from None
        try:
            result = self.request("POST", "/v1/preflight", summary)
            if software == "model-solve" and version == "pool-1":
                return self._peer_preview(result, spec["params"].get("peer"))
            return result
        except ApiError as error:
            if error.code == "route_not_found":
                raise ApiError("preflight_server_unsupported", 409) from None
            raise

    def submit(self, input_dir, *, client="Example Client", project="Tutorial", name="Demo task", software="mock", version="demo-1",
               resources=None, estimated_seconds=10, params=None, toolboxes=None, mode="batch", job_id=None,
               expected_inputs=None):
        source = Path(input_dir).resolve()
        if (source / "scs-link.json").is_file():
            raise ApiError("use_linked_folder", 409)
        try:
            if not source.is_dir():
                raise ValueError("input_directory_required")
            files = manifest(source)
        except (OSError, ValueError, Problem):
            if expected_inputs is not None:
                raise ApiError("draft_inputs_changed", 409) from None
            raise
        if expected_inputs is not None and files != expected_inputs:
            raise ApiError("draft_inputs_changed", 409)
        spec = {"id": job_id or str(uuid.uuid4()), "client": client, "project": project, "name": name,
                "software": software, "version": version, "resources": resources or {}, "estimated_seconds": estimated_seconds,
                "params": params or {}, "toolboxes": toolboxes or [], "mode": mode, "inputs": files}
        return self._stage(source, spec)

    def _stage(self, source, spec, *, checkpoint_dir=None, linked_quota=None):
        record = self.state / "jobs" / (str(uuid.UUID(spec["id"])) + ".json")
        if record.exists():
            saved = read_json(record)
            if (saved["spec"] != spec or saved.get("linked_quota") != linked_quota
                    or (linked_quota is not None and saved["source"] != str(source))):
                raise ApiError("local_idempotency_conflict", 409)
        else:
            # The UUID and complete manifest survive even a dropped create response.
            recovery = {"endpoint": self.url, "scope": self._recovery.scope, "source": str(source), "spec": spec}
            if checkpoint_dir is not None:
                recovery["checkpoint_dir"] = str(checkpoint_dir)
            if linked_quota is not None:
                recovery["linked_quota"] = linked_quota
            atomic_json(record, recovery)
        return self.resume(spec["id"])

    def resume(self, job_id):
        job_id = str(uuid.UUID(job_id))
        record = read_json(self.state / "jobs" / (job_id + ".json"))
        self._check_record(record, job_id)
        if str(uuid.UUID(record["spec"]["id"])) != job_id:
            raise ApiError("local_idempotency_conflict", 409)
        with self._recovery.track("upload", job_id, job_id, request=record, name=record["spec"]["name"]) as retry:
            if retry:
                try:
                    self.job(job_id).status()
                except ApiError as error:
                    if error.code != "job_not_found":
                        raise
                    # An interrupted create might never have reached the server. Avoid
                    # reserving scratch for it if the client can no longer supply the input.
                    self._input_paths(record)
            return self._upload(job_id, record)

    @staticmethod
    def _input_paths(record):
        source, spec = Path(record["source"]), record["spec"]
        if "continued_from" in spec:
            return _training_files(source, Path(record["checkpoint_dir"]), spec["inputs"])
        if "linked_quota" in record:
            from .linked import inputs
            paths = []
            selected = inputs(source, [e["path"] for e in spec["inputs"]])
            for entry, (_, path) in zip(spec["inputs"], selected, strict=True):
                if entry["size"] != path.stat().st_size or entry["sha256"] != digest(path):
                    raise ApiError("local_inputs_changed_use_new_job_id", 409)
                paths.append(path)
            return paths
        if not source.is_dir() or manifest(source) != spec["inputs"]:
            raise ApiError("local_inputs_changed_use_new_job_id", 409)
        return [child(source, entry["path"]) for entry in spec["inputs"]]

    def _upload(self, job_id, record):
        spec = record["spec"]
        last_error = None
        for attempt in range(5):
            try:
                current = self.request("POST", "/v1/jobs", spec)
                if current["state"] != "uploading":
                    return Job(self, job_id)
                paths = self._input_paths(record)
                for index, entry in enumerate(spec["inputs"]):
                    offset = current["upload_offsets"][index]
                    with paths[index].open("rb") as stream:
                        stream.seek(offset)
                        while offset < entry["size"]:
                            data = stream.read(CHUNK)
                            if not data:
                                raise ApiError("local_input_truncated", 409)
                            answer = self.request("PUT", f"/v1/jobs/{job_id}/inputs/{index}?offset={offset}", data)
                            offset = answer["offset"]
                self.request("POST", f"/v1/jobs/{job_id}/commit", {})
                return Job(self, job_id)
            except ApiError as error:
                if error.code not in {"connection_unavailable", "offset_conflict", "whole_sha256_mismatch_file_reset"}:
                    raise
                last_error = error
                time.sleep(min(0.2 * 2**attempt, 2))
        raise last_error

    def job(self, job_id):
        return Job(self, str(uuid.UUID(job_id)))

    def resources(self):
        return self.request("GET", "/v1/resources")

    def queue(self):
        return self.request("GET", "/v1/queue")["jobs"]

    def waiting_results(self):
        """Server snapshot only. Pending local transfers still require explicit recovery."""
        return waiting_results(self.queue())

    def catalog(self):
        return self.request("GET", "/v1/catalog")["adapters"]

    def admin_policy(self):
        return self.request("GET", "/v1/admin/policy")

    def preview_policy(self, patch, *, expected_revision=None):
        """Review changes, lower bounds and shortened deadlines without writing any rules."""
        return self.request("POST", "/v1/admin/policy/preview",
                            {"patch": patch, "expected_revision": expected_revision})

    def apply_policy(self, patch, preview_id):
        """Apply the reviewed patch only if its baseline and affected jobs still match."""
        return self.request("POST", "/v1/admin/policy/apply", {"patch": patch, "preview_id": preview_id})

    def update_policy(self, patch):
        return self.request("POST", "/v1/admin/policy", patch)

    def resume_save(self, request_id):
        request_id = str(uuid.UUID(request_id))
        record = read_json(self.state / "saves" / (request_id + ".json"))
        self._check_record(record, record["job_id"])
        return self.job(record["job_id"]).save_model(record["model_dir"], request_id=request_id,
            confirm_saved_on_disk=record.get("confirm_saved_on_disk", False),
            local_quota_mb=record.get("local_quota_mb", 4096))

    def resume_solve(self, solve_id):
        solve_id = str(uuid.UUID(solve_id))
        record = read_json(self.state / "revision-solves" / (solve_id + ".json"))
        session_id = str(uuid.UUID(record["session_id"]))
        self._check_record(record, session_id)
        if record["request"]["id"] != solve_id:
            raise ApiError("local_idempotency_conflict", 409)
        with self._recovery.track("solve", solve_id, session_id, request=record,
                                  revision_id=record["request"]["revision_id"]):
            self.request("POST", f"/v1/jobs/{session_id}/solve-revision", record["request"])
            return Job(self, solve_id)

    def events(self, after=0, stop=None):
        stop = stop or threading.Event()
        while not stop.is_set():
            request = urllib.request.Request(self.url + f"/v1/events?after={after}", headers={
                "Authorization": "Bearer " + self.token, "X-SCS-Device": self.device, "Accept": "text/event-stream"})
            try:
                with self.opener.open(request, timeout=15) as response:
                    for line in response:
                        if stop.is_set():
                            return
                        if line.startswith(b"data: "):
                            event = json.loads(line[6:])
                            after = event["id"]
                            yield event
            except urllib.error.HTTPError as error:
                if error.code in {401, 403}:
                    raise ApiError("event_authorization_failed", error.code) from None
                stop.wait(1)
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError):
                stop.wait(1)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # Never forward bearer tokens to another origin.


class Job:
    def __init__(self, client, job_id):
        self.client, self.id = client, job_id

    def status(self):
        return self.client.request("GET", f"/v1/jobs/{self.id}")

    def draft(self):
        """Build private kwargs for a new submission. No upload, reservation or new job ID."""
        try:
            record = read_json(child(self.client.state, "jobs/" + self.id + ".json"))
            if record.get("endpoint") != self.client.url or record.get("scope") != self.client._recovery.scope:
                raise ApiError("draft_local_record_required", 409)
            spec = record["spec"]
            if "linked_quota" in record:
                raise ApiError("use_linked_folder", 409)
            if spec["id"] != self.id or not Path(record["source"]).is_absolute():
                raise ValueError()
            if any(k in spec for k in ("continued_from", "reopened_from", "source_revision")):
                raise ApiError("draft_special_job", 409)
            values = {k: spec[k] for k in ("client", "project", "name", "software", "version", "mode",
                                           "params", "toolboxes", "estimated_seconds")}
            values.update(input_dir=Path(record["source"]), expected_inputs=spec["inputs"])
            sha = submission_digest(spec)
        except FileNotFoundError:
            raise ApiError("draft_local_record_required", 409) from None
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
            raise ApiError("draft_record_mismatch", 409) from None
        try:
            check = self.client.request("POST", f"/v1/jobs/{self.id}/verify-submission", {"sha256": sha})
        except ApiError as error:
            if error.code == "route_not_found":
                raise ApiError("draft_server_unsupported", 409) from None
            raise
        if check.get("verified") is not True:
            raise ApiError("draft_record_mismatch", 409)
        values["resources"] = check["resources"]
        values["name"] = values["name"].removesuffix(" · 副本")[:95].rstrip() + " · 副本"
        return values

    def wait(self, timeout=3600, poll=0.3):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                status = self.status()
                if status["state"] in TERMINAL:
                    return status
            except ApiError as error:
                if error.code != "connection_unavailable":
                    raise
            time.sleep(poll)
        raise TimeoutError("job_wait_timeout; same job ID remains valid")

    def cancel(self):
        return self.client.request("POST", f"/v1/jobs/{self.id}/cancel", {})

    def open_ui(self, *, take_control=False):
        """Bind a live application window. Batch jobs continue to return unavailable."""
        return self.client.request("POST", f"/v1/jobs/{self.id}/ui", {"take_control": take_control})

    def wait_ui(self, timeout=60):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            status = self.status()
            if status["state"] in TERMINAL:
                raise ApiError("interactive_session_ended_before_ready", 409)
            if status["state"] == "running":
                try:
                    return self.open_ui()
                except ApiError as error:
                    if error.code != "session_window_not_ready_or_capture_unavailable":
                        raise
            time.sleep(0.2)
        raise TimeoutError("interactive_window_ready_timeout")

    def ui_frame(self, window=None):
        query = f"?window={window}" if window is not None else ""
        return self.client.request("GET", f"/v1/jobs/{self.id}/ui/frame" + query, raw=True)

    def ui_input(self, body):
        return self.client.request("POST", f"/v1/jobs/{self.id}/ui/input", body)

    def save_model(self, model_dir, *, request_id=None, confirm_saved_on_disk=False, local_quota_mb=4096):
        root = outside_checkout(Path(model_dir))
        request_id = str(uuid.UUID(request_id)) if request_id else str(uuid.uuid4())
        record = self.client.state / "saves" / (request_id + ".json")
        recovery = {"endpoint": self.client.url, "scope": self.client._recovery.scope,
                    "job_id": self.id, "request_id": request_id, "model_dir": str(root),
                    "confirm_saved_on_disk": confirm_saved_on_disk, "local_quota_mb": local_quota_mb}
        # A failed retry must preserve the previous local receipt.
        if record.exists():
            saved = read_json(record)
            if any(saved.get(k) != recovery[k] for k in ("endpoint", "job_id", "request_id", "model_dir")):
                raise ApiError("local_idempotency_conflict", 409)
            self.client._check_record(saved, self.id)
        else:
            atomic_json(record, recovery)
        with self.client._recovery.track("save", request_id, self.id, request=recovery):
            return self._save_model(root, record, recovery)

    def _save_model(self, root, record, recovery):
        request_id = recovery["request_id"]
        revision = self.client.request("POST", f"/v1/jobs/{self.id}/revisions", {
            "request_id": request_id, "confirm_saved_on_disk": recovery["confirm_saved_on_disk"]})
        destination = child(root, self.id + "/" + revision["id"])
        self._download(revision["manifest"], root, destination, f"/v1/jobs/{self.id}/revisions/{revision['id']}/files",
                       recovery["local_quota_mb"])
        if not revision["local_synced"]:
            revision = self.client.request("POST", f"/v1/jobs/{self.id}/revisions/{revision['id']}/ack", {
                "manifest_sha256": revision["manifest_sha256"]})
        atomic_json(record, {**recovery, "revision": revision, "local_dir": str(destination)})
        return {**revision, "local_dir": str(destination)}

    def continue_training(self, result_folder, *, additional_epochs, dataset_dir=None, job_id=None,
                          resources=None, estimated_seconds=None):
        """Continue neural-demo from the verified folder returned by results(), using a new queue entry."""
        origin = self.status()
        info = origin.get("training_checkpoint")
        if not origin.get("mine") or origin["software"] != "neural-demo" or not info:
            raise ApiError("training_checkpoint_unavailable", 409)
        if type(additional_epochs) is not int or not 1 <= additional_epochs <= MAX_EPOCHS - info["epoch"]:
            raise ApiError("invalid_additional_epochs")
        inputs = continuation_inputs(origin)
        folder = Path(result_folder).resolve()
        source = folder
        if len(inputs) > 1:
            if dataset_dir is not None:
                source = Path(dataset_dir).resolve()
            else:
                try:
                    record = read_json(self.client.state / "jobs" / (self.id + ".json"))
                    if (record["endpoint"] != self.client.url or record["spec"]["id"] != self.id
                            or inputs[1] not in record["spec"]["inputs"]):
                        raise ApiError("local_dataset_changed", 409)
                    source = Path(record["source"])
                except (OSError, ValueError, KeyError, TypeError):
                    raise ApiError("local_dataset_changed", 409) from None
        _training_files(source, folder, inputs)
        name = origin["name"]
        if prior := origin.get("continued_from"):
            name = name.removesuffix(f" / {prior['target_epoch']} 轮")
        spec = {k: origin[k] for k in ("client", "project", "software", "version", "mode", "toolboxes")}
        spec.update(id=job_id or str(uuid.uuid4()), name=name[:88] + f" / {info['epoch'] + additional_epochs} 轮",
                    resources=origin["resources"] if resources is None else resources,
                    estimated_seconds=origin["estimated_seconds"] if estimated_seconds is None else estimated_seconds,
                    inputs=inputs, continued_from={"job_id": self.id, "additional_epochs": additional_epochs})
        return self.client._stage(source, spec, checkpoint_dir=folder)

    def reopen_model(self, revision_id=None, *, job_id=None, resources=None, estimated_seconds=None):
        """Schedule a fresh editor from this device's verified copy, including after scratch expiry."""
        origin = self.status()
        if not origin.get("mine"):
            raise ApiError("revision_not_found", 404)
        if origin.get("source_revision"):
            source = origin["source_revision"]
            if revision_id is not None and str(uuid.UUID(revision_id)) != source["revision_id"]:
                raise ApiError("revision_source_mismatch", 409)
            revision_id = source["revision_id"]
            origin = self.client.job(source["session_id"]).status()
        if origin["mode"] != "interactive" or not origin.get("mine"):
            raise ApiError("revision_not_found", 404)
        if not origin.get("ui", {}).get("reopen_from_local"):
            raise ApiError("revision_reopen_unavailable", 409)
        revisions = origin.get("revisions", {})
        if revision_id is None:
            revision = max((v for v in revisions.values() if v["local_synced"]),
                           key=lambda v: v["created"], default=None)
        else:
            revision = revisions.get(str(uuid.UUID(revision_id)))
        if not revision:
            raise ApiError("revision_not_found", 404)
        if not revision["local_synced"]:
            raise ApiError("revision_not_synced_to_client", 409)
        request_id = str(uuid.UUID(revision["request_id"]))
        try:
            saved = read_json(self.client.state / "saves" / (request_id + ".json"))
            if (saved["endpoint"] != self.client.url or saved["job_id"] != origin["id"]
                    or saved["request_id"] != request_id or saved["revision"]["manifest"] != revision["manifest"]
                    or saved["revision"]["id"] != revision["id"] or not saved["revision"]["local_synced"]
                    or saved["revision"]["manifest_sha256"] != revision["manifest_sha256"]):
                raise ApiError("revision_source_mismatch", 409)
            folder = child(Path(saved["model_dir"]), origin["id"] + "/" + revision["id"])
            if folder != Path(saved["local_dir"]) or not folder.is_dir():
                raise ApiError("local_revision_unavailable", 409)
            files = manifest(folder)
        except (OSError, ValueError, TypeError, KeyError):
            raise ApiError("local_revision_unavailable", 409) from None
        if files != revision["manifest"]:
            raise ApiError("local_revision_changed", 409)
        spec = {k: origin[k] for k in ("client", "project", "software", "version", "toolboxes", "mode")}
        spec.update(id=job_id or str(uuid.uuid4()), name=origin["name"].removesuffix(" / edit")[:93] + " / edit",
                    resources=origin["resources"] if resources is None else resources,
                    estimated_seconds=origin["estimated_seconds"] if estimated_seconds is None else estimated_seconds,
                    inputs=files, reopened_from={"session_id": origin["id"], "revision_id": revision["id"]})
        return self.client._stage(folder, spec)

    def solve_revision(self, revision_id, *, job_id=None, resources=None, estimated_seconds=None):
        solve_id = str(uuid.UUID(job_id)) if job_id else str(uuid.uuid4())
        body = {"id": solve_id, "revision_id": str(uuid.UUID(revision_id))}
        if resources is not None:
            body["resources"] = resources
        if estimated_seconds is not None:
            body["estimated_seconds"] = estimated_seconds
        record = self.client.state / "revision-solves" / (solve_id + ".json")
        if record.exists():
            saved = read_json(record)
            if saved.get("session_id") != self.id or saved.get("request") != body:
                raise ApiError("local_idempotency_conflict", 409)
        else:
            atomic_json(record, {"endpoint": self.client.url, "scope": self.client._recovery.scope,
                                 "session_id": self.id, "request": body})
        return self.client.resume_solve(solve_id)

    def copy_local_model(self, project_dir, *, local_quota_mb=4096):
        """Verify the delivered native document and create an independent editable copy offline."""
        index = self.client._results_index
        record = index.read(self.id)
        return model_files.copy_result(index.folder(record), record, project_dir, local_quota_mb=local_quota_mb)

    def open_local_model(self, project_dir, *, local_quota_mb=4096):
        """Open a verified working copy of a commercial result. Never edit the receipt's original."""
        target = self.copy_local_model(project_dir, local_quota_mb=local_quota_mb)
        return self.client.open_local_model(target)

    def local_result_dir(self):
        """Return the most recently downloaded folder for this job without fetching any files."""
        index = self.client._results_index
        return index.folder(index.read(self.id))

    def verify_results(self):
        """Check every delivered file against the private receipt, entirely offline."""
        return self.client._results_index.verify(self.id)

    def results(self, result_dir, *, local_quota_mb=4096, progress=None):
        """Resume result delivery. Optional progress(event) observes local bytes and SHA checks."""
        root = outside_checkout(Path(result_dir))
        with self.client._recovery.track("download", self.id, self.id, result_dir=str(root), local_quota_mb=local_quota_mb):
            return self._results(root, local_quota_mb, self.status(), progress=progress)

    def collect(self, result_dir, *, local_quota_mb=4096, progress=None):
        """First delivery only. Skip existing copies, partially transferred files and pending operations."""
        if type(local_quota_mb) is not int or local_quota_mb < 1:
            raise ApiError("local_result_quota", 409)
        status = self.status()
        if status["id"] != self.id or not waiting_results([status]):
            raise ApiError("result_no_longer_waiting", 409)
        if self.client._results_index.path(self.id).exists():
            raise ApiError("result_already_indexed", 409)
        if self.client._recovery.path("download", self.id).exists():
            raise ApiError("result_recovery_pending", 409)
        root = outside_checkout(Path(result_dir))
        with self.client._recovery.track("download", self.id, self.id, fresh=True,
                                         result_dir=str(root), local_quota_mb=local_quota_mb):
            return self._results(root, local_quota_mb, status, fresh=True, progress=progress)

    def _results(self, root, local_quota_mb, status, *, fresh=False, progress=None):
        if status["state"] not in TERMINAL or status["state"] == "expired":
            raise ApiError("outputs_unavailable", 409)
        files = status["outputs"]
        target = child(root, self.id)
        report = _DownloadProgress(self.id, files, progress)
        report.emit("checking")
        self._download(files, root, target, f"/v1/jobs/{self.id}/outputs", local_quota_mb, fresh=fresh, report=report)
        # Verified files are useful offline even if confirmation is interrupted.
        self.client._results_index.remember(status, root)
        report.emit("confirming")
        self.client.request("POST", f"/v1/jobs/{self.id}/ack", {})
        report.emit("complete")
        return target

    def _download(self, files, root, target, prefix, local_quota_mb, *, fresh=False, report=None):
        target.parent.mkdir(parents=True, exist_ok=True)
        staging = child(root, "." + self.id + "." + target.name + ".scs-parts")
        # Preserve the original results staging name for existing client resumes.
        if target.name == self.id:
            staging = child(root, "." + self.id + ".scs-parts")
        if fresh and (target.exists() or staging.exists()):
            raise ApiError("local_result_target_exists", 409)
        existing = tree_bytes(root)
        need = 0
        for index, entry in enumerate(files):
            path = child(target, entry["path"])
            part = child(staging, str(index) + ".part")
            if not (path.exists() and path.stat().st_size == entry["size"] and digest(path) == entry["sha256"]):
                need += max(0, entry["size"] - (part.stat().st_size if part.exists() else 0))
        if existing + need > local_quota_mb * MIB:
            raise ApiError("local_result_quota", 409)
        if shutil.disk_usage(root).free < need:
            raise ApiError("local_disk_full", 409)
        try:
            target.mkdir(exist_ok=not fresh)
            staging.mkdir(exist_ok=not fresh)
        except FileExistsError:
            raise ApiError("local_result_target_exists", 409) from None
        for index, entry in enumerate(files):
            path = child(target, entry["path"])
            path.parent.mkdir(parents=True, exist_ok=True)
            if fresh and path.exists():
                raise ApiError("local_result_target_exists", 409)
            if path.exists() and path.stat().st_size == entry["size"] and digest(path) == entry["sha256"]:
                if report:
                    report.verified_file(entry["size"])
                continue
            partial = child(staging, str(index) + ".part")
            if fresh:
                try:
                    partial.touch(exist_ok=False)
                except FileExistsError:
                    raise ApiError("local_result_target_exists", 409) from None
            if partial.exists() and partial.stat().st_size > entry["size"]:
                partial.unlink()
            if report:
                report.emit("receiving", partial.stat().st_size if partial.exists() else 0)
            attempts = 0
            while not partial.exists() or partial.stat().st_size < entry["size"]:
                offset = partial.stat().st_size if partial.exists() else 0
                try:
                    raw = self.client.request("GET", f"{prefix}/{index}?offset={offset}", raw=True)
                    if len(raw) > entry["size"] - offset or (not raw and offset != entry["size"]):
                        raise ApiError("invalid_download_chunk", 409)
                    with partial.open("ab") as stream:
                        stream.write(raw)
                        stream.flush()
                        os.fsync(stream.fileno())
                    if report:
                        report.transferred += len(raw)
                        report.emit("receiving", offset + len(raw))
                    attempts = 0
                except ApiError as error:
                    if error.code != "connection_unavailable" or attempts >= 4:
                        raise
                    if report:
                        report.emit("retrying", offset)
                    time.sleep(0.2 * 2**attempts)
                    attempts += 1
            if report:
                report.emit("verifying", entry["size"])
            if digest(partial) != entry["sha256"]:
                partial.unlink()
                raise ApiError("result_whole_sha256_mismatch_retry_results", 409)
            if fresh:
                # Atomic no-replace on Windows. On POSIX link within the same filesystem.
                try:
                    if os.name == "nt":
                        os.rename(partial, path)
                    else:
                        os.link(partial, path)
                        partial.unlink()
                except FileExistsError:
                    raise ApiError("local_result_target_exists", 409) from None
            else:
                os.replace(partial, path)
            if report:
                report.verified_file(entry["size"])
        if fresh:
            try:
                staging.rmdir()
            except OSError:
                pass  # Leave any unrelated files created during the transfer untouched.
        else:
            shutil.rmtree(staging)
