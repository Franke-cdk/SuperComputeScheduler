"""Native simulation files. Only explicit client actions can launch a local application."""
from __future__ import annotations

import hashlib
import math
import os
import shutil
import uuid
from pathlib import Path

from .common import CHUNK, MIB, ROOT, Problem, child, digest, outside_checkout, read_json, tree_bytes

INPUTS = {"fdtd": "model.fsp", "mode": "model.lms", "comsol": "model.mph", "model-solve": "model.json"}
OUTPUTS = dict(INPUTS, comsol="solved.mph")
NATIVE = {".fsp": "fdtd", ".lms": "mode", ".mph": "comsol"}


def kind(path):
    path = Path(path)
    if path.name == "model.json":
        return "model-solve"
    try:
        return NATIVE[path.suffix.casefold()]
    except KeyError:
        raise Problem("unsupported_local_model") from None


def demo_parameters(data):
    try:
        length, source = float(data["length"]), float(data["source"])
        points = int(data["points"])
        if (math.isfinite(source) and 0 < length <= 1e6 and 3 <= points <= 10001
                and float(data["points"]) == points):
            return dict(length=length, source=source, points=points)
    except (KeyError, ValueError, TypeError, OverflowError):
        pass
    raise Problem("invalid_local_demo")


def source_file(path):
    path = Path(path).expanduser().absolute()
    if path.resolve() != path or not path.is_file() or not path.stat().st_size:
        raise Problem("invalid_local_model")
    if kind(path) == "model-solve":
        if path.stat().st_size > 65536:
            raise Problem("invalid_local_demo")
        try:
            demo_parameters(read_json(path))
        except (ValueError, RecursionError):
            raise Problem("invalid_local_demo") from None
    return path


def artifact(job):
    """Recognize only the agreed output of a successful simulation, including older receipts."""
    if job.get("state") not in ("returning", "completed"):
        return None
    backend = job.get("model_backend", job.get("software"))
    if not isinstance(backend, str) or backend not in OUTPUTS:
        return None
    for entry in job["outputs"]:
        if entry["path"] == OUTPUTS[backend] and entry["size"] > 0:
            return entry
    return None


def working_copy(path, project_dir, *, local_quota_mb=4096, expected=None):
    """Isolate a single chosen model. Never scan or import the source's siblings."""
    source = source_file(path)
    if not str(project_dir).strip() or type(local_quota_mb) is not int or local_quota_mb < 1:
        raise Problem("invalid_model_project")
    project = outside_checkout(Path(project_dir))
    models = child(project, "models")
    size = source.stat().st_size
    if expected is not None and (source.name != expected["path"] or size != expected["size"]):
        raise Problem("result_whole_sha256_mismatch_retry_results", 409)
    if tree_bytes(models) + size > local_quota_mb * MIB:
        raise Problem("local_model_quota")
    if shutil.disk_usage(project).free < size:
        raise Problem("local_disk_full")
    folder = child(project, "models/local-" + str(uuid.uuid4()))
    folder.mkdir(parents=True, exist_ok=False)
    target = folder / INPUTS[kind(source)]
    sha = hashlib.sha256()
    try:
        with source.open("rb") as inp, target.open("xb") as out:
            remaining = size
            while remaining:
                data = inp.read(min(remaining, CHUNK))
                if not data:
                    raise Problem("local_model_changed", 409)
                out.write(data)
                sha.update(data)
                remaining -= len(data)
            if inp.read(1):
                raise Problem("local_model_changed", 409)
        if expected is not None and sha.hexdigest() != expected["sha256"]:
            raise Problem("result_whole_sha256_mismatch_retry_results", 409)
        if digest(target) != sha.hexdigest() or digest(source) != sha.hexdigest():
            raise Problem("local_model_changed", 409)
        return target
    except Exception:
        target.unlink(missing_ok=True)
        try:
            folder.rmdir()
        except OSError:
            pass
        raise


def copy_result(folder, job, project_dir, *, local_quota_mb=4096):
    entry = artifact(job)
    if not entry:
        raise Problem("native_model_unavailable", 409)
    folder = Path(folder)
    if folder.resolve() != folder or folder == ROOT or ROOT in folder.parents:
        raise Problem("unsafe_local_result_path")
    return working_copy(child(folder, entry["path"]), project_dir, local_quota_mb=local_quota_mb, expected=entry)


def open_native(path):
    """Open one explicitly requested document using its local Windows association. No shell command."""
    path = source_file(path)
    if kind(path) == "model-solve":
        raise Problem("use_builtin_editor")
    if os.name != "nt":
        raise Problem("local_association_unavailable")
    try:
        os.startfile(str(path), "open")
    except OSError:
        raise Problem("local_association_unavailable") from None
    return path
