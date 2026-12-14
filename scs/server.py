from __future__ import annotations

import json
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from .common import CHUNK, MAX_JSON, Problem, child


class Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 32

    def __init__(self, address, core):
        self.core = core
        self.slots = threading.BoundedSemaphore(32)
        super().__init__(address, Handler)

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            request.close()
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()

    def handle_error(self, request, client_address):
        # Base server traceback includes private paths; keep diagnostics in stable codes.
        pass


class Handler(BaseHTTPRequestHandler):
    server_version = "SCS/0.4"
    sys_version = ""

    def setup(self):
        super().setup()
        self.connection.settimeout(20)

    def log_message(self, *args):
        pass  # No request headers, identities, query strings or addresses in console logs.

    def send_json(self, status, body):
        raw = json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(raw)

    def send_binary(self, raw, content_type="application/octet-stream", status=200, headers=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for name, value in (headers or {}).items():
            self.send_header(name, str(value))
        self.end_headers()
        self.wfile.write(raw)

    def body(self, binary=False):
        if self.headers.get("Transfer-Encoding"):
            raise Problem("chunked_http_body_not_supported", 400)
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            raise Problem("invalid_length")
        if not 0 <= length <= (CHUNK if binary else MAX_JSON):
            raise Problem("request_too_large", 413)
        raw = self.rfile.read(length)
        if len(raw) != length:
            raise Problem("incomplete_request", 400)
        if binary:
            return raw
        try:
            data = json.loads(raw or b"{}", parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
            if not isinstance(data, dict):
                raise ValueError()
            return data
        except (ValueError, UnicodeError):
            raise Problem("invalid_json")

    def route(self):
        core = self.server.core
        auth = self.headers.get("Authorization", "")
        if not auth.startswith("Bearer "):
            raise Problem("unauthorized", 401)
        owner = core.authenticate(auth[7:], self.headers.get("X-SCS-Device"))
        if self.headers.get("Origin"):
            raise Problem("browser_origins_disabled", 403)
        url = urlsplit(self.path)
        path, query = url.path.strip("/").split("/"), parse_qs(url.query)
        method = self.command
        if core.pool:
            device = self.headers.get("X-SCS-Device")
            if len(path)==3 and path[:2]==["v1","pool"] and method=="POST":
                return core.pool.route(owner,device,path[2],self.body())
            with core.lock:
                if core.config["users"][owner]["role"] == "user":
                    # Before registration allow the read-only dashboard to render.
                    # Once registered enforce the device on all endpoints.
                    if (path[:2] == ["v1","jobs"] or core.db.execute(
                            "SELECT 1 FROM pool_nodes WHERE owner=?", (owner,)).fetchone()):
                        core.pool.enroll(owner, device)
                elif path == ["v1","jobs"] and method == "POST":
                    raise Problem("pool_member_required",403)
        if path == ["v1", "resources"] and method == "GET":
            return core.resources(owner)
        if path == ["v1", "queue"] and method == "GET":
            return {"jobs": core.queue(owner)}
        if path == ["v1", "catalog"] and method == "GET":
            return {"adapters": core.catalog()}
        if path == ["v1", "events"] and method == "GET":
            after = int(query.get("after", [self.headers.get("Last-Event-ID", "0")])[0])
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline and not core.stop.is_set():
                # Recheck revocation on each heartbeat/reconnect.
                core.authenticate(auth[7:])
                for event in core.events(owner, after):
                    self.wfile.write(("id: " + str(event["id"]) + "\ndata: " + json.dumps(event) + "\n\n").encode())
                    after = event["id"]
                self.wfile.write(b": heartbeat\n\n")
                self.wfile.flush()
                if core.stop.wait(0.5):
                    break
            return None
        if path == ["v1", "admin", "policy"] and method == "POST":
            return core.update_policy(owner, self.body())
        if path == ["v1", "admin", "policy"] and method == "GET":
            return core.read_policy(owner)
        if path == ["v1", "admin", "policy", "preview"] and method == "POST":
            return core.preview_policy(owner, self.body())
        if path == ["v1", "admin", "policy", "apply"] and method == "POST":
            return core.update_policy(owner, self.body(), guarded=True)
        if path == ["v1", "admin", "support-export"] and method == "GET":
            return core.support_export(owner)
        if path == ["v1", "preflight"] and method == "POST":
            return core.preflight(owner, self.body())
        if path == ["v1", "jobs"] and method == "POST":
            return core.create(owner, self.body())
        if len(path) >= 3 and path[:2] == ["v1", "jobs"]:
            job_id = path[2]
            device = self.headers.get("X-SCS-Device")
            if path[3:] == ["verify-submission"] and method == "POST":
                return core.verify_submission(owner, job_id, self.body())
            if path[3:] == ["ui"] and method == "POST":
                body = self.body()
                return core.sessions.open(owner, job_id, device, body.get("take_control") is True)
            if path[3:] == ["ui", "frame"] and method == "GET":
                window = int(query["window"][0]) if "window" in query else None
                raw, info = core.sessions.frame(owner, job_id, window)
                self.send_binary(raw, "image/png", headers={"X-SCS-Window": info["window"]})
                return None
            if path[3:] == ["ui", "input"] and method == "POST":
                return core.sessions.input(owner, job_id, device, self.body())
            if path[3:] == ["revisions"] and method == "POST":
                return core.sessions.save(owner, job_id, device, self.body())
            if path[3:] == ["solve-revision"] and method == "POST":
                return core.sessions.solve(owner, job_id, device, self.body())
            if len(path) >= 5 and path[3] == "revisions":
                revision_id = path[4]
                if len(path) == 5 and method == "GET":
                    with core.lock:
                        return dict(core.sessions.revision(owner, job_id, revision_id)[1])
                if path[5:] == ["ack"] and method == "POST":
                    return core.sessions.ack(owner, job_id, revision_id, self.body())
                if len(path) == 7 and path[5] == "files" and method == "GET":
                    offset = int(query.get("offset", ["0"])[0])
                    raw, entry = core.sessions.file(owner, job_id, revision_id, int(path[6]), offset)
                    headers = {"Content-Range": f"bytes {offset}-{offset+len(raw)-1}/{entry['size']}"} if raw else {}
                    self.send_binary(raw, status=206, headers=headers)
                    return None
            with core.lock:
                job = core.get(owner, job_id)
                if len(path) == 3 and method == "GET":
                    return core.view(job, owner)
                if len(path) == 5 and path[3] == "inputs" and method == "PUT":
                    return core.upload(owner, job_id, int(path[4]), int(query.get("offset", ["0"])[0]), self.body(True))
                if len(path) == 4 and method == "POST":
                    if path[3] == "commit":
                        return core.commit(owner, job_id)
                    if path[3] == "cancel":
                        return core.cancel(owner, job_id)
                    if path[3] == "ack":
                        return core.acknowledge(owner, job_id)
                if len(path) == 5 and path[3] == "outputs" and method == "GET":
                    if job["state"] in {"uploading", "queued", "running", "expired"}:
                        raise Problem("outputs_unavailable", 409)
                    index = int(path[4])
                    if not 0 <= index < len(job["outputs"]):
                        raise Problem("file_not_found", 404)
                    entry = job["outputs"][index]
                    offset = int(query.get("offset", ["0"])[0])
                    if not 0 <= offset <= entry["size"]:
                        raise Problem("invalid_offset", 416)
                    with child(core.directory(job) / "output", entry["path"]).open("rb") as stream:
                        stream.seek(offset)
                        raw = stream.read(CHUNK)
                    self.send_response(206)
                    self.send_header("Content-Type", "application/octet-stream")
                    self.send_header("Content-Length", str(len(raw)))
                    if raw:
                        self.send_header("Content-Range", f"bytes {offset}-{offset + len(raw) - 1}/{entry['size']}")
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    self.wfile.write(raw)
                    return None
        raise Problem("route_not_found", 404)

    def dispatch(self):
        try:
            result = self.route()
            if result is not None:
                self.send_json(200, result)
        except Problem as error:
            self.send_json(error.status, {"error": error.code})
        except (KeyError, ValueError, TypeError, AttributeError, IndexError):
            self.send_json(400, {"error": "invalid_request"})
        except (BrokenPipeError, ConnectionResetError, socket.timeout):
            pass
        except Exception:
            self.send_json(500, {"error": "internal_error_private_diagnostics"})

    do_GET = dispatch
    do_POST = dispatch
    do_PUT = dispatch
