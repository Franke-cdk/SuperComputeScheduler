"""Run from the checkout root: python -m examples.python.submit"""
import os
import shutil
from pathlib import Path

from scs.common import private_root, read_json
from scs.sdk import Client

client = Client.from_file(Path(os.environ.get("SCS_CONNECTION_FILE", str(private_root() / "client.json"))))
project = private_root() / "tutorial-project"
source = project / "input"
source.mkdir(parents=True, exist_ok=True)
shutil.copyfile(Path(__file__).with_name("input") / "numbers.json", source / "numbers.json")
job = client.submit(source, software="python-demo", estimated_seconds=2)
print("Job:", job.id)
status = job.wait()
if status["state"] != "returning":
    raise RuntimeError(status["reason"])
target = job.results(project / "result")
result = read_json(target / "result.json")
assert result["sum"] == 10 and result["sum_squares"] == 30
print("Verified:", result)
print("Local results:", target)
