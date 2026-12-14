"""Native widget smoke test, using a real authenticated local API snapshot."""
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from scs.common import atomic_json, read_json
from scs.config import initialize
from scs.core import Core
from scs.sdk import Client
from scs.server import Server


class GuiTests(unittest.TestCase):
    def test_native_window_renders_real_job_and_metrics(self):
        try:
            import tkinter as tk
            from scs.gui import Window
        except ImportError:
            self.skipTest("Tcl/Tk not installed")
        with tempfile.TemporaryDirectory(prefix="scs-gui-") as temp:
            base = Path(temp)
            state = base / "state"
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
                atomic_json(source / "numbers.json", {"numbers": [1, 2, 3, 4]})
                job = client.submit(source)
                job.wait(10)
                with mock.patch.dict("os.environ", {"SCS_PRIVATE_DIR": str(base / "desktop")}):
                    root = tk.Tk()
                    root.withdraw()
                    window = Window(root)
                    window.client = client
                    window.render({"resources": client.resources(), "jobs": client.queue(), "catalog": client.catalog()})
                    root.update_idletasks()
                    self.assertIn(job.id, window.table.get_children())
                    self.assertEqual(window.table.item(job.id)["values"][5], "returning")
                    self.assertIn("Connected", window.connection.get())
                    window.close()
                    root = None
            finally:
                if root:
                    root.destroy()
                server.shutdown()
                server.server_close()
                core.close()
                thread.join(timeout=5)
