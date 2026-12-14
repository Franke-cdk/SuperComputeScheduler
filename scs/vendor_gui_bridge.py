"""Run in the ADMIN-selected vendor-compatible Python. No commercial libraries bundled."""
import importlib
import json
import os
from pathlib import Path
import sys
import tempfile
import time


def write(path, data):
    fd, name = tempfile.mkstemp(prefix=".write-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(data, stream)
        os.replace(name, str(path))
    finally:
        if os.path.exists(name):
            os.unlink(name)


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def main():
    folder = Path(sys.argv[1]).resolve()
    task = read(folder / "task.json")
    job, adapter = task["job"], task["adapter"]
    editable = folder / "run" / "editable"
    backend = adapter["gui_backend"]
    if backend == "lumerical":
        configured = os.environ.get("SCS_LUMAPI_DIR")
        if configured:
            sys.path.insert(0, configured)
        lumapi = importlib.import_module("lumapi")
        product = adapter["backend"]
        factory = lumapi.FDTD if product == "fdtd" else lumapi.MODE
        session = factory(hide=False, serverArgs={"threads": str(job["resources"]["cpu"])})
        model = editable / ("model.fsp" if product == "fdtd" else "model.lms")
        entry = (editable / job["params"].get("entry", model.name if model.exists() else "model.lsf")).resolve()
        if editable.resolve() not in entry.parents or not entry.is_file():
            raise ValueError("invalid_interactive_model_entry")
        if entry.suffix in {".fsp", ".lms"}:
            session.load(str(entry))
        else:
            session.eval(entry.read_text(encoding="utf-8"))
        def save():
            session.save(str(model))
        def alive():
            session.eval("1;")
        close = session.close
        save_source = "lumerical_live_session_api"
    elif backend == "matlab-engine":
        engine = importlib.import_module("matlab.engine")
        session = engine.start_matlab("-desktop")
        session.cd(str(editable), nargout=0)
        saved = editable / "workspace.mat"
        if saved.exists():
            session.load(str(saved), nargout=0)
        def save():
            # Workspace save does not claim to capture unsaved editor buffers.
            session.save(str(saved), nargout=0)
        def alive():
            session.eval("1;", nargout=0)
        close = session.quit
        save_source = "matlab_workspace_api_plus_saved_files"
    else:
        raise ValueError("unsupported_gui_backend")
    try:
        save()
        write(folder / "run" / "ui-ready.json", {"ready": True, "save_source": save_source})
        seen = set()
        probe = time.monotonic()
        while True:
            path = folder / "run" / "ui-command.json"
            if path.exists():
                request = read(path)
                if request["id"] not in seen:
                    seen.add(request["id"])
                    try:
                        save()
                        reply = {"id": request["id"], "ok": True, "save_source": save_source}
                    except Exception:
                        reply = {"id": request["id"], "ok": False, "error": "vendor_model_save_failed"}
                    write(folder / "run" / "ui-reply.json", reply)
            if time.monotonic() - probe > 5:
                alive()
                probe = time.monotonic()
            time.sleep(0.05)
    finally:
        close()


if __name__ == "__main__":
    main()
