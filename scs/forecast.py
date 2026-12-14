"""Predict a queue snapshot without reserving resources, starting jobs or changing their order."""
from __future__ import annotations

import heapq
import math
from collections import Counter

RESOURCES = ("cpu", "ram_mb", "gpu", "vram_mb")
SOURCE = "declared runtime + current priority order + resource backfill"
MAX_PROBES = 20_000


class Allocation:
    """The running resources checked for dispatch. Scratch is reserved at admission."""
    def __init__(self, config, running):
        self.config = config
        self.resources = Counter()
        self.licenses = Counter()
        self.owners = Counter()
        self.interactive = 0
        for job in running:
            self.change(job, 1)

    def change(self, job, delta):
        self.owners[job["owner"]] += delta
        self.interactive += delta * (job["mode"] == "interactive")
        for key in RESOURCES:
            self.resources[key] += delta * job["resources"][key]
        for key, count in job["licenses"].items():
            self.licenses[key] += delta * count

    def reason(self, job):
        owner = job["owner"]
        if job["mode"] == "interactive" and self.interactive >= self.config["policy"].get("max_interactive_sessions", 2):
            return "interactive_session_limit"
        if self.owners[owner] >= self.config["users"][owner]["max_running"]:
            return "user_concurrency_limit"
        for key in RESOURCES:
            if self.resources[key] + job["resources"][key] > self.config["capacity"][key]:
                return "waiting_" + key
        for key, count in job["licenses"].items():
            if self.licenses[key] + count > self.config["licenses"].get(key, 0):
                return "waiting_license_" + key
        return None


def project(config, running, ranked, now):
    """Hold the current rank fixed and retry blocked work at each simulated release.

    Overdue jobs keep their reservations. A bounded number of resource checks avoids
    delaying the real scheduler behind long simulations on a busy controller.
    """
    if not ranked:
        return {}
    running = list(running)
    allocation = Allocation(config, running)
    releases = []
    overdue = False
    for job in running:
        end = job["started"] + job["estimated_seconds"]
        if end <= now:
            overdue = True
        else:
            heapq.heappush(releases, (end, job["id"], job))
    result = {j["id"]: {"queue_position": i, "queue_size": len(ranked),
                         "estimated_start": None, "wait_seconds": None, "constraint": None,
                         "confidence": "unknown_horizon"} for i, j in enumerate(ranked, 1)}
    pending = ranked
    at = now
    budget = max(MAX_PROBES, len(ranked) * 4)
    while pending:
        blocked = []
        for job in pending:
            if not budget:
                return result
            budget -= 1
            row = result[job["id"]]
            reason = allocation.reason(job)
            if at == now:
                row["constraint"] = reason
            if reason:
                blocked.append(job)
                continue
            row.update(estimated_start=at, wait_seconds=math.ceil(at - now), confidence="low")
            allocation.change(job, 1)
            heapq.heappush(releases, (at + job["estimated_seconds"], job["id"], job))
        if not blocked:
            break
        if not releases:
            for job in blocked:
                result[job["id"]]["confidence"] = "unknown_overdue" if overdue else "unknown_capacity"
            break
        at = releases[0][0]
        while releases and releases[0][0] == at:
            allocation.change(heapq.heappop(releases)[2], -1)
        pending = blocked
    return result


def estimate(job, now, projection):
    """Use heuristic ranges, never present an overdue dependency as starting now."""
    seconds = job["estimated_seconds"]
    result = {"source": SOURCE, "updated": now, "runtime_seconds": seconds,
              "estimated_start": None, "start_range": None, "completion_range": None,
              "confidence": "unknown"}
    if job["state"] == "queued":
        result.update(projection[job["id"]])
        if result["estimated_start"] is not None:
            delay = result["estimated_start"] - now
            low, high = now + delay * 0.5, now + delay * 2 + 5
            result.update(start_range=[low, high], completion_range=[low + seconds * 0.5, high + seconds * 2])
    elif job["state"] == "running":
        result["estimated_start"] = job["started"]
        left = job["started"] + seconds - now
        if left > 0:
            result.update(confidence="low", completion_range=[now + left * 0.5, now + left * 2 + 5])
        else:
            result["confidence"] = "unknown_overdue"
    return result
