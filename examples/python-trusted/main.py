"""Optional trusted code example, enabled explicitly by administrator."""
import json
import os
from pathlib import Path

settings = json.loads((Path(os.environ["SCS_INPUT_DIR"]) / "numbers.json").read_text())
result = {"sum": sum(settings["numbers"])}
(Path(os.environ["SCS_OUTPUT_DIR"]) / "result.json").write_text(json.dumps(result))
print("trusted_python_completed")
