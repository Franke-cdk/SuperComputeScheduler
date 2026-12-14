"""Trusted worker. All paths/config are private runtime data, never exportable logs."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

from .common import atomic_json, child, read_json


def matlab_quote(value):
    return "'" + str(value).replace("'", "''") + "'"


def command(folder, job, adapter):
    backend = adapter["backend"]
    source, out, run = folder / "input", folder / "output", folder / "run"
    params = job["params"]
    if backend == "python":
        entry = child(source, params.get("entry", "main.py"))
        if entry.suffix != ".py" or not entry.is_file():
            raise ValueError("invalid_python_entry")
        return [adapter.get("executable", sys.executable), "-u", str(entry)]
    executable = adapter["executable"]
    if not Path(executable).is_absolute() or not Path(executable).is_file():
        raise ValueError("configured_executable_missing")
    if backend == "comsol":
        entry = child(source, params.get("entry", "model.mph"))
        if entry.suffix.lower() != ".mph" or not entry.is_file():
            raise ValueError("invalid_comsol_model")
        return [executable, "-inputfile", str(entry), "-outputfile", str(out / "solved.mph"),
                "-batchlog", str(out / "batch.log"), "-np", str(job["resources"]["cpu"]), "-tmpdir", str(run),
                "-prefsdir", str(run / "prefs"), "-recoverydir", str(run / "recovery"),
                "-configuration", str(run / "configuration"), "-data", str(run / "data")]
    if backend == "matlab":
        entry = params.get("entry", "demo.m")
        call = params.get("call", "script")
        setup = "addpath(genpath(" + matlab_quote(source) + ")); cd(" + matlab_quote(out) + ");\n"
        if (source / "workspace.mat").exists():
            setup += "load(" + matlab_quote(source / "workspace.mat") + ");\n"
        if call == "function":
            if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", entry):
                raise ValueError("invalid_matlab_function")
            args = params.get("args", [])
            if not isinstance(args, list):
                raise ValueError("matlab_args_must_be_array")
            (run / "args.json").write_text(json.dumps(args, allow_nan=False), encoding="utf-8")
            # JSON text elements preserve heterogeneous argument types on decode.
            encoded = [json.dumps(arg, ensure_ascii=True, allow_nan=False) for arg in args]
            cells = ",".join("jsondecode(" + matlab_quote(arg) + ")" for arg in encoded)
            setup += "args={" + cells + "}; value=feval(" + matlab_quote(entry) + ",args{:});\n"
            setup += "save(fullfile(getenv('SCS_OUTPUT_DIR'),'result.mat'),'value');\n"
            setup += "fid=fopen(fullfile(getenv('SCS_OUTPUT_DIR'),'result.json'),'w'); fprintf(fid,'%s',jsonencode(value)); fclose(fid);\n"
        elif call == "script":
            script = child(source, entry)
            if script.suffix.lower() != ".m" or not script.is_file():
                raise ValueError("invalid_matlab_script")
            setup += "run(" + matlab_quote(script) + ");\n"
        else:
            raise ValueError("invalid_matlab_call")
        wrapper = run / "scs_run.m"
        wrapper.write_text(setup, encoding="utf-8")
        return [executable, "-wait", "-noFigureWindows", "-sd", str(out), "-logfile", str(out / "matlab.log"),
                "-batch", "run(" + matlab_quote(wrapper) + ")"]
    if backend in {"fdtd", "mode"}:
        native = "model.fsp" if backend == "fdtd" else "model.lms"
        default = native if (source / native).is_file() else "model.lsf"
        return [executable, str(Path(__file__).with_name("solver_bridge.py")), backend, str(source), str(out),
                str(job["resources"]["cpu"]), params.get("entry", default)]
    raise ValueError("unknown_backend")


def main():
    folder = Path(sys.argv[1]).resolve()
    for _ in range(300):
        if (folder / "gate").exists():
            break
        time.sleep(0.1)
    else:
        return 2
    task = read_json(folder / "task.json")
    job, adapter = task["job"], task["adapter"]
    atomic_json(folder / "run" / "params.json", job["params"])
    os.environ.update(SCS_INPUT_DIR=str(folder / "input"), SCS_OUTPUT_DIR=str(folder / "output"),
                      SCS_PARAMS_FILE=str(folder / "run" / "params.json"), CUDA_VISIBLE_DEVICES="",
                      OMP_NUM_THREADS=str(job["resources"]["cpu"]), MKL_NUM_THREADS=str(job["resources"]["cpu"]))
    os.chdir(folder / "output")
    if adapter["backend"] == "model-solve":
        import csv
        import math
        model = read_json(child(folder / "input", job["params"].get("entry", "model.json")))
        length, source, points = float(model["length"]), float(model["source"]), int(model["points"])
        if not math.isfinite(length) or not math.isfinite(source) or length <= 0 or not 3 <= points <= 10001:
            raise ValueError("invalid_model")
        from .poisson import solve
        h = length / (points - 1)
        values = solve(length, source, points)
        with (folder / "output" / "solution.csv").open("w", newline="", encoding="utf-8") as stream:
            writer = csv.writer(stream)
            writer.writerow(["x", "u"])
            writer.writerows((i*h, value) for i, value in enumerate(values))
        atomic_json(folder / "output" / "model.json", model)
        atomic_json(folder / "output" / "result.json", {"model": model, "max_u": max(values),
                    "center_grid_value": values[points//2], "analytic_center": source * length * length / 8})
        print("model_solve_completed", flush=True)
        return 0
    if adapter["backend"] == "neural-demo":
        from .neural import train
        train(folder / "input", folder / "output", job["params"])
        return 0
    if adapter["backend"] in {"mock", "python-demo"}:
        delay = float(job["params"].get("sleep_seconds", 0.5))
        if not 0 <= delay <= 600:
            raise ValueError("invalid_demo_delay")
        print("demo_started", flush=True)
        time.sleep(delay)
        settings = folder / "input" / "numbers.json"
        numbers = read_json(settings)["numbers"] if settings.exists() else [1, 2, 3, 4]
        if not isinstance(numbers, list) or len(numbers) > 100000 or any(type(x) not in {int, float} for x in numbers):
            raise ValueError("invalid_numbers")
        result = {"count": len(numbers), "sum": sum(numbers), "sum_squares": sum(x * x for x in numbers), "backend": adapter["backend"]}
        (folder / "output" / "result.json").write_text(json.dumps(result, allow_nan=False), encoding="utf-8")
        print("demo_completed", flush=True)
        return 0
    return subprocess.call(command(folder, job, adapter), shell=False, stdin=subprocess.DEVNULL,
                           stdout=sys.stdout, stderr=sys.stderr)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        # Solver stdout/stderr remain PRIVATE. Infrastructure exceptions use stable codes.
        print("worker_failed; verify private adapter configuration and input", file=sys.stderr)
        sys.exit(2)
