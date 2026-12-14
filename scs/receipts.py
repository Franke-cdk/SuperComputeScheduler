"""Private, per-device index of downloaded results. All reads work offline."""
from __future__ import annotations

import hashlib
import json
import math
import re
import time
import uuid
from pathlib import Path

from .common import ROOT, Problem, atomic_json, child, digest, read_json, relative_name


LABELS = ("client", "project", "name", "software", "version")


def checksum(item):
    return hashlib.sha256(json.dumps(item, sort_keys=True, allow_nan=False).encode()).hexdigest()


def checked_bytes(folder, outputs, filename, limit):
    """Parse previews from the same bounded bytes that passed the hash check."""
    entry = next((f for f in outputs if f["path"] == filename), None)
    if not entry:
        return None
    if type(entry["size"]) is not int or not 0 <= entry["size"] <= limit:
        raise Problem("preview_too_large")
    path = child(folder, filename)
    if not path.is_file():
        raise Problem("result_file_missing")
    with path.open("rb") as stream:
        raw = stream.read(entry["size"] + 1)
    if len(raw) != entry["size"] or hashlib.sha256(raw).hexdigest() != entry["sha256"]:
        raise Problem("result_whole_sha256_mismatch_retry_results")
    return raw


class ResultIndex:
    def __init__(self, state, scope):
        self.directory = child(state, "result-index/" + scope)
        self.scope = scope

    def path(self, identifier):
        return child(self.directory, str(uuid.UUID(identifier)) + ".json")

    def remember(self, job, root, *, existing=False):
        if not job.get("mine") or not job["outputs"]:
            return
        target = self.path(job["id"])
        if existing and target.exists():
            return
        # Do not retain inputs, program arguments, tokens, machine details, logs or file contents.
        item = {key: job[key] for key in LABELS}
        item.update(id=job["id"], root=str(root), scope=self.scope, state=job["state"],
                    indexed_at=time.time(), outputs=[{k: f[k] for k in ("path", "size", "sha256")}
                                                    for f in job["outputs"]])
        if "model_backend" in job:
            item["model_backend"] = job["model_backend"]
        if prior := job.get("continued_from"):
            item["continued_from"] = {key: prior[key] for key in ("job_id", "epoch", "target_epoch")}
        atomic_json(target, {"schema": 1, "record": item, "checksum": checksum(item)})

    def read(self, identifier):
        key = str(uuid.UUID(identifier))
        try:
            data = read_json(self.path(key))
            row = data["record"]
            if (data["schema"] != 1 or data["checksum"] != checksum(row) or row["scope"] != self.scope
                    or row["id"] != key or not Path(row["root"]).is_absolute()
                    or not all(isinstance(row[k], str) for k in LABELS)
                    or not isinstance(row["state"], str) or not math.isfinite(row["indexed_at"])
                    or not 0 < row["indexed_at"] < 10**10 or not row["outputs"]):
                raise ValueError()
            seen = set()
            if prior := row.get("continued_from"):
                if (not isinstance(prior, dict) or str(uuid.UUID(prior["job_id"])) != prior["job_id"]
                        or not all(type(prior[k]) is int for k in ("epoch", "target_epoch"))):
                    raise ValueError()
            for entry in row["outputs"]:
                name = relative_name(entry["path"]).casefold()
                if (name in seen or type(entry["size"]) is not int or entry["size"] < 0
                        or not re.fullmatch("[0-9a-f]{64}", entry["sha256"])):
                    raise ValueError()
                seen.add(name)
            return row
        except FileNotFoundError:
            raise Problem("local_result_not_indexed", 404) from None
        except (OSError, KeyError, ValueError, TypeError, OverflowError, AttributeError, Problem, RecursionError):
            raise Problem("local_result_index_damaged", 409) from None

    def list(self, query=""):
        match = query.strip().casefold()
        entries, skipped = [], 0
        for path in self.directory.glob("*.json"):
            try:
                row = self.read(path.stem)
            except (ValueError, Problem):
                skipped += 1
                continue
            if match and not any(match in row[key].casefold() for key in (*LABELS, "id")):
                continue
            entry = {key: row[key] for key in (*LABELS, "id", "state", "indexed_at")}
            entry.update(file_count=len(row["outputs"]), bytes=sum(f["size"] for f in row["outputs"]))
            entries.append(entry)
        return sorted(entries, key=lambda r: r["indexed_at"], reverse=True), skipped

    @staticmethod
    def folder(row):
        root = Path(row["root"])
        if root != root.resolve() or root == ROOT or ROOT in root.parents:
            raise Problem("unsafe_local_result_path")
        folder = child(root, row["id"])
        if not folder.is_dir():
            raise Problem("directory_unavailable")
        return folder

    def verify(self, identifier):
        row = self.read(identifier)
        folder = self.folder(row)
        missing, changed, unreadable = [], [], []
        for entry in row["outputs"]:
            try:
                file = child(folder, entry["path"])
                if not file.is_file():
                    missing.append(entry["path"])
                elif file.stat().st_size != entry["size"] or digest(file) != entry["sha256"]:
                    changed.append(entry["path"])
            except (OSError, Problem):
                unreadable.append(entry["path"])
        return {"ok": not (missing or changed or unreadable), "total": len(row["outputs"]),
                "missing": missing, "changed": changed, "unreadable": unreadable}
