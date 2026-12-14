"""Admin policy review. Called with the controller lock held, never writes state."""
import copy
import hashlib
import json

from . import config as configuration
from .common import ACTIVE, Problem


SECTIONS = ("capacity", "licenses", "policy")
FIELDS = {"capacity": {"cpu", "ram_mb", "gpu", "vram_mb", "scratch_mb"},
          "policy": {"retention_seconds", "upload_ttl_seconds", "tick_seconds", "max_job_seconds",
                     "max_files", "max_interactive_sessions"}}
USER_FIELDS = ("max_running", "scratch_mb", "weight", "priority")


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()


def public_policy(config):
    """Only editable values and public roles participate in conflict detection."""
    data = {section: {key: value for key, value in config[section].items()
                      if section == "licenses" or key in FIELDS[section]} for section in SECTIONS}
    data["users"] = {name: {key: user[key] for key in ("role", *USER_FIELDS)}
                     for name, user in config["users"].items()}
    data["revision"] = fingerprint(data)
    return data


def prepare(config, patch):
    if not isinstance(patch, dict) or set(patch) - {*SECTIONS, "users"}:
        raise Problem("unknown_policy_section")
    if not isinstance(patch.get("users", {}), dict):
        raise Problem("invalid_user_policy")
    updated, changes = copy.deepcopy(config), []

    def edit(section, fields, target, allowed, user=None):
        if not isinstance(fields, dict) or set(fields) - set(allowed):
            raise Problem("invalid_user_policy" if user else "unknown_policy_field")
        for key, value in fields.items():
            if target[key] != value:
                change = dict(section=section, field=key, before=target[key], after=value)
                if user is not None:
                    change["user"] = user
                changes.append(change)
            target[key] = value

    for section in SECTIONS:
        allowed = set(updated[section])
        if section in FIELDS:
            allowed &= FIELDS[section]
        edit(section, patch.get(section, {}), updated[section], allowed)
    for name, fields in patch.get("users", {}).items():
        if name not in updated["users"]:
            raise Problem("invalid_user_policy")
        edit("users", fields, updated["users"][name], USER_FIELDS, name)
    configuration.validate(updated)
    return updated, changes


def review(config, jobs, used, licenses, patch, now, expected_revision=None):
    revision = public_policy(config)["revision"]
    if expected_revision is not None and expected_revision != revision:
        raise Problem("policy_changed_reload", 409)
    updated, changes = prepare(config, patch)
    policy, old = updated["policy"], config["policy"]
    blockers = []
    affected = {key: [] for key in ("retention_shortened", "retention_due", "unclaimed_due",
                                     "upload_shortened", "upload_due", "runtime_shortened", "runtime_due",
                                     "over_concurrency")}
    scratch = {name: 0 for name in updated["users"]}
    running = {name: [] for name in updated["users"]}
    sessions = 0
    largest = {"capacity": {}, "licenses": {}}
    for job in jobs:
        state, owner, key = job["state"], job["owner"], job["id"]
        if state == "expired":
            continue
        if owner in scratch:
            scratch[owner] += job["resources"]["scratch_mb"]
        if state in ACTIVE:
            for section, field in (("capacity", "resources"), ("licenses", "licenses")):
                for name, amount in job[field].items():
                    largest[section][name] = max(largest[section].get(name, 0), amount)
        if state == "running":
            sessions += int(job["mode"] == "interactive")
            if owner in running:
                running[owner].append(key)
            if policy["max_job_seconds"] < old["max_job_seconds"]:
                affected["runtime_shortened"].append(key)
                if now - job["started"] > policy["max_job_seconds"]:
                    affected["runtime_due"].append(key)
        elif state == "uploading":
            if policy["upload_ttl_seconds"] < old["upload_ttl_seconds"]:
                affected["upload_shortened"].append(key)
                if now - job["updated"] > policy["upload_ttl_seconds"]:
                    affected["upload_due"].append(key)
        elif state != "queued" and policy["retention_seconds"] < old["retention_seconds"]:
            affected["retention_shortened"].append(key)
            if now - job.get("finished", job["updated"]) > policy["retention_seconds"]:
                affected["retention_due"].append(key)
                if state == "returning":
                    affected["unclaimed_due"].append(key)

    def require(section, field, minimum, code, user=None):
        requested = updated[section][user][field] if user else updated[section].get(field, 0)
        if requested < minimum:
            issue = dict(code=code, section=section, field=field, minimum=minimum, requested=requested)
            if user is not None:
                issue["user"] = user
            blockers.append(issue)

    if "max_interactive_sessions" in policy:
        require("policy", "max_interactive_sessions", sessions, "new_session_capacity_below_reservations")
    for section, reserved in (("capacity", used), ("licenses", licenses)):
        for field in sorted(set(reserved) | set(largest[section])):
            current, biggest = reserved.get(field, 0), largest[section].get(field, 0)
            code = "new_capacity_below_reservations" if current >= biggest else "new_capacity_would_strand_job"
            require(section, field, max(current, biggest), code)
    for name, user in updated["users"].items():
        require("users", "scratch_mb", scratch[name], "new_user_quota_below_reservations", name)
        if user["max_running"] < min(config["users"][name]["max_running"], len(running[name])):
            affected["over_concurrency"].extend(sorted(running[name])[user["max_running"]:])

    # A job crossing a shortened deadline or a different set of affected jobs invalidates
    # the preview. Ordinary telemetry and progress updates must not break the confirmation.
    applicable = bool(changes) and not blockers
    context = {key: sorted(values) for key, values in affected.items()}
    preview_id = fingerprint([revision, patch, context]) if applicable else None
    report = dict(revision=revision, changes=changes, blockers=blockers, applicable=applicable,
                  impact={key: len(values) for key, values in affected.items()}, preview_id=preview_id)
    return updated, report
