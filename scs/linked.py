"""A linked project is a local allowlist, never an unrestricted disk mount or a file watcher."""
from __future__ import annotations

import hashlib
import json
import os
import uuid
from pathlib import Path

from .common import ROOT, Problem, atomic_json, child, digest, positive, read_json, relative_name
from .model_files import INPUTS, NATIVE, source_file
from .preflight import DEFAULT_RESOURCES, check_summary, labels, minimum_scratch_mb, summarize

CONFIG = "scs-link.json"
SCRIPT = "scs_adapter.py"
RESULTS = "SCS-Results"
TEMPLATE = Path(__file__).with_name("adapter_template.py")
RESERVED = {CONFIG, "client.json", "admin.json", "config.json", "device.json", "desktop.json",
            "secrets.json", "credentials.json", "id_rsa", "id_ed25519"}
BACKENDS = {**NATIVE, ".py": "python", ".m": "matlab"}
SAMPLES = {"model.json": "model-solve", "numbers.json": "python-demo", "dataset.json": "neural-demo"}


def backend_of(entry):
    if Path(entry).name == "model.json":
        return "model-solve"
    backend = SAMPLES.get(entry) or BACKENDS.get(Path(entry).suffix.lower())
    if not backend:
        raise Problem("unsupported_project_entry")
    return backend


def checked_name(name):
    parts = relative_name(name).casefold().split("/")
    if (any(p.startswith(".") or p in {"__pycache__", "venv", RESULTS.casefold()} for p in parts)
            or parts[-1] in RESERVED or parts[-1].endswith((".pem", ".pfx", ".key", ".p12", ".sqlite", ".env"))):
        raise Problem("private_project_file")
    return name


def inputs(root, names, *, missing=None):
    if not isinstance(names, list) or not names:
        raise Problem("invalid_link_config")
    unique = set()
    for name in names:
        if not isinstance(name, str):
            raise Problem("invalid_link_config")
        path = child(root, checked_name(name))
        if name.casefold() in unique:
            raise Problem("linked_file_missing_or_duplicate")
        unique.add(name.casefold())
        if not path.is_file():
            if missing is None:
                raise Problem("linked_file_missing_or_duplicate")
            missing.append(name)
            continue
        yield name, path


def new_file(path, text):
    try:
        with path.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
    except FileExistsError:
        raise Problem("link_file_exists", 409) from None


def _template_versions():
    # A checkout may use CRLF. The generated adapter itself is written with LF.
    raw = TEMPLATE.read_bytes().replace(b"\r\n", b"\n")
    return (raw, raw.replace(b"\n", b"\r\n"))


def _scratch_plan(data, total, script_sha, *, output_mb, extra_mb, direct_output):
    """A local planning aid only. No prediction of arbitrary project code or solver caches."""
    positive(output_mb, "output_mb", 0)
    positive(extra_mb, "extra_mb", 0)
    if type(direct_output) is not bool:
        raise Problem("invalid_direct_output")
    kind = "solver"
    if backend_of(data["entry"]) == "python":
        template = any(hashlib.sha256(raw).hexdigest() == script_sha for raw in _template_versions())
        kind = "template_python" if template else "custom_python"
    minimum = minimum_scratch_mb(total, pool=data["software"] == "model-solve" and data["version"] == "pool-1")
    # The input and disposable Python working copy are already covered by the minimum.
    # A matched result may coexist in that working copy and the output tree.
    copies = 2 if kind == "template_python" and data["return_files"] and not direct_output else 1
    suggested = minimum + copies * output_mb + extra_mb
    requested = data["resources"].get("scratch_mb", DEFAULT_RESOURCES["scratch_mb"])
    return {"kind": kind, "input_bytes": total, "minimum_scratch_mb": minimum,
            "working_copy_bytes": total if kind == "template_python" else None,
            "output_mb": output_mb, "output_copies": copies, "extra_mb": extra_mb,
            "requested_mb": requested, "suggested_mb": suggested, "shortfall_mb": max(0, suggested-requested)}


class LinkedFolder:
    def __init__(self, client, folder):
        self.client = client
        self.root = Path(folder).expanduser().resolve()
        if not self.root.is_dir() or self.root == ROOT or ROOT in self.root.parents:
            raise Problem("invalid_link_folder")
        self.config = child(self.root, CONFIG)

    @property
    def result_dir(self):
        return child(self.root, RESULTS)

    def initialize(self, entry, *, software=None, version=None, files=(), return_files=None,
                   arguments=(), name=None, resources=None, estimated_seconds=30, local_quota_mb=4096,
                   params=None, toolboxes=(), client="Example Client", project="Linked project"):
        """Create a portable manifest and, for Python only, an editable server-side adapter."""
        if self.config.exists():
            raise Problem("link_file_exists", 409)
        entry = checked_name(Path(entry).as_posix())
        if entry.casefold() == SCRIPT:
            raise Problem("unsupported_project_entry")
        backend = backend_of(entry)
        catalog = [a for a in self.client.catalog() if a["backend"] == backend and not a.get("interactive_only")]
        software = software or ("python-trusted" if backend == "python" else backend)
        chosen = next((a for a in catalog if a["id"] == software), None)
        if not chosen:
            raise Problem("link_adapter_mismatch")
        selection = [entry, *files]
        list(inputs(self.root, selection))
        if backend == "python":
            script = child(self.root, SCRIPT)
            if not script.exists():
                new_file(script, TEMPLATE.read_text(encoding="utf-8"))
            selection.append(SCRIPT)
        data = dict(schema=1, client=client, project=project, name=name or Path(entry).stem,
                    entry=entry, files=selection, software=software, version=version or chosen["version"],
                    estimated_seconds=estimated_seconds, local_quota_mb=local_quota_mb,
                    resources=resources or dict(cpu=1, ram_mb=256, scratch_mb=64),
                    params=params or {}, toolboxes=list(toolboxes), arguments=list(arguments),
                    return_files=["results/**/*", "output/**/*"] if return_files is None else return_files)
        self._validate(data)
        new_file(self.config, json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n")
        return self.config

    def _validate(self, data, *, missing=None):
        required = {"schema", "client", "project", "name", "entry", "files", "software", "version",
                    "estimated_seconds", "local_quota_mb", "resources", "params", "toolboxes",
                    "arguments", "return_files"}
        if (not isinstance(data, dict) or set(data) != required or data["schema"] != 1
                or not isinstance(data["entry"], str) or not isinstance(data["params"], dict)
                or any(not isinstance(data[k], list) or not all(isinstance(v, str) for v in data[k])
                       for k in ("files", "return_files", "arguments", "toolboxes"))):
            raise Problem("invalid_link_config")
        backend = backend_of(data["entry"])
        if (data["entry"] not in data["files"] or data["entry"].casefold() == SCRIPT
                or (backend == "python" and SCRIPT not in data["files"])
                or any(not p or p.startswith("/") or ":" in p or "\\" in p or ".." in p.split("/")
                       for p in data["return_files"])):
            raise Problem("invalid_link_config")
        positive(data["local_quota_mb"], "local_quota_mb")
        labels(data)
        check_summary({**{key: data[key] for key in ("software", "version", "resources", "estimated_seconds", "toolboxes")},
                       "mode": "batch", "file_count": len(data["files"]), "input_bytes": 0})
        encoded = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False).replace("\n", os.linesep)
        if len(encoded.encode("utf-8")) + 1 > 128 * 1024:
            raise Problem("invalid_link_config")
        list(inputs(self.root, data["files"], missing=missing))
        return backend

    def _read(self, *, missing=None):
        try:
            config = child(self.root, CONFIG)
            with config.open("rb") as stream:
                raw = stream.read(128 * 1024 + 1)
            if len(raw) > 128 * 1024:
                raise Problem("invalid_link_config")
            data = json.loads(raw.decode("utf-8"))
            self._validate(data, missing=missing)
        except FileNotFoundError:
            raise Problem("link_not_initialized") from None
        except (ValueError, RecursionError):
            raise Problem("invalid_link_config") from None
        return data, raw

    def settings(self):
        return self._read()[0]

    def _diagnosis(self):
        missing = []
        data, raw = self._read(missing=missing)
        python = backend_of(data["entry"]) == "python"
        def role(name):
            if name == data["entry"]:
                return "entry"
            return "adapter" if python and name == SCRIPT else "dependency"
        # Bind a proposed edit to the reviewed config bytes and missing set, not just a timestamp.
        revision = hashlib.sha256(raw + b"\0" + json.dumps(missing).encode()).hexdigest()
        return data, {"ready": not missing, "revision": revision, "file_count": len(data["files"]),
                      "missing": [{"path": name, "role": role(name)} for name in missing]}

    def diagnose(self):
        """Local only. Check configured names without opening their contents or contacting a server."""
        return self._diagnosis()[1]

    def repair(self, replacements, *, revision, remove=()):
        """Update paths in one local write. Never move files, guess an adapter, or submit a job."""
        data, review = self._diagnosis()
        if revision != review["revision"]:
            raise Problem("link_repair_stale", 409)
        missing = {item["path"]: item["role"] for item in review["missing"]}
        if "adapter" in missing.values():
            raise Problem("link_restore_adapter")
        if (not isinstance(replacements, dict) or not isinstance(remove, (list, tuple))
                or not all(isinstance(name, str) for name in remove)
                or not all(isinstance(name, str) for name in replacements.values())
                or len(set(remove)) != len(remove) or set(replacements).intersection(remove)
                or not missing or set(replacements).union(remove) != set(missing)
                or any(missing[name] != "dependency" for name in remove)):
            raise Problem("invalid_link_repair")
        entry = data["entry"]
        if entry in replacements:
            if backend_of(replacements[entry]) != backend_of(entry):
                raise Problem("link_repair_backend")
            data["entry"] = replacements[entry]
        data["files"] = [replacements.get(name, name) for name in data["files"] if name not in remove]
        self._validate(data)
        if self.diagnose()["revision"] != revision:
            raise Problem("link_repair_stale", 409)
        atomic_json(self.config, data)
        return self.diagnose()

    def use_model_copy(self, path, *, expected=None):
        """Point this project's next submission at one explicitly chosen verified working copy."""
        original = digest(child(self.root, CONFIG))
        data = self.settings()
        if expected is not None and data != expected:
            raise Problem("linked_project_changed", 409)
        backend = backend_of(data["entry"])
        try:
            relative = source_file(path).relative_to(self.root)
        except ValueError:
            raise Problem("linked_entry_outside") from None
        if (backend not in INPUTS or len(relative.parts) != 3 or relative.parts[0] != "models"
                or not relative.parts[1].startswith("local-") or relative.name != INPUTS[backend]):
            raise Problem("invalid_local_model")
        name = relative.as_posix()
        data["files"] = [name if p == data["entry"] else p for p in data["files"]]
        data["entry"] = name
        self._validate(data)
        if digest(child(self.root, CONFIG)) != original:
            raise Problem("linked_project_changed", 409)
        atomic_json(self.config, data)
        return data

    def scratch_plan(self, *, output_mb=0, extra_mb=8, direct_output=False):
        """Estimate from the local allowlist, without a connection, config changes or job creation."""
        return self._estimate(self.settings(), output_mb=output_mb, extra_mb=extra_mb, direct_output=direct_output)

    def _estimate(self, data, *, output_mb, extra_mb, direct_output):
        self._validate(data)
        total, script_sha = 0, None
        for name, path in inputs(self.root, data["files"]):
            size = path.stat().st_size
            total += size
            if name == SCRIPT and backend_of(data["entry"]) == "python":
                limit = max(map(len, _template_versions()))
                if size <= limit:
                    with path.open("rb") as stream:
                        script_sha = hashlib.sha256(stream.read(limit + 1)).hexdigest()
        return _scratch_plan(data, total, script_sha, output_mb=output_mb,
                             extra_mb=extra_mb, direct_output=direct_output)

    def inspect(self, *, output_mb=0, extra_mb=8, direct_output=False):
        """Hash only explicitly selected files. No path, script or model is sent for preflight."""
        data = self.settings()
        backend = backend_of(data["entry"])
        if not any(a["id"] == data["software"] and a["backend"] == backend and not a.get("interactive_only")
                   for a in self.client.catalog()):
            raise Problem("link_adapter_mismatch")
        spec = {k: data[k] for k in ("name", "client", "project", "software", "version", "toolboxes",
                                     "resources", "estimated_seconds")}
        params = dict(data["params"])
        if backend == "python":
            params.update(entry=SCRIPT, project_entry=data["entry"], arguments=data["arguments"],
                          return_files=data["return_files"])
        elif backend == "matlab" and params.get("call") == "function":
            params["entry"] = Path(data["entry"]).stem
        elif backend == "model-solve" or backend not in SAMPLES.values():
            params["entry"] = data["entry"]
        if backend == "model-solve" and data["version"] == "pool-1":
            from .pool import read_model
            if not self.client.selected_peer:
                raise Problem("pool_grants_required", 403)
            if data["files"] != ["model.json"] or data["params"]:
                raise Problem("invalid_pool_model")
            read_model(child(self.root, "model.json"))
            params["peer"] = self.client.selected_peer
        spec.update(params=params, mode="batch")
        selected = list(inputs(self.root, data["files"]))
        summary = summarize(self.root, spec, selected=selected)
        report = self.client.request("POST", "/v1/preflight", summary)
        if backend == "model-solve" and data["version"] == "pool-1":
            report = self.client._peer_preview(report, params["peer"])
        spec["inputs"] = [{"path": name, "size": path.stat().st_size, "sha256": digest(path)}
                          for name, path in selected]
        total = sum(f["size"] for f in spec["inputs"])
        if total != summary["input_bytes"]:
            raise Problem("linked_project_changed", 409)
        script_sha = next((f["sha256"] for f in spec["inputs"] if f["path"] == SCRIPT), None)
        plan = _scratch_plan(data, total, script_sha, output_mb=output_mb,
                             extra_mb=extra_mb, direct_output=direct_output)
        return {"spec": spec, "report": report, "quota": data["local_quota_mb"], "scratch_plan": plan}

    def submit(self, *, reviewed=None, job_id=None):
        """Always re-read current settings and bytes, even if given an earlier review."""
        fresh = self.inspect()
        if reviewed is not None and (reviewed["spec"] != fresh["spec"] or reviewed["quota"] != fresh["quota"]):
            raise Problem("linked_project_changed", 409)
        if fresh["report"]["state"] == "blocked":
            raise Problem(fresh["report"]["reason"], 409)
        spec = dict(fresh["spec"], id=str(uuid.UUID(job_id)) if job_id else str(uuid.uuid4()))
        self.result_dir  # reject a linked or redirected destination before admission
        return self.client._stage(self.root, spec, linked_quota=fresh["quota"])

    def _job(self, identifier):
        job = self.client.job(identifier)
        record = read_json(child(self.client.state, "jobs/" + job.id + ".json"))
        self.client._check_record(record, job.id)
        if not record.get("linked_quota") or Path(record["source"]) != self.root:
            raise Problem("linked_job_mismatch", 409)
        return job, record["linked_quota"]

    def collect(self, identifier, *, progress=None):
        job, quota = self._job(identifier)
        return job.results(self.result_dir, local_quota_mb=quota, progress=progress)

    def run(self, *, timeout=3600, reviewed=None, progress=None):
        """Wait for compute and collect both successful outputs and failure diagnostics."""
        job = self.submit(reviewed=reviewed)
        state = job.wait(timeout=timeout)
        if not state["outputs"] or state["state"] == "expired":
            raise Problem("outputs_unavailable", 409)
        return self.collect(job.id, progress=progress)
