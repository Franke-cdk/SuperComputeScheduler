"""An ordinary project with no scheduler imports. Run with --fail to try diagnostic delivery."""
import json
import sys
from pathlib import Path

folder = Path("results")
folder.mkdir(exist_ok=True)
values = [1, 2, 3, 4]
(folder / "summary.json").write_text(json.dumps({"sum": sum(values)}), encoding="utf-8")
print("Computed sum:", sum(values))
if "--fail" in sys.argv:
    raise ValueError("Intentional example error after writing the first result")
