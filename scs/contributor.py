"""An explicitly enabled, time-limited outbound worker. No network listener or remote shell."""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .common import MIB, Problem, positive, read_json, state_lock
from .metrics import Metrics
from .pool import ensure, limits, model
from .winjob import JobObject


def capacity(folder, metrics=None):
    observation = (metrics or Metrics()).sample(folder)
    cores = os.cpu_count() or 1
    total = observation.get("ram_total_mb") or 0
    used = observation.get("ram_used_mb") or 0
    disk = observation["scratch_free_mb"]
    # Keep one logical CPU when possible, 512 MiB of RAM and disk for the owner.
    return {"cores": cores, "ram_total_mb": total, "ram_used_mb": used, "disk_free_mb": disk,
            "disk_total_mb": shutil.disk_usage(folder).total // MIB,
            "cpu_percent": observation.get("cpu_percent"),
            "limit": {"cpu": min(4, max(1, cores-1)), "ram_mb": min(4096, max(0,total-used-512)),
                      "scratch_mb": min(1024, max(0,disk-512))}}


def execute(task, directory):
    if os.name != "nt":
        raise Problem("pool_windows_required")
    requested = limits(task["resources"])
    params = model(task["model"])
    interpreter = Path(sys.executable).with_name("python.exe")
    with tempfile.TemporaryDirectory(prefix="task-", dir=directory) as temp:
        env = {k:v for k,v in os.environ.items() if k.upper() in {"SYSTEMROOT","WINDIR"}}
        env.update(TEMP=temp, TMP=temp)
        proc = subprocess.Popen([str(interpreter), "-B", "-I", "-S", str(Path(__file__).with_name("poisson.py"))],
                                env=env, cwd=temp, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
        job = None
        try:
            job = JobObject(proc, requested["ram_mb"], requested["cpu"])
            proc.communicate(json.dumps(params).encode("ascii"), timeout=12)
            result = Path(temp)/"values.json"
            ensure(proc.returncode == 0 and result.stat().st_size <= min(98304, requested["scratch_mb"]*MIB))
            return read_json(result)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)
            if job:
                job.close()


class Contribution:
    def __init__(self, client, cpu, ram_mb, scratch_mb, minutes):
        self.client = client
        self.budget = limits(dict(cpu=cpu,ram_mb=ram_mb,scratch_mb=scratch_mb))
        self.end = time.monotonic()+60*positive(minutes,"minutes",1,480)
        self.directory = client.state / "contribution"
        self.cancel = threading.Event()
        self.status = "starting"
        self.finished = self.active = 0
        self.thread = threading.Thread(target=self.run, daemon=True, name="scs-contribution")

    def fits(self):
        actual = capacity(self.client.state)["limit"]
        return all(actual[k] >= n for k,n in self.budget.items())

    def start(self):
        if os.name != "nt":
            raise Problem("pool_windows_required")
        ensure(self.fits(), "pool_capacity_unavailable")
        self.directory.mkdir(exist_ok=True)
        self.lock = state_lock(self.directory)
        self.thread.start()
        return self

    def stop(self, wait=True):
        self.cancel.set()
        if wait:
            self.thread.join(timeout=40)

    def perform(self, task):
        try:
            values = execute(task, self.directory)
        except Exception:
            values = None
        self.client.request("POST","/v1/pool/finish",dict(id=task["id"],nonce=task["nonce"],values=values))
        return values is not None

    def run(self):
        running = {}
        try:
            self.client.peers()
            with ThreadPoolExecutor(max_workers=self.budget["cpu"]) as workers:
                while not self.cancel.is_set() and time.monotonic() < self.end:
                    for future in list(running):
                        if future.done():
                            running.pop(future)
                            self.finished += int(future.result())
                    self.active = len(running)
                    if not self.fits():
                        self.status = "pressure"
                        self.client.request("POST", "/v1/pool/stop", {})
                        self.cancel.wait(3)
                        continue
                    self.status = "online"
                    if any(sum(r[k] for r in running.values()) >= n for k,n in self.budget.items()):
                        self.cancel.wait(0.15)
                        continue
                    task = self.client.request("POST","/v1/pool/pull",self.budget)["task"]
                    if task is not None:
                        ensure(set(task) == {"id","nonce","model","resources"})
                        ensure(str(uuid.UUID(task["id"])) == task["id"] and re.fullmatch("[0-9a-f]{48}",task["nonce"]))
                        model(task["model"])
                        requested = limits(task["resources"])
                        # Never rely solely on remote admission checks.
                        free = {k:n-sum(r[k] for r in running.values()) for k,n in self.budget.items()}
                        ensure(requested["cpu"] == 1 and all(requested[k] <= free[k] for k in free),
                               "pool_capacity_unavailable")
                        if self.cancel.is_set() or time.monotonic() >= self.end:
                            self.client.request("POST","/v1/pool/finish",
                                                dict(id=task["id"],nonce=task["nonce"],values=None))
                            break
                        running[workers.submit(self.perform, task)] = requested
                        self.active = len(running)
                    self.cancel.wait(0.15 if task or running else 1.8)
                self.status = "draining"
            for future in running:
                self.finished += int(future.result())
            self.status = "stopped"
        except Exception:
            self.status = "disconnected"
        finally:
            self.active = 0
            try:
                self.client.request("POST", "/v1/pool/stop", {})
            except Exception:
                pass
            self.lock.close()
