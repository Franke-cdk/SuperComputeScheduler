"""Small, private write-ahead markers for unfinished SDK operations.

Only this directory is enumerated. A saved job specification alone never queues a retry.
"""
import hashlib
import json
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from .common import Problem, atomic_json, child, read_json


KINDS = {"upload", "download", "save", "solve"}
RETRYABLE = {"connection_unavailable", "offset_conflict", "whole_sha256_mismatch_file_reset",
             "result_whole_sha256_mismatch_retry_results", "invalid_download_chunk",
             "local_disk_full", "local_result_quota"}
_guard = threading.RLock()
_active = set()


class Recovery:
    def __init__(self, client):
        identity = json.dumps([client.url, client.device, client.token]).encode()
        self.scope = hashlib.sha256(identity).hexdigest()
        self.folder = child(client.state, "pending/" + self.scope)

    def path(self, kind, identifier):
        if kind not in KINDS:
            raise Problem("unknown_recovery_kind")
        return child(self.folder, kind + "-" + str(uuid.UUID(identifier)) + ".json")

    def read(self, kind, identifier):
        path = self.path(kind, identifier)
        with _guard:
            if path in _active:
                raise Problem("recovery_in_progress", 409)
            try:
                if path.stat().st_size > 65536:
                    raise ValueError()
                item = read_json(path)
                if (item["scope"] != self.scope or item["kind"] != kind or item["id"] != str(uuid.UUID(identifier))
                        or item["job_id"] != str(uuid.UUID(item["job_id"]))
                        or (kind in {"upload", "download"} and item["id"] != item["job_id"])
                        or type(item["started"]) not in (int, float) or not 0 < item["started"] < 10**10
                        or not isinstance(item.get("name", ""), str)):
                    raise ValueError()
                if kind == "solve" and item["revision_id"] != str(uuid.UUID(item["revision_id"])):
                    raise ValueError()
                if kind == "download" and (not Path(item["result_dir"]).is_absolute()
                                           or type(item["local_quota_mb"]) is not int):
                    raise ValueError()
                return item
            except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
                raise Problem("recovery_not_found", 404) from None

    def list(self):
        items = []
        for path in self.folder.glob("*.json"):
            kind, _, identifier = path.stem.partition("-")
            try:
                item = self.read(kind, identifier)
            except (ValueError, Problem):
                continue
            # Do not expose local paths, credentials, parameters or input manifests.
            items.append({k: item[k] for k in ("kind", "id", "job_id", "started", "name",
                                              "revision_id", "local_quota_mb") if k in item})
        return sorted(items, key=lambda item: item["started"], reverse=True)

    def dismiss(self, kind, identifier):
        with _guard:
            self.read(kind, identifier)
            self.path(kind, identifier).unlink(missing_ok=True)

    @contextmanager
    def track(self, kind, identifier, job_id, *, request=None, fresh=False, **details):
        path = self.path(kind, identifier)
        with _guard:
            if path in _active:
                raise Problem("recovery_in_progress", 409)
            previous = path.exists()
            if fresh and previous:
                raise Problem("result_recovery_pending", 409)
            if request is not None:
                fingerprint = hashlib.sha256(json.dumps(request, sort_keys=True).encode()).hexdigest()
                if previous and self.read(kind, identifier).get("fingerprint") != fingerprint:
                    raise Problem("local_idempotency_conflict", 409)
                details["fingerprint"] = fingerprint
            atomic_json(path, dict(kind=kind, id=identifier, job_id=job_id, scope=self.scope,
                                   started=time.time(), **details))
            _active.add(path)
        remove = False
        try:
            yield previous
            remove = True
        except Problem as error:
            # A definite initial rejection is not an interrupted operation. A failed
            # retry remains available until the user resolves or dismisses it.
            remove = not previous and error.status < 500 and error.code not in RETRYABLE
            if fresh and error.code in {"local_result_quota", "local_disk_full"}:
                # First-delivery space checks run before creating transfer files.
                remove = True
            raise
        finally:
            with _guard:
                _active.discard(path)
                if remove:
                    path.unlink(missing_ok=True)
