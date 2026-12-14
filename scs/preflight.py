"""Local inspection and the small, allowlisted request used for admission previews."""
from __future__ import annotations

import json
from pathlib import Path

from .common import MAX_FILE_BYTES, MAX_JSON, MIB, Problem, digest, input_files, positive

DEFAULT_RESOURCES = {"cpu": 1, "ram_mb": 256, "gpu": 0, "vram_mb": 0, "scratch_mb": 64}
SUMMARY_FIELDS = {"software", "version", "mode", "resources", "toolboxes", "estimated_seconds",
                  "file_count", "input_bytes"}


def minimum_scratch_mb(input_bytes, *, pool=False):
    """Controller admission requires room for at least twice the input bytes."""
    floor = 1
    if pool:
        from .pool import LIMITS
        floor = LIMITS["scratch_mb"][0]
    return max(floor, (input_bytes * 2 + MIB - 1) // MIB)


def labels(body):
    result = {}
    for key in ("client", "project", "name"):
        label = body.get(key, "")
        if not isinstance(label, str) or not 1 <= len(label) <= 100 or any(ord(c) < 32 for c in label):
            raise Problem("invalid_" + key)
        result[key] = label
    return result


def parameters(body):
    value = body.get("params", {})
    try:
        if isinstance(value, dict) and len(json.dumps(value, allow_nan=False)) <= 32000:
            return value
    except (TypeError, ValueError, RecursionError):
        pass
    raise Problem("invalid_params")


def check_summary(body):
    if (set(body) != SUMMARY_FIELDS
            or not all(isinstance(body[k], str) for k in ("software", "version", "mode"))
            or not isinstance(body["toolboxes"], list)
            or any(not isinstance(item, str) for item in body["toolboxes"])):
        raise Problem("invalid_preflight")
    resources = body["resources"]
    if (not isinstance(resources, dict) or set(resources) - set(DEFAULT_RESOURCES)
            or any(type(v) is not int for v in resources.values())):
        raise Problem("invalid_resources")
    positive(body["estimated_seconds"], "estimated_seconds", 1, 7 * 86400)
    count = positive(body["file_count"], "file_count", 0)
    positive(body["input_bytes"], "input_bytes", 0, count * MAX_FILE_BYTES)


def summarize(source: Path, spec, expected_inputs=None, *, selected=None):
    """Only read file contents when the caller explicitly supplied a reference manifest."""
    labels(spec)
    parameters(spec)
    body = {key: spec[key] for key in SUMMARY_FIELDS - {"file_count", "input_bytes"}}
    body.update(file_count=0, input_bytes=0)
    check_summary(body)
    # Match the SDK's JSON transport size, using fixed lengths for UUID and SHA-256.
    length = len(json.dumps(dict(spec, id="0" * 36, inputs=[]), allow_nan=False))
    if length > MAX_JSON:
        raise Problem("request_too_large", 413)
    if not source.is_dir():
        raise Problem("draft_inputs_changed" if expected_inputs is not None else "invalid_folders")
    paths, folders = set(), set()
    for name, path in (input_files(source) if selected is None else selected):
        key = name.casefold()
        parts = key.split("/")
        parents = {"/".join(parts[:end]) for end in range(1, len(parts))}
        if key in paths or key in folders or paths.intersection(parents):
            raise Problem("duplicate_or_overlapping_path")
        paths.add(key)
        folders.update(parents)
        size = positive(path.stat().st_size, "file_size", 0, MAX_FILE_BYTES)
        entry = {"path": name, "size": size, "sha256": "0" * 64}
        index = body["file_count"]
        length += len(json.dumps(entry)) + (2 if index else 0)
        if length > MAX_JSON:
            raise Problem("request_too_large", 413)
        if expected_inputs is not None:
            entry["sha256"] = digest(path)
            if index >= len(expected_inputs) or entry != expected_inputs[index]:
                raise Problem("draft_inputs_changed", 409)
        body["file_count"] += 1
        body["input_bytes"] += size
    if expected_inputs is not None and body["file_count"] != len(expected_inputs):
        raise Problem("draft_inputs_changed", 409)
    return body
