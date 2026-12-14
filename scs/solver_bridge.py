"""Runs with the ADMIN-selected Lumerical-compatible Python, not the SDK interpreter."""
import importlib
import json
import os
import sys
from pathlib import Path


def main():
    product, source, output, threads = sys.argv[1:5]
    entry = sys.argv[5] if len(sys.argv) > 5 else "model.lsf"
    model = (Path(source) / entry).resolve()
    if Path(source).resolve() not in model.parents or not model.is_file():
        raise ValueError("invalid_model_entry")
    configured = os.environ.get("SCS_LUMAPI_DIR")
    if configured:
        sys.path.insert(0, configured)
    lumapi = importlib.import_module("lumapi")
    factory = lumapi.FDTD if product == "fdtd" else lumapi.MODE
    # No visible GUI is claimed. The solver runs in a batch worker's session.
    with factory(hide=True, serverArgs={"threads": threads}) as session:
        if model.suffix.lower() == (".fsp" if product == "fdtd" else ".lms"):
            session.load(str(model))
            # Only the server's private copy is reset before a new solve.
            if not session.layoutmode():
                session.switchtolayout()
        elif model.suffix.lower() == ".lsf":
            session.eval(model.read_text(encoding="utf-8"))
        else:
            raise ValueError("invalid_lumerical_model")
        if product == "fdtd":
            session.run()
            session.save(str(Path(output) / "model.fsp"))
            try:
                import numpy as np
                result = session.getresult("monitor", "T")
                np.savez(str(Path(output) / "transmission.npz"), **result)
            except Exception:
                (Path(output) / "transmission.npz").unlink(missing_ok=True)
                print("optional_transmission_export_unavailable", file=sys.stderr)
        else:
            found = int(session.findmodes())
            if found < 1:
                raise RuntimeError("no_modes_found")
            session.save(str(Path(output) / "model.lms"))
            try:
                neff = complex(session.getdata("mode1", "neff").item())
                (Path(output) / "neff.json").write_text(json.dumps({"neff_real": neff.real, "neff_imag": neff.imag}), encoding="utf-8")
            except Exception:
                (Path(output) / "neff.json").unlink(missing_ok=True)
                print("optional_neff_export_unavailable", file=sys.stderr)


if __name__ == "__main__":
    main()
