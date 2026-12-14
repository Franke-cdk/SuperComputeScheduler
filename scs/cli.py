from __future__ import annotations

import argparse
import json
import tempfile
import threading
from pathlib import Path

from .common import Problem, ROOT, atomic_json, outside_checkout, private_root, read_json


def demo(neural=False):
    from .config import initialize
    from .core import Core
    from .sdk import Client
    from .server import Server
    with tempfile.TemporaryDirectory(prefix="scs-demo-") as temp:
        workspace = Path(temp)
        state = workspace / "controller"
        outside_checkout(state)
        initialize(state)
        core = Core(state)
        server = Server(("localhost", 0), core)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            credential = read_json(state / "client.json")
            client = Client(f"http://localhost:{server.server_port}", credential["token"], workspace / "client")
            source = workspace / "project" / "input"
            source.mkdir(parents=True)
            atomic_json(source / "numbers.json", {"numbers": [1, 2, 3, 4]})
            job = client.submit(source, software="neural-demo" if neural else "python-demo")
            status = job.wait(timeout=20)
            if status["state"] != "returning":
                raise Problem("demo_execution_failed")
            target = job.results(workspace / "project" / "result")
            result = read_json(target / ("predictions.json" if neural else "result.json"))
            if neural:
                assert result["labels"] == [0, 1, 1, 0] and result["loss"] < 0.05
            else:
                assert result["sum"] == 10 and result["sum_squares"] == 30
            print(json.dumps({"state": job.status()["state"], "verified_result": result}, ensure_ascii=False))
        finally:
            server.shutdown()
            server.server_close()
            core.close()
            thread.join(timeout=5)


def main():
    parser = argparse.ArgumentParser(prog="scs", description="SuperComputeScheduler isolated local controller and client")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("init", "serve", "upgrade-config"):
        sub = commands.add_parser(name)
        sub.add_argument("--state", type=Path)
        if name == "serve":
            sub.add_argument("--port", type=int, default=8765)
    commands.add_parser("gui")
    commands.add_parser("home", help="Open the desktop launch centre")
    pool = commands.add_parser("pool-init", help="Initialize a new private sharing room")
    pool.add_argument("--state", required=True, type=Path)
    pool.add_argument("--origin", required=True, help="HTTPS origin of the trusted relay")
    commands.add_parser("pool-lab", help="Run the isolated two-device sharing demo")
    observe = commands.add_parser("observe", help="Read local snapshots from external schedulers")
    observe.add_argument("--folder", type=Path, required=True)
    choices = observe.add_mutually_exclusive_group()
    choices.add_argument("--gui",action="store_true")
    choices.add_argument("--report",metavar="SLOT")
    observe.add_argument("--state")
    observe.add_argument("--feedback",default="other")
    for field in ("done","total","cycle"):
        observe.add_argument("--"+field,type=int)
    for field in ("revision","scope","reason","policy"):
        observe.add_argument("--"+field)
    commands.add_parser("station", help="Run an isolated loopback service and its administrator console")
    link = commands.add_parser("link", help="Prepare, review, submit or collect a linked local project")
    link.add_argument("action", choices=("init", "estimate", "check", "submit", "run", "collect", "diagnose", "repair"))
    link.add_argument("folder", type=Path)
    link.add_argument("--credentials", type=Path, help="Required except for offline estimate, diagnose and repair")
    link.add_argument("--output-mb", type=int, help="Estimated size of delivered files for estimate/check")
    link.add_argument("--extra-mb", type=int, help="Additional workspace and log allowance in MB (default 8)")
    link.add_argument("--direct-output", action="store_true", help="All outputs written directly to SCS_OUTPUT_DIR")
    link.add_argument("--revision", help="Local revision from link diagnose")
    link.add_argument("--replace", action="append", nargs=2, metavar=("OLD", "NEW"), default=[])
    link.add_argument("--remove", action="append", default=[], help="Remove a missing dependency from the list only")
    link.add_argument("--entry")
    link.add_argument("--file", action="append", default=[])
    link.add_argument("--output", action="append")
    link.add_argument("--job")
    link.add_argument("--software")
    link.add_argument("--timeout", type=int, default=3600)
    doctor = commands.add_parser("doctor", help="Check local-lab startup without starting a service")
    doctor.add_argument("--state", type=Path, help="Check the same directory as local-lab --state")
    doctor.add_argument("--json", action="store_true", help="Output only allowlisted status codes")
    results = commands.add_parser("results", help="Browse downloaded files offline. Defaults to the local lab.")
    source = results.add_mutually_exclusive_group()
    source.add_argument("--lab", type=Path, help="Existing local lab directory")
    source.add_argument("--credentials", type=Path, help="Original client connection file for standalone use")
    results.add_argument("--client-state", type=Path, help="Private SDK state directory used with --credentials")
    commands.add_parser("interactive-demo")
    lab = commands.add_parser("local-lab")
    lab.add_argument("--state", type=Path, help="Dedicated lab directory outside source; never reuse production state")
    lab.add_argument("--check", action="store_true", help="Run synthetic acceptance and stop, preserving local data")
    admin = commands.add_parser("admin")
    admin.add_argument("--credentials", type=Path, required=True)
    demo_parser = commands.add_parser("demo")
    demo_parser.add_argument("--neural", action="store_true")
    provision = commands.add_parser("provision-user")
    provision.add_argument("--state", type=Path)
    provision.add_argument("--alias", required=True)
    provision.add_argument("--rotate", action="store_true")
    scan = commands.add_parser("scan")
    scan.add_argument("path", nargs="?", type=Path, default=ROOT)
    export = commands.add_parser("support-export")
    export.add_argument("--credentials", type=Path, required=True)
    export.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.command == "doctor":
            from .doctor import run
            raise SystemExit(run(state=args.state, as_json=args.json))
        elif args.command == "observe":
            from .observations import ObservationBoard
            if args.gui:
                from .observation_ui import main as show_observations
                from .updates import activity
                with activity():
                    show_observations(args.folder)
            elif args.report is not None:
                if not args.state:
                    parser.error("--report requires --state")
                fields = {k:getattr(args,k) for k in ("done","total","cycle","revision","scope","reason","policy")
                          if getattr(args,k) is not None}
                print(json.dumps(ObservationBoard(args.folder).report(args.report,args.state,args.feedback,**fields)))
            else:
                print(json.dumps(ObservationBoard(args.folder).snapshot(),sort_keys=True))
        elif args.command == "pool-init":
            from .pool import initialize
            initialize(args.state, args.origin)
            print("Private pool ready. Use separate client and peer connection files.")
        elif args.command == "pool-lab":
            from .sharing_ui import lab
            lab()
        elif args.command == "init":
            from .config import initialize
            state = outside_checkout(args.state) if args.state else private_root()
            initialize(state)
            print("Initialized PRIVATE state. Use client.json for clients; keep admin.json administrator-only.")
            print("Private state:", state)
        elif args.command == "upgrade-config":
            from .config import upgrade
            state = outside_checkout(args.state) if args.state else private_root()
            print("Added adapter definitions:", ", ".join(upgrade(state)) or "none")
        elif args.command == "serve":
            from .core import Core
            from .server import Server
            state = outside_checkout(args.state) if args.state else private_root()
            core = Core(state)
            try:
                server = Server(("localhost", args.port), core)
                print(f"SCS loopback API ready on port {server.server_port}; Ctrl+C stops this isolated controller.", flush=True)
                try:
                    server.serve_forever()
                except KeyboardInterrupt:
                    pass
                finally:
                    server.server_close()
            finally:
                core.close()
        elif args.command == "station":
            from .host import main as start_station
            start_station()
        elif args.command == "link":
            if args.action != "repair" and (args.replace or args.remove or args.revision is not None):
                parser.error("--replace, --remove and --revision only apply to link repair")
            if args.action not in {"estimate", "check"} and (
                    args.output_mb is not None or args.extra_mb is not None or args.direct_output):
                parser.error("--output-mb, --extra-mb and --direct-output only apply to link estimate or check")
            budget = dict(output_mb=0 if args.output_mb is None else args.output_mb,
                          extra_mb=8 if args.extra_mb is None else args.extra_mb, direct_output=args.direct_output)
            if args.action in {"estimate", "diagnose", "repair"}:
                from .linked import LinkedFolder
                linked = LinkedFolder(None, args.folder)
                if args.action == "estimate":
                    print(json.dumps(linked.scratch_plan(**budget)))
                    return
                if args.action == "repair":
                    if not args.revision or len(dict(args.replace)) != len(args.replace):
                        parser.error("link repair requires --revision and at most one replacement per path")
                    report = linked.repair(dict(args.replace), revision=args.revision, remove=args.remove)
                else:
                    report = linked.diagnose()
                print(json.dumps(report))
                if not report["ready"]:
                    raise SystemExit(2)
                return
            if not args.credentials:
                parser.error("this link action requires --credentials")
            from .sdk import Client
            linked = Client.from_file(args.credentials).link(args.folder)
            if args.action == "init":
                if not args.entry:
                    parser.error("link init requires --entry")
                linked.initialize(args.entry, software=args.software, files=args.file, return_files=args.output)
                print("Created scs-link.json. Review the selected files before submission.")
            elif args.action == "check":
                review = linked.inspect(**budget)
                report = dict(review["report"], scratch_plan=review["scratch_plan"])
                print(json.dumps(report, ensure_ascii=False))
                if report["state"] == "blocked":
                    raise SystemExit(2)
            else:
                if args.action == "collect":
                    if not args.job:
                        parser.error("link collect requires --job")
                    task = linked.client.job(args.job)
                else:
                    task = linked.submit()
                    print(task.id, flush=True)
                    if args.action == "submit":
                        return
                    task.wait(timeout=args.timeout)
                folder = linked.collect(task.id)
                status = task.status()
                print(json.dumps({"state": status["state"], "folder": folder.relative_to(linked.root).as_posix()}))
                if status["state"] != "completed":
                    raise SystemExit(3)
        elif args.command == "home":
            from .hub import main as home
            home()
        elif args.command == "gui":
            from .gui import main as gui
            gui()
        elif args.command == "results":
            from .library_ui import main as results_ui
            if args.client_state and not args.credentials:
                parser.error("--client-state requires --credentials")
            results_ui(lab=args.lab, credentials=args.credentials, state=args.client_state)
        elif args.command == "interactive-demo":
            from .interactive_demo import main as interactive_demo
            interactive_demo()
        elif args.command == "local-lab":
            from .local_lab import main as local_lab
            local_lab(args.state, args.check)
        elif args.command == "admin":
            import tkinter as tk
            from .admin_gui import AdminWindow
            from .sdk import Client
            client = Client.from_file(args.credentials)
            client.admin_policy()
            root = tk.Tk()
            AdminWindow(root, client)
            root.mainloop()
        elif args.command == "provision-user":
            from .config import provision
            state = outside_checkout(args.state) if args.state else private_root()
            path = provision(state, args.alias, args.rotate)
            print("Private user connection file:", path)
        elif args.command == "demo":
            demo(args.neural)
        elif args.command == "scan":
            from .privacy import scan
            findings = scan(args.path)
            print(json.dumps({"findings": findings, "scope": "source tree; review git history separately before release"}, ensure_ascii=False, indent=2))
            raise SystemExit(1 if findings else 0)
        elif args.command == "support-export":
            from .sdk import Client
            client = Client.from_file(args.credentials)
            data = client.request("GET", "/v1/admin/support-export")
            atomic_json(args.output, data)
            print("Wrote allowlist-only support export")
    except Problem as error:
        parser.exit(1, error.code + "\n")
    except FileNotFoundError:
        parser.exit(1, "private_configuration_missing; run scs init or verify connection file\n")
    except TimeoutError:
        parser.exit(4, "wait_timeout; use link collect with the original job ID\n")
