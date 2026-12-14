"""Opt-in single-node administrator entry. Only this application's private loopback service."""
import os
import sys
import threading
from pathlib import Path

from .common import ACTIVE, Problem, atomic_json, outside_checkout, private_root, state_lock
from .config import initialize, load, upgrade
from .core import Core
from .sdk import Client
from .server import Server


def prepare_server(root, *, trusted=None):
    root = outside_checkout(Path(root))
    if not (root / "config.json").exists():
        if any(root.iterdir()):
            raise Problem("server_directory_in_use")
        initialize(root)
    else:
        upgrade(root)
    if trusted is not None:
        with state_lock(root):
            config = load(root)
            adapter = config["adapters"]["python-trusted"]
            if adapter["executable_env"] not in {"SCS_PYTHON_EXE", "SCS_HOST_INTERPRETER"}:
                raise Problem("custom_interpreter_configured")
            adapter.update(enabled=trusted, executable_env="SCS_HOST_INTERPRETER",
                           version=".".join(map(str, sys.version_info[:3])))
            atomic_json(root / "config.json", config)
    return root


class Host:
    def __init__(self, root, port=8765):
        self.root = prepare_server(root)
        executable = Path(sys.executable)
        if executable.name.casefold() == "pythonw.exe":
            executable = executable.with_name("python.exe")
        os.environ["SCS_HOST_INTERPRETER"] = str(executable)
        self.core = Core(self.root)
        try:
            self.server = Server(("localhost", port), self.core)
        except OSError:
            self.core.close()
            raise Problem("local_lab_port_unavailable") from None
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def client(self, role):
        from .common import read_json
        secret = read_json(self.root / (role + ".json"))["token"]
        return Client(f"http://localhost:{self.server.server_port}", secret, self.root / (role + "-state"))

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.core.close()


def main():
    import tkinter as tk
    from tkinter import messagebox
    from .admin_gui import AdminWindow
    from .gui import Window

    host = Host(private_root() / "server")
    try:
        root = tk.Tk()
        windows = []
        def open_client():
            if windows and windows[0].root.winfo_exists():
                windows[0].root.lift()
                return
            top = tk.Toplevel(root)
            windows[:] = [Window(top, client=host.client("client"), settings=host.root / "client-desktop.json")]

        admin = AdminWindow(root, host.client("admin"), open_client=open_client)
        root.title("SuperComputeScheduler · 服务与管理端（仅本机）")
        def close():
            with host.core.lock:
                active = any(j["state"] in ACTIVE for j in host.core.jobs.values())
            if active and not messagebox.askyesno("结束服务", "有活动任务，关闭会中断当前计算。确定关闭？",
                                                  default="no", parent=root):
                return
            for w in windows:
                if w.root.winfo_exists():
                    w.close()
            admin.close()

        root.protocol("WM_DELETE_WINDOW", close)
        root.mainloop()
    finally:
        host.close()
