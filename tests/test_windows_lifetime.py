"""Windows-only crash test: kill OUR isolated controller and verify its tree dies."""
import ctypes
from ctypes import wintypes
import os
import queue
import re
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

from scs.common import ROOT, atomic_json, read_json
from scs.config import initialize
from scs.core import Core
from scs.sdk import Client


@unittest.skipUnless(os.name == "nt", "Windows Job Object crash semantics")
class WindowsLifetimeTests(unittest.TestCase):
    def test_controller_hard_kill_terminates_solver_and_descendant(self):
        with tempfile.TemporaryDirectory(prefix="scs-crash-") as temp:
            base = Path(temp)
            state = base / "controller"
            state.mkdir()
            initialize(state)
            config = read_json(state / "config.json")
            config["adapters"]["python-trusted"].update(enabled=True, version="test-python")
            atomic_json(state / "config.json", config)
            env = dict(os.environ, SCS_PYTHON_EXE=sys.executable, PYTHONPATH=str(ROOT))
            controller = subprocess.Popen([sys.executable, "-m", "scs", "serve", "--state", str(state), "--port", "0"],
                cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                creationflags=subprocess.CREATE_NO_WINDOW)
            try:
                lines = queue.Queue()
                threading.Thread(target=lambda: lines.put(controller.stdout.readline()), daemon=True).start()
                line = lines.get(timeout=10)
                port = int(re.search(r"port (\d+)", line).group(1))
                client = Client(f"http://localhost:{port}", read_json(state / "client.json")["token"], base / "client")
                source = base / "input"
                source.mkdir()
                (source / "main.py").write_text(
                    "import json,os,subprocess,sys,time\nfrom pathlib import Path\n"
                    "child=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)'])\n"
                    "Path(os.environ['SCS_OUTPUT_DIR'],'pids.json').write_text(json.dumps([os.getpid(),child.pid]))\n"
                    "time.sleep(60)\n", encoding="utf-8")
                job = client.submit(source, software="python-trusted", version="test-python")
                marker = state / "jobs" / job.id / "output" / "pids.json"
                deadline = time.monotonic() + 10
                while not marker.exists() and time.monotonic() < deadline:
                    time.sleep(0.05)
                self.assertTrue(marker.exists())
                pids = read_json(marker)
                api = ctypes.WinDLL("kernel32", use_last_error=True)
                api.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
                api.OpenProcess.restype = wintypes.HANDLE
                api.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
                api.CloseHandle.argtypes = [wintypes.HANDLE]
                handles = [api.OpenProcess(0x100000, False, pid) for pid in pids]
                self.assertTrue(all(handles))
                try:
                    controller.kill()
                    controller.wait(timeout=5)
                    for handle in handles:
                        self.assertEqual(api.WaitForSingleObject(handle, 5000), 0)
                finally:
                    for handle in handles:
                        if handle:
                            api.CloseHandle(handle)
                recovered = Core(state)
                try:
                    self.assertEqual(recovered.jobs[job.id]["state"], "interrupted")
                    self.assertEqual(len(recovered.processes), 0)
                finally:
                    recovered.close()
            finally:
                if controller.poll() is None:
                    controller.kill()
                    controller.wait(timeout=5)
                controller.stdout.close()
                controller.stderr.close()
