"""End-to-end native interactive demo; all runtime state is temporary and private."""
import tempfile
import threading
import tkinter as tk
from pathlib import Path

from .common import atomic_json, read_json
from .config import initialize
from .core import Core
from .sdk import Client
from .server import Server
from .viewer import SessionViewer


def main():
    with tempfile.TemporaryDirectory(prefix="scs-interactive-demo-") as temp:
        base = Path(temp)
        state = base / "controller"
        state.mkdir()
        initialize(state)
        core = Core(state)
        server = Server(("localhost", 0), core)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        root = None
        try:
            client = Client(f"http://localhost:{server.server_port}", read_json(state / "client.json")["token"], base / "client")
            source = base / "input"
            source.mkdir()
            atomic_json(source / "model.json", {"length": 1.0, "source": 1.0, "points": 51})
            job = client.submit(source, software="model-editor", mode="interactive", name="Interactive model example")
            descriptor = job.wait_ui()
            root = tk.Tk()
            root.withdraw()
            viewer = SessionViewer(root, job, descriptor, base / "models")
            def close():
                viewer.close()
                root.quit()
            viewer.top.protocol("WM_DELETE_WINDOW", close)
            # Closing the demo ends its temporary controller, unlike closing a normal viewer.
            viewer.top.bind("<Destroy>", lambda event: root.quit() if event.widget == viewer.top else None, add=True)
            root.mainloop()
        finally:
            if root:
                root.destroy()
            server.shutdown()
            server.server_close()
            core.close()
            thread.join(timeout=5)
