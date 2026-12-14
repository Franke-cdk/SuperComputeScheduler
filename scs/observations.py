"""Local status from other schedulers. No controller connection or job submission."""
import json
import re
import time
from pathlib import Path

from .common import ROOT, Problem, atomic_json, child, state_lock

STATES = {"running", "queued", "paused", "idle", "complete", "failed", "unknown"}
FEEDBACK = {"progress", "recovery", "quota", "priority", "storage", "license", "gpu",
            "compatibility", "visibility", "other"}
REASONS = {"cpu", "ram", "storage", "license", "gpu", "policy", "unknown"}
MAX_AGE = 900


def _require(ok):
    if not ok:
        raise Problem("invalid_observation")


def _unique(items):
    result = dict(items)
    _require(len(result) == len(items))
    return result


def _load(path, limit):
    if not path.exists():
        raise FileNotFoundError()
    _require(path.is_file() and path.stat().st_size <= limit)
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    _require(len(data) <= limit)
    return json.loads(data.decode("utf-8-sig"), object_pairs_hook=_unique)


def validate(data, now):
    _require(isinstance(data,dict) and {"state","updated","feedback"} <= set(data)
             <= {"state","updated","feedback","done","total","cycle","reason","revision","scope","policy"})
    _require(type(data["state"]) is str and data["state"] in STATES)
    _require(type(data["feedback"]) is str and data["feedback"] in FEEDBACK)
    _require(type(data["updated"]) is int and 0 < data["updated"] <= now + 60)
    if "done" in data or "total" in data:
        _require(type(data.get("done")) is int and type(data.get("total")) is int)
        _require(0 <= data["done"] <= data["total"] <= 10**12 and data["total"] > 0)
        _require(data["state"] != "complete" or data["done"] == data["total"])
    _require(type(data.get("cycle",0)) is int and 0 <= data.get("cycle",0) <= 10**9)
    if "reason" in data:
        _require(type(data["reason"]) is str and data["reason"] in REASONS)
    if "revision" in data:
        _require(type(data["revision"]) is str and re.fullmatch(r"\d{1,5}\.\d{1,5}\.\d{1,5}",data["revision"],re.ASCII))
    if "scope" in data:
        _require(data["scope"] in ("sample","partial","full","unknown"))
    if "policy" in data:
        _require(data["policy"] in ("hold","unknown"))
    return data


def _check_sources(config):
    from .common import relative_name
    _require(isinstance(config,dict) and 1 <= len(config) <= 100)
    for key,label in config.items():
        _require(type(key) is str and re.fullmatch("[a-z][a-z0-9_-]{0,31}",key) and key != "sources")
        relative_name(key+".json")
        _require(type(label) is str and 0 < len(label.strip()) <= 48 and label.isprintable())


class ObservationBoard:
    """Only explicit slots from a private local folder. One slot has one trusted writer."""
    def __init__(self, folder):
        folder = Path(folder).expanduser().absolute()
        self.folder = folder.resolve()
        _require(self.folder != ROOT and ROOT not in self.folder.parents and self.folder.is_dir())
        _require(not folder.is_symlink() and not getattr(folder,"is_junction",lambda:False)())
        try:
            config = _load(child(self.folder,"sources.json"),32768)
            _check_sources(config)
            self.sources = config
        except (ValueError, OSError, Problem, RecursionError):
            raise Problem("invalid_observation_sources") from None

    @classmethod
    def create(cls, folder, sources):
        _check_sources(sources)
        path = Path(folder).expanduser().resolve()
        _require(path != ROOT and ROOT not in path.parents)
        try:
            path.mkdir(parents=True,exist_ok=False)
        except FileExistsError:
            raise Problem("observation_folder_exists") from None
        atomic_json(path/"sources.json", sources)
        return cls(path)

    def snapshot(self, *, now=None):
        """Labels and local filenames are deliberately excluded from the returned records."""
        now = int(time.time()) if now is None else now
        rows = {}
        for key in self.sources:
            row = {"authority":"external","state":"unknown","freshness":"missing"}
            try:
                data = validate(_load(child(self.folder,key+".json"),4096),now)
                age = max(0,now-data["updated"])
                row.update(data,age_seconds=age,reported_state=data["state"],freshness="fresh")
                if age > MAX_AGE:
                    row.update(state="unknown",freshness="stale")
            except FileNotFoundError:
                pass
            except (Problem,ValueError,RecursionError,OSError):
                row.update(freshness="invalid")
            rows[key] = row
        return rows

    def report(self, key, state, feedback="other", **fields):
        """Publish one current observation. Increment cycle to explicitly start a new series."""
        _require(key in self.sources)
        now = int(time.time())
        data = validate(dict(fields,state=state,feedback=feedback,updated=now),now)
        lock_dir = child(self.folder,".observe-write")
        lock_dir.mkdir(exist_ok=True)
        child(lock_dir,"controller.lock")
        with state_lock(lock_dir):
            path = child(self.folder,key+".json")
            if path.exists():
                try:
                    old = validate(_load(path,4096),now)
                except (OSError,ValueError,RecursionError,Problem):
                    raise Problem("invalid_previous_observation") from None
                before, after = old.get("cycle",0), data.get("cycle",0)
                if after < before or old["updated"] > now:
                    raise Problem("stale_observation")
                if after == before:
                    if old["state"] in ("complete","failed") and old["state"] != state:
                        raise Problem("new_observation_cycle_required")
                    if "done" in old:
                        if "done" not in data:
                            data.update(done=old["done"], total=old["total"])
                        if data["total"] != old["total"] or data["done"] < old["done"]:
                            raise Problem("observation_progress_conflict")
            atomic_json(path,validate(data,now))
        return data
