"""Editable adapter for trusted Python projects. Executed only by the server worker."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path


def main():
    source = Path(os.environ["SCS_INPUT_DIR"])
    result = Path(os.environ["SCS_OUTPUT_DIR"])
    settings = json.loads(Path(os.environ["SCS_PARAMS_FILE"]).read_text(encoding="utf-8"))
    # The input tree is a private upload. Run on a separate disposable copy.
    work = result.parent / "run" / "project"
    shutil.copytree(source, work)
    entry = (work / settings["project_entry"]).resolve()
    if work not in entry.parents or entry.suffix.lower() != ".py" or entry == work / "scs_adapter.py":
        raise ValueError("invalid_project_entry")
    code = subprocess.call([sys.executable, "-u", str(entry), *settings["arguments"]], cwd=work, shell=False,
                           stdin=subprocess.DEVNULL, stdout=sys.stdout, stderr=sys.stderr)
    # Results written directly to SCS_OUTPUT_DIR are also delivered, including on failure.
    for pattern in settings["return_files"]:
        if Path(pattern).anchor or ".." in Path(pattern).parts or "\\" in pattern or ":" in pattern:
            raise ValueError("invalid_return_pattern")
        for path in work.glob(pattern):
            if not path.is_file():
                continue
            relative = path.relative_to(work)
            if path.resolve() != path or any(p.startswith(".") or p == "__pycache__" for p in relative.parts):
                raise ValueError("unsafe_return_file")
            target = result / "files" / relative
            if target.resolve() != target or result not in target.parents:
                raise ValueError("unsafe_return_file")
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, target)
    return code


if __name__ == "__main__":
    sys.exit(main())
