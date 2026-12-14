import shutil
import tempfile
import threading
import unittest
from pathlib import Path

from scs.common import atomic_json, read_json
from scs.config import initialize
from scs.core import Core
from scs.sdk import Client
from scs.server import Server


class NeuralTests(unittest.TestCase):
    def test_real_training_progress_and_exact_checkpoint_continuation(self):
        with tempfile.TemporaryDirectory(prefix="scs-neural-") as temp:
            base = Path(temp)
            state = base / "controller"
            state.mkdir()
            initialize(state)
            core = Core(state)
            server = Server(("localhost", 0), core)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                c = Client(f"http://localhost:{server.server_port}", read_json(state / "client.json")["token"], base / "client")
                source = base / "input"
                source.mkdir()
                atomic_json(source / "dataset.json", {"x": [[0,0], [0,1], [1,0], [1,1]], "y": [0,1,1,0]})
                full = c.submit(source, software="neural-demo", params={"epochs": 2000})
                status = full.wait(10)
                self.assertEqual(status["state"], "returning")
                self.assertEqual(status["progress"]["epoch"], 2000)
                result = full.results(base / "results")
                predictions = read_json(result / "predictions.json")
                self.assertEqual(predictions["labels"], [0, 1, 1, 0])
                self.assertLess(predictions["loss"], 0.05)
                half = c.submit(source, software="neural-demo", params={"epochs": 1000})
                self.assertEqual(half.wait(10)["state"], "returning")
                checkpoint = half.results(base / "results") / "checkpoint.json"
                shutil.copyfile(checkpoint, source / "checkpoint.json")
                resumed = c.submit(source, software="neural-demo", params={"epochs": 2000, "resume_checkpoint": "checkpoint.json"})
                self.assertEqual(resumed.wait(10)["state"], "returning")
                recovered = read_json(resumed.results(base / "results") / "predictions.json")
                self.assertEqual(recovered, predictions)
                self.assertIn("neural-demo", {a["id"] for a in c.catalog()})
            finally:
                server.shutdown()
                server.server_close()
                core.close()
                thread.join(5)
