"""Opt-in, closed-room dispatch. Only a fixed numeric solver is eligible."""
import csv
import math
import secrets
import time
import uuid
from urllib.parse import urlsplit

from . import config
from .common import Problem, atomic_json, outside_checkout, positive, read_json
from .model_files import demo_parameters

VERSION = "pool-1"
CAPABILITIES = ("compute", "storage", "ssh")
LIMITS = {"cpu": (1, 4), "ram_mb": (128, 4096), "scratch_mb": (4, 1024)}
LEASE_SECONDS = 35
OFFER_SECONDS = 12


def ensure(ok, code="invalid_pool_request", status=400):
    if not ok:
        raise Problem(code, status)


def initialize(root, origin=None):
    """Only create a new room. Never convert an existing scheduler."""
    if origin is not None:
        uri = urlsplit(origin)
        ensure(uri.scheme == "https" and uri.hostname and not uri.username and not uri.password
               and not uri.query and not uri.fragment and uri.path in ("", "/"), "invalid_pool_origin")
    root = outside_checkout(root)
    ensure(not any(root.iterdir()), "pool_requires_empty_directory", 409)
    config.initialize(root)
    settings = config.load(root)
    adapter = settings["adapters"]["model-solve"]
    adapter["version"] = VERSION
    settings.update(pool=VERSION, adapters={"model-solve": adapter})
    settings["policy"]["max_job_seconds"] = LEASE_SECONDS
    settings["capacity"].update(cpu=4, ram_mb=4096, scratch_mb=2048)
    settings["licenses"]["demo"] = 4
    for account in settings["users"].values():
        account["max_running"] = 4
    atomic_json(root / "config.json", settings)
    if origin:
        for name in ("client", "admin"):
            path = root / (name + ".json")
            atomic_json(path, dict(read_json(path), url=origin.rstrip("/")))
    config.provision(root, "peer")
    return root


def limits(values):
    ensure(type(values) is dict and set(values) == set(LIMITS))
    for key, bounds in LIMITS.items():
        positive(values[key], key, *bounds)
    return dict(values)


def check_request(resources):
    """Identical static limits for admission, preview and contributor-side execution."""
    ensure(resources["cpu"] == 1, "pool_single_cpu")
    for key in ("ram_mb","scratch_mb"):
        low, high = LIMITS[key]
        ensure(low <= resources[key] <= high, "pool_invalid_" + key)


def capacity_reason(requested, offered, available):
    """A live limit can be raised later. It is a waiting condition, never a reservation."""
    if not offered:
        return "pool_not_offering"
    if requested["ram_mb"] > offered["ram_mb"]:
        return "pool_ram_limit"
    if requested["scratch_mb"] > offered["scratch_mb"]:
        return "pool_scratch_limit"
    if available is None:  # An older coordinator only reports the ceiling.
        return "pool_waiting"
    if any(requested[k] > available[k] for k in LIMITS):
        return "pool_busy"
    return None


def model(data):
    ensure(type(data) is dict and set(data) == {"length", "source", "points"}
           and all(type(v) in (int, float) and abs(v) <= 10**6 for v in data.values())
           and type(data["points"]) is int and data["points"] <= 2001 and data["length"] >= 1e-6,
           "invalid_pool_model")
    return demo_parameters(data)


def read_model(path):
    try:
        ensure(0 < path.stat().st_size <= 4096, "invalid_pool_model")
        return model(read_json(path))
    except (ValueError, RecursionError, OverflowError):
        raise Problem("invalid_pool_model") from None


class Pool:
    """One registered device per ordinary credential. Only the two parties see their grants."""
    def __init__(self, core):
        self.core = core
        self.online = {}
        self.leases = {}
        db = core.db
        db.execute("CREATE TABLE IF NOT EXISTS pool_nodes (owner TEXT PRIMARY KEY, device TEXT UNIQUE, code TEXT UNIQUE)")
        db.execute("CREATE TABLE IF NOT EXISTS pool_grants (requester TEXT, provider TEXT, kind TEXT, state TEXT, "
                   "expiry INTEGER, ticket TEXT, PRIMARY KEY(requester,provider,kind))")
        db.commit()

    def enroll(self, owner, device, join=False):
        ensure(self.core.config["users"][owner]["role"] == "user" and device, "pool_member_required", 403)
        device = str(uuid.UUID(device))
        db = self.core.db
        row = db.execute("SELECT device,code FROM pool_nodes WHERE owner=?", (owner,)).fetchone()
        if not row and join:
            ensure(not db.execute("SELECT 1 FROM pool_nodes WHERE device=?", (device,)).fetchone(),
                   "pool_device_mismatch", 403)
            code = secrets.token_hex(8)
            db.execute("INSERT INTO pool_nodes VALUES (?,?,?)", (owner, device, code))
            db.commit()
            return code
        ensure(row and row[0] == device, "pool_device_mismatch", 403)
        return row[1]

    def provider(self, owner, code):
        ensure(isinstance(code, str) and len(code) == 16)
        row = self.core.db.execute("SELECT owner FROM pool_nodes WHERE code=?", (code,)).fetchone()
        ensure(row and row[0] != owner, "pool_peer_unavailable", 404)
        return row[0]

    def allowed(self, owner, peer, now):
        count = self.core.db.execute("SELECT count(*) FROM pool_grants WHERE requester=? AND provider=? "
                                     "AND state='approved' AND expiry>? AND kind IN ('compute','storage')",
                                     (owner, peer, now)).fetchone()[0]
        return count == 2

    def validate_job(self, owner, inputs, params, resources):
        ensure(len(inputs) == 1 and inputs[0]["path"] == "model.json" and 0 < inputs[0]["size"] <= 4096
               and set(params) == {"entry","peer"} and params["entry"] == "model.json", "invalid_pool_model")
        check_request(resources)
        ensure(self.allowed(owner, self.provider(owner, params["peer"]), time.time()), "pool_grants_required", 403)

    def capacity(self, peer, now):
        """Return declared and currently unleased resources, never host inventory."""
        offer = self.online.get(peer)
        if not offer or now - offer[0] > OFFER_SECONDS:
            return {}, {}
        budget = offer[1]
        available = budget.copy()
        for key, lease in self.leases.items():
            if lease[0] == peer and self.core.jobs[key]["state"] == "running":
                for resource in available:
                    available[resource] = max(0, available[resource] - self.core.jobs[key]["resources"][resource])
        return budget, available

    def queue_reason(self, job, now):
        peer = self.provider(job["owner"], job["params"]["peer"])
        if not self.allowed(job["owner"], peer, now):
            return "pool_grant_expired"
        return capacity_reason(job["resources"], *self.capacity(peer, now)) or "pool_awaiting_pull"

    def snapshot(self, owner, code, now):
        records = []
        for requester, provider, kind, state, expiry, ticket, other in self.core.db.execute(
                "SELECT g.*,n.code FROM pool_grants g JOIN pool_nodes n ON n.owner="
                "CASE WHEN g.requester=? THEN g.provider ELSE g.requester END "
                "WHERE g.requester=? OR g.provider=? ORDER BY n.code,g.kind", (owner, owner, owner)):
            outbound = requester == owner
            row = dict(peer=other, direction="out" if outbound else "in", kind=kind, state=state,
                       expires=expiry, ticket=ticket)
            # Only authorized callers see offered limits. No host inventory, addresses or account names.
            if outbound and state == "approved" and expiry > now and kind in ("compute","storage"):
                offered, available = self.capacity(provider, now)
                if offered:
                    keys = ("cpu","ram_mb") if kind=="compute" else ("scratch_mb",)
                    row["offered"] = {k: offered[k] for k in keys}
                    row["available"] = {k: available[k] for k in keys}
            records.append(row)
        return {"code": code, "grants": records, "now": now}

    def manage(self, owner, action, body, now):
        db = self.core.db
        if action == "request":
            ensure(set(body) == {"peer","kind"} and body["kind"] in CAPABILITIES)
            other = self.provider(owner, body["peer"])
            args = (owner, other, body["kind"])
            existing = db.execute("SELECT state FROM pool_grants WHERE requester=? AND provider=? AND kind=?", args).fetchone()
            ensure(not existing or existing[0] not in ("pending","approved"), "pool_request_exists", 409)
            db.execute("INSERT OR REPLACE INTO pool_grants VALUES (?,?,?,'pending',?,?)",
                       (*args, now+86400, secrets.token_hex(16)))
        else:
            ensure(set(body) == ({"ticket","minutes"} if action == "approve" else {"ticket"}))
            ensure(isinstance(body["ticket"], str))
            previous = "approved" if action == "revoke" else "pending"
            state = {"approve":"approved", "deny":"denied", "revoke":"revoked"}[action]
            expiry = now + positive(body["minutes"], "minutes", 1, 480)*60 if action == "approve" else now
            changed = db.execute("UPDATE pool_grants SET state=?,expiry=? WHERE provider=? AND ticket=? AND state=?",
                                 (state, expiry, owner, body["ticket"], previous)).rowcount
            if changed != 1:
                db.rollback()
                raise Problem("pool_decision_denied", 403)
        db.commit()
        self.sweep(now)

    def sweep(self, now):
        db = self.core.db
        if db.execute("SELECT 1 FROM pool_grants WHERE state IN ('approved','pending') AND expiry<=? LIMIT 1",
                      (now,)).fetchone():
            db.execute("UPDATE pool_grants SET state='expired' WHERE state IN ('approved','pending') AND expiry<=?", (now,))
            db.commit()
        for peer, (last, _) in list(self.online.items()):
            if now-last > OFFER_SECONDS:
                self.online.pop(peer)
        for key, (peer, _, deadline, _) in list(self.leases.items()):
            job = self.core.jobs[key]
            if job["state"] != "running":
                del self.leases[key]
            elif now >= deadline or not self.allowed(job["owner"], peer, now):
                self.interrupt(job, "pool_grant_expired" if now < deadline else "pool_lease_expired", now)
        for job in list(self.core.jobs.values()):
            if job["state"] in {"uploading","queued"}:
                peer = self.provider(job["owner"], job["params"]["peer"])
                if not self.allowed(job["owner"], peer, now):
                    self.interrupt(job, "pool_grant_expired", now)

    def interrupt(self, job, reason, now):
        self.leases.pop(job["id"], None)
        job.update(state="interrupted", reason=reason, finished=now)
        self.core.collect(job)
        self.core.save(job)

    def pull(self, owner, code, budget, now):
        self.online[owner] = (now, budget)
        offered, available = self.capacity(owner, now)
        for job in self.core.ranked(now):
            if job["params"]["peer"] != code or self.core.waiting(job):
                continue
            if capacity_reason(job["resources"], offered, available):
                continue
            params = read_model(self.core.directory(job) / "input" / "model.json")
            nonce = secrets.token_hex(24)
            self.leases[job["id"]] = (owner, nonce, now + LEASE_SECONDS, params)
            job.update(state="running", reason=None, started=now)
            self.core.save(job)
            return {"task": {"id": job["id"], "nonce": nonce, "model": params,
                             "resources": {k:job["resources"][k] for k in LIMITS}}}
        return {"task": None}

    def finish(self, owner, body, now):
        ensure(set(body) == {"id","nonce","values"} and isinstance(body["id"],str))
        lease = self.leases.get(body["id"])
        ensure(lease and lease[0] == owner and type(body["nonce"]) is str
               and secrets.compare_digest(lease[1], body["nonce"]), "pool_lease_invalid", 409)
        job = self.core.jobs[body["id"]]
        values = body["values"]
        data = lease[3]
        points, length, source = data["points"], data["length"], data["source"]
        step = length/(points-1)
        if values is None:
            self.interrupt(job, "pool_worker_failed", now)
            return {"accepted": True}
        ensure(isinstance(values,list) and len(values)==points, "pool_result_invalid")
        for i, value in enumerate(values):
            x = i*step
            expected = 0.0 if i == points-1 else source*x*(length-x)*0.5
            ensure(type(value) in (float,int) and abs(value) <= 1e18 and
                   math.isclose(value, expected, rel_tol=1e-7, abs_tol=1e-10), "pool_result_invalid")
        output = self.core.directory(job) / "output"
        with (output/"solution.csv").open("w", newline="", encoding="utf-8") as stream:
            writer = csv.writer(stream)
            writer.writerow(["x","u"])
            writer.writerows((i*step,v) for i,v in enumerate(values))
        atomic_json(output/"model.json", data)
        atomic_json(output/"result.json", {"model":data, "max_u":max(values), "center_grid_value":values[points//2],
                                         "analytic_center":source*length*length/8, "execution":"peer"})
        self.leases.pop(job["id"])
        job.update(state="returning", reason=None, finished=now, exit_code=0)
        self.core.collect(job)
        self.core.save(job)
        return {"accepted": True}

    def route(self, owner, device, action, body):
        with self.core.lock:
            ensure(action in {"join","list","request","approve","deny","revoke","pull","stop","finish"})
            code = self.enroll(owner, device, action=="join")
            now = time.time()
            self.sweep(now)
            if action in {"request","approve","deny","revoke"}:
                self.manage(owner, action, body, now)
            elif action == "pull":
                return self.pull(owner, code, limits(body), now)
            elif action == "finish":
                return self.finish(owner, body, now)
            else:
                ensure(not body)
                if action == "stop":
                    self.online.pop(owner, None)
            return self.snapshot(owner, code, now)
