"""python -m examples.neural.submit; genuine CPU neural-network training via shared API."""
import os
import shutil
from pathlib import Path

from scs.common import private_root, read_json
from scs.sdk import Client

c = Client.from_file(os.environ.get("SCS_CONNECTION_FILE", str(private_root() / "client.json")))
project = private_root() / "neural-tutorial"
source = project / "input"
source.mkdir(parents=True, exist_ok=True)
shutil.copyfile(Path(__file__).with_name("input") / "dataset.json", source / "dataset.json")
j = c.submit(source, software="neural-demo", version="demo-1", name="XOR neural training",
             params={"epochs": 2000, "learning_rate": 1.0, "checkpoint_every": 100})
assert j.wait(30)["state"] == "returning"
result = j.results(project / "result")
predictions = read_json(result / "predictions.json")
assert predictions["labels"] == [0, 1, 1, 0] and predictions["loss"] < 0.05
print("Verified neural training:", predictions)
print("Local model/checkpoint/metrics:", result)
