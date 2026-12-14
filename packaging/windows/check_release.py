"""Windows release smoke test. Supply only a trusted build from build.py."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from scs import __version__


def check(output):
    if os.name != "nt":
        raise SystemExit("Windows x64 required")
    prefix = f"SuperComputeScheduler-{__version__}-win-x64-"
    setup = output / (prefix + "Setup.exe")
    portable = output / (prefix + "Portable.zip")
    for path in (setup, portable):
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if Path(str(path)+".sha256").read_text(encoding="ascii").split()[0] != digest:
            raise ValueError("Artifact checksum mismatch")
    with tempfile.TemporaryDirectory(prefix="scs release ") as temp:
        base = Path(temp)
        target = base / "安装 program"
        private = base / "state"
        private.mkdir()
        marker = private / "keep.txt"
        marker.write_text("preserve")
        windows = Path(os.environ["SystemRoot"])
        env = dict(os.environ, SCS_PRIVATE_DIR=str(private), SCS_CLIENT_STATE_DIR=str(base / "device"),
                   PATH=os.pathsep.join([str(windows / "System32"), str(windows)]))
        for key in ("PYTHONHOME", "PYTHONPATH", "TCLLIBPATH", "TK_LIBRARY", "TCL_LIBRARY"):
            env.pop(key, None)
        if shutil.which("python", path=env["PATH"]):
            raise RuntimeError("Expected a test PATH without python")

        def run(cmd, cwd=base, expected=0):
            result = subprocess.run(cmd, cwd=cwd, capture_output=True, env=env, timeout=120,
                                    creationflags=subprocess.CREATE_NO_WINDOW)
            if result.returncode != expected:
                raise RuntimeError(f"Expected exit {expected}, received {result.returncode}")
            return result.stdout

        launcher = "SuperComputeScheduler.exe"

        def verify(folder):
            run([folder / launcher, "--verify"])
            run([folder / launcher, "--self-test"])
            report = json.loads(run([folder / "runtime/python.exe", "-B", "-E", "-s", "-m",
                                     "scs.doctor", "--json"], cwd=folder))
            if not report["ready"] or any(c["status"] != "pass" for c in report["checks"]):
                raise RuntimeError("Desktop diagnosis failed")

        with zipfile.ZipFile(portable) as archive:
            if archive.testzip() or any(not n.startswith("SuperComputeScheduler/") or ".." in n.split("/")
                                        for n in archive.namelist()):
                raise ValueError("Invalid archive")
            archive.extractall(base)
        verify(base / "SuperComputeScheduler")
        # NSIS requires the absolute unquoted /D= path at the end, including any spaces.
        command = f'"{setup}" /S /D={target}'
        run(command)
        verify(target)
        extra = target / "unrelated.txt"
        extra.write_text("preserve")
        (target / "scs/__init__.py").write_text("# changed")
        run([target / launcher, "--verify"], expected=14)
        run(command)
        run([target / launcher, "--verify"])
        run(f'"{target / "Uninstall.exe"}" /S _?={target}')
        if (target / launcher).exists() or (target / "runtime/python.exe").exists():
            raise RuntimeError("Uninstall incomplete")
        if marker.read_text() != "preserve" or extra.read_text() != "preserve":
            raise RuntimeError("Unrelated file changed")
    print("Portable, offline setup, health checks, CPU demo, integrity, repair and uninstall passed.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True, type=Path)
    check(parser.parse_args().output.resolve())
