"""Owns an interactive job's editable model and acknowledged save protocol."""
from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from .common import atomic_json, child, read_json
from .window_stream import desktop_available


def example(folder):
    import tkinter as tk
    from tkinter import ttk
    editable = folder / "run" / "editable"
    model_file = editable / "model.json"
    model = read_json(model_file) if model_file.exists() else {"length": 1.0, "source": 1.0, "points": 51}
    root = tk.Tk()
    root.title("SCS 1D PDE model editor · open-source example")
    root.geometry("640x420")
    root.minsize(640, 420)
    panel = ttk.Frame(root, padding=24)
    panel.pack(fill="both", expand=True)
    ttk.Label(panel, text="1D Poisson model", font=("Segoe UI", 20, "bold")).pack(anchor="w")
    ttk.Label(panel, text="Real example editor · equation: -u'' = source, u(0)=u(length)=0").pack(anchor="w", pady=8)
    fields = {}
    for key, label in (("length", "Length"), ("source", "Source"), ("points", "Mesh points")):
        row = ttk.Frame(panel)
        row.pack(fill="x", pady=8)
        ttk.Label(row, text=label, width=16).pack(side="left")
        value = tk.StringVar(value=str(model[key]))
        entry = ttk.Entry(row, textvariable=value, width=28)
        entry.pack(side="left", fill="x", expand=True)
        fields[key] = value
    notice = tk.StringVar(value="Edit parameters, then Save model or use Save + queue in the client.")
    def save():
        values = {"length": float(fields["length"].get()), "source": float(fields["source"].get()), "points": int(fields["points"].get())}
        if not all(math.isfinite(values[k]) for k in ("length", "source")) or not 0 < values["length"] <= 1e6 or not 3 <= values["points"] <= 10001:
            raise ValueError("invalid_model_parameters")
        atomic_json(model_file, values)
        notice.set("Model saved. The client queues an immutable version with the shared scheduler.")
    def save_button():
        try:
            save()
        except (ValueError, OverflowError):
            notice.set("Invalid parameters: length > 0; mesh points 3..10001; finite numbers required.")
    ttk.Button(panel, text="Save model", command=save_button).pack(anchor="w", pady=10)
    ttk.Label(panel, textvariable=notice, wraplength=570).pack(anchor="w", pady=8)
    ttk.Label(panel, text="No compute bypass: solving is submitted to the common queue.").pack(anchor="w")
    save()
    atomic_json(folder / "run" / "ui-ready.json", {"ready": True, "save_source": "example_api"})
    seen = set()
    focused = None
    pressed = None
    def widget_at(widget, x, y):
        for nested in reversed(widget.winfo_children()):
            left = nested.winfo_rootx() - root.winfo_rootx()
            top = nested.winfo_rooty() - root.winfo_rooty()
            if nested.winfo_ismapped() and left <= x < left + nested.winfo_width() and top <= y < top + nested.winfo_height():
                return widget_at(nested, x, y)
        return widget
    def native_input(event):
        # Cooperative application adapter: operates the REAL widgets without
        # changing global desktop focus. Vendor apps use their own transport.
        nonlocal focused, pressed
        if event["kind"] == "pointer":
            widget = widget_at(root, event["x"], event["y"])
            action = event.get("action", "click")
            if isinstance(widget, ttk.Entry):
                focused = widget
                local_x = event["x"] - (widget.winfo_rootx() - root.winfo_rootx())
                widget.icursor(widget.index("@" + str(local_x)))
                widget.selection_clear()
            elif isinstance(widget, ttk.Button):
                if action in {"click", "up"} and (action == "click" or pressed == widget):
                    widget.invoke()
                if action == "down":
                    pressed = widget
        elif focused is not None:
            key = event.get("key")
            if key == "SelectAll":
                focused.selection_range(0, "end")
                focused.icursor("end")
                root.update_idletasks()
                return
            if focused.selection_present() and (event["kind"] == "text" or key in ("Delete", "BackSpace")):
                focused.delete("sel.first", "sel.last")
                if key in ("Delete", "BackSpace"):
                    root.update_idletasks()
                    return
            focused.selection_clear()
            if event["kind"] == "text":
                focused.insert("insert", event["text"])
            else:
                key, index = event["key"], focused.index("insert")
                if key == "Home": focused.icursor(0)
                elif key == "End": focused.icursor("end")
                elif key == "Left": focused.icursor(max(0, index-1))
                elif key == "Right": focused.icursor(min(focused.index("end"), index+1))
                elif key == "Delete": focused.delete(index)
                elif key == "BackSpace" and index > 0: focused.delete(index-1)
                elif key == "Return": save_button()
        root.update_idletasks()
    def commands():
        event_dir = folder / "run" / "ui-events"
        if event_dir.exists():
            for event_file in event_dir.glob("*.request.json"):
                try:
                    event = read_json(event_file)
                    native_input(event["input"])
                    atomic_json(event_file.with_name(event["id"] + ".reply.json"), {"ok": True})
                except Exception:
                    atomic_json(event_file.with_name(event_file.name.replace(".request.json", ".reply.json")), {"ok": False})
                event_file.unlink(missing_ok=True)
        path = folder / "run" / "ui-command.json"
        try:
            request = read_json(path) if path.exists() else None
            if request and request["id"] not in seen:
                seen.add(request["id"])
                try:
                    if request["action"] != "save":
                        raise ValueError()
                    save()
                    answer = {"id": request["id"], "ok": True, "save_source": "example_api"}
                except Exception:
                    answer = {"id": request["id"], "ok": False, "error": "model_save_failed"}
                atomic_json(folder / "run" / "ui-reply.json", answer)
        except (OSError, ValueError, KeyError):
            pass
        root.after(50, commands)
    root.after(50, commands)
    root.mainloop()
    return 0


def external_file(folder, job, adapter):
    editable = folder / "run" / "editable"
    entry = child(editable, job["params"].get("entry", "model.mph"))
    if not entry.is_file() or entry.suffix != ".mph":
        raise ValueError("missing_comsol_model")
    process = subprocess.Popen([adapter["gui_executable"], str(entry)], cwd=editable, shell=False)
    atomic_json(folder / "run" / "ui-ready.json", {"ready": True, "save_source": "user_confirmed_disk_snapshot"})
    seen = set()
    def application_tree_alive():
        if process.poll() is None:
            return True
        # A GUI launcher may return while its Java/application child remains.
        # Query this worker's OWN job, not unrelated OS process names.
        import ctypes as c
        from ctypes import wintypes as w
        class Accounting(c.Structure):
            _fields_ = [("a", c.c_int64), ("b", c.c_int64), ("c", c.c_int64), ("d", c.c_int64),
                        ("faults", w.DWORD), ("total", w.DWORD), ("active", w.DWORD), ("terminated", w.DWORD)]
        api = c.WinDLL("kernel32", use_last_error=True)
        api.QueryInformationJobObject.argtypes = [w.HANDLE, c.c_int, c.c_void_p, w.DWORD, c.c_void_p]
        data = Accounting()
        if not api.QueryInformationJobObject(None, 1, c.byref(data), c.sizeof(data), None):
            raise ValueError("cannot_verify_gui_process_tree")
        return data.active > 1  # This worker itself occupies one slot.
    while application_tree_alive():
        path = folder / "run" / "ui-command.json"
        if path.exists():
            request = read_json(path)
            if request["id"] not in seen:
                seen.add(request["id"])
                # This backend cannot prove that unsaved Desktop edits reached disk.
                confirmed = request.get("confirm_saved_on_disk") is True
                atomic_json(folder / "run" / "ui-reply.json", {"id": request["id"], "ok": confirmed,
                    "save_source": "user_confirmed_disk_snapshot", "error": None if confirmed else "save_in_real_gui_and_confirm_required"})
        time.sleep(0.05)
    return process.returncode


def main():
    folder = Path(sys.argv[1]).resolve()
    for _ in range(300):
        if (folder / "gate").exists():
            break
        time.sleep(0.1)
    else:
        return 2
    if not desktop_available():
        raise ValueError("interactive_desktop_unavailable")
    task = read_json(folder / "task.json")
    job, adapter = task["job"], task["adapter"]
    editable = folder / "run" / "editable"
    shutil.copytree(folder / "input", editable, dirs_exist_ok=True)
    os.environ.update(SCS_INPUT_DIR=str(editable), SCS_OUTPUT_DIR=str(folder / "output"), CUDA_VISIBLE_DEVICES="",
                      OMP_NUM_THREADS=str(job["resources"]["cpu"]), MKL_NUM_THREADS=str(job["resources"]["cpu"]))
    backend = adapter["gui_backend"]
    if backend == "example":
        return example(folder)
    if backend == "external-file":
        return external_file(folder, job, adapter)
    return subprocess.call([adapter["gui_executable"], str(Path(__file__).with_name("vendor_gui_bridge.py")), str(folder)], shell=False)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        print("interactive_worker_failed; verify private GUI environment and model", file=sys.stderr)
        sys.exit(2)
