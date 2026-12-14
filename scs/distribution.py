"""Side-by-side local Windows installation. Only explicit setup actions change the installation."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from . import __version__
from .common import ROOT, Problem, atomic_json, child, outside_checkout, private_location, read_json, state_lock
from .doctor import REQUIRED
from .privacy import scan

ROLES = {"Start-Client.cmd": "--client", "Start-Server.cmd": "--server",
         "Start-Local-Lab.cmd": "--lab", "Start-Local-Results.cmd": "--results",
         "Manage.cmd": "--manage"}

BOOT = '''import json, os, re, subprocess, sys
from pathlib import Path
base = Path(__file__).resolve().parent
key = json.loads((base / "active.json").read_text(encoding="utf-8"))["current"]
if not re.fullmatch(r"[0-9.]+-[a-f0-9]{16}", key):
    raise SystemExit("Invalid installation")
root = base / "versions" / key
if not (root / "scs" / "__init__.py").is_file() or root.resolve()!=root:
    raise SystemExit("Missing installation")
if sys.argv[1] == "--info":
    print(key)
else:
    exe = Path(sys.executable).with_name("pythonw.exe")
    subprocess.Popen([str(exe) if exe.exists() else sys.executable, "-B", "-m", "scs.launcher", "--windowed", sys.argv[1]],
                     cwd=root, creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
'''


def program_home():
    return Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "SuperComputeScheduler" / "app"


def _write(path, contents):
    fd, temp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(contents)
        os.replace(temp, path)
    finally:
        Path(temp).unlink(missing_ok=True)


def _files(source):
    names = [f"scs/{name}.py" for name in REQUIRED]
    names.extend(("LICENSE", "README.md", "REQUIREMENTS.md", "docs/local-lab.html", "docs/visual-guide.html",
                  "docs/visual-assets/workflow.svg", "examples/linked/main.py", "examples/linked/README.md",
                  "examples/comsol/README.md", "examples/fdtd/model.lsf", "examples/mode/model.lsf",
                  "examples/interactive/input/model.json", "examples/interactive/submit.py",
                  "examples/matlab/demo.m", "examples/matlab/scs_add.m", "examples/python/submit.py",
                  "examples/neural/input/dataset.json", "examples/neural/submit.py", "examples/python/input/numbers.json",
                  "examples/python-trusted/main.py", "examples/python-trusted/numbers.json",
                  "examples/pytorch/main.py", "examples/tensorflow/main.py"))
    names.extend(p.relative_to(source).as_posix() for p in (source / "docs").glob("*.md"))
    return sorted(set(names))


def _manifest(source):
    digest = hashlib.sha256()
    for name in _files(source):
        path = child(source, name)
        data = path.read_bytes()
        if path.suffix == ".py":
            compile(data, name, "exec")
        digest.update(name.encode() + b"\0" + hashlib.sha256(data).digest())
    return digest.hexdigest()[:16]


def verify(home, key):
    if not isinstance(key, str) or not re.fullmatch(r"[0-9.]+-[a-f0-9]{16}", key):
        raise Problem("invalid_installation")
    folder = child(home, "versions/" + key)
    # A previous release can have a different module inventory.
    inventory = read_json(child(folder, "inventory.json"))
    digest = hashlib.sha256()
    for name in inventory:
        digest.update(name.encode() + b"\0" + hashlib.sha256(child(folder, name).read_bytes()).digest())
    if digest.hexdigest()[:16] != key.split("-")[-1]:
        raise Problem("invalid_installation")
    return folder


def install(home=None, source=ROOT):
    source = Path(source).resolve()
    home = outside_checkout(Path(home or program_home()))
    marker = child(home, "installation.json")
    if not marker.exists():
        if any(home.iterdir()):
            raise Problem("install_folder_busy")
        atomic_json(marker, {"product": "SuperComputeScheduler"})
    if read_json(marker) != {"product": "SuperComputeScheduler"}:
        raise Problem("install_folder_busy")
    with state_lock(home):
        active = child(home, "active.json")
        old = read_json(active) if active.exists() else {}
        key = __version__ + "-" + _manifest(source)
        release = child(home, "versions/" + key)
        if not release.exists():
            release.parent.mkdir(exist_ok=True)
            with tempfile.TemporaryDirectory(dir=release.parent) as temp:
                stage = Path(temp) / "app"
                names = _files(source)
                for name in names:
                    target = stage / name
                    target.parent.mkdir(exist_ok=True, parents=True)
                    shutil.copyfile(child(source, name), target)
                # Public text may coincide with an unrelated end user's account name.
                if scan(stage, check_identity=False) or _manifest(stage) != key.split("-")[-1]:
                    raise Problem("invalid_installation")
                atomic_json(stage / "inventory.json", names)
                stage.rename(release)
        verify(home, key)
        _write(child(home, "start.py"), BOOT)
        for name, option in ROLES.items():
            _write(child(home, name), launcher(option))
        record = {"current": key, "previous": old.get("current")} if old.get("current") != key else old
        atomic_json(active, record)
        return record


def launcher(option, prefix="%~dp0"):
    return ('@echo off\nsetlocal\npython -B -c "import tkinter,sys;sys.exit(sys.version_info < (3,11))" >nul 2>nul\nif errorlevel 1 (\n'
            f'  py -3 -B "{prefix}start.py" {option}\n) else (\n  python -B "{prefix}start.py" {option}\n)\n'
            'if errorlevel 1 pause\n')


def add_menu(home):
    if os.name != "nt" or home != program_home() or "APPDATA" not in os.environ:
        return
    menu = Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs/SuperComputeScheduler"
    menu.mkdir(parents=True, exist_ok=True)
    for name, option in ROLES.items():
        _write(child(menu, name), launcher(option, "%LOCALAPPDATA%/SuperComputeScheduler/app/"))


def rollback(home=None):
    home = Path(home or program_home()).resolve()
    if not (home / "active.json").exists():
        raise Problem("no_previous_release")
    with state_lock(home):
        old = read_json(child(home, "active.json"))
        if not old.get("previous"):
            raise Problem("no_previous_release")
        verify(home, old["previous"])
        updated = dict(current=old["previous"], previous=old["current"])
        atomic_json(home / "active.json", updated)
        return updated


def setup():
    import tkinter as tk
    from tkinter import messagebox, ttk
    from .desktop import error_text
    from .gui import theme
    from .host import prepare_server
    root = tk.Tk()
    root.title("SuperComputeScheduler · 安装与升级")
    theme(root)
    panel = ttk.Frame(root, padding=22, style="Card.TFrame")
    panel.pack(fill="both", expand=True)
    ttk.Label(panel, text="SuperComputeScheduler   /   " + __version__, style="Title.TLabel").pack(anchor="w")
    ttk.Label(panel, text="按当前 Windows 用户安装。升级保留旧版本，重新打开程序后生效。\n不会自动重启服务或迁移用户项目。",
              style="Card.TLabel").pack(anchor="w", pady=10)
    note = tk.StringVar(root, value="首次安装后请选择本机角色。管理端默认仅监听本机。")
    def call(fn):
        try:
            fn()
        except Exception as exc:
            note.set(error_text(exc))
    def deploy():
        home = program_home()
        state = install(home)
        add_menu(home)
        note.set("已安装 " + state["current"] + "，可从开始菜单 SuperComputeScheduler 启动。")
    def revert():
        state = rollback()
        note.set("下次启动切换至 " + state["current"] + "。只切换程序，不回滚业务数据。")
    def launch(role):
        path = program_home()
        if not (path / "active.json").is_file():
            deploy()
        subprocess.Popen([sys.executable, "-B", str(path / "start.py"), role], cwd=path,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        note.set("已请求启动，请查看新窗口。其他实例不会被关闭。")
    def python_mode(enabled):
        if not messagebox.askyesno("管理端 · 可信 Python", "仅修改本软件专属管理端的 Python 配置，需先关闭该服务。\n"
                                  "启用后，持有该服务用户凭据的人能以服务账户运行任意代码。请只用于隔离的可信项目。\n"
                                  f"是否{'启用' if enabled else '停用'}？", parent=root, default="no"):
            return
        prepare_server(private_location() / "server", trusted=enabled)
        note.set("已更新服务配置。请启动管理端，已有项目请核对配置中的 Python 版本。")
    for actions in [
        [("安装 / 升级", deploy), ("切换上个版本", revert)],
        [("普通客户端", lambda: launch("--client")), ("管理端和服务", lambda: launch("--server")),
         ("本机双角色示例", lambda: launch("--lab"))],
        [("启用可信 Python…", lambda: python_mode(True)), ("停用可信 Python…", lambda: python_mode(False))],
    ]:
        row = ttk.Frame(panel, style="Card.TFrame")
        row.pack(fill="x", pady=6)
        for title, action in actions:
            ttk.Button(row, text=title, command=lambda fn=action: call(fn)).pack(side="left", padx=(0, 8))
    ttk.Label(panel, textvariable=note, style="Card.TLabel", wraplength=525, foreground="#135fc4").pack(anchor="w", pady=10)
    root.mainloop()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--install", action="store_true")
    parser.add_argument("--rollback", action="store_true")
    args = parser.parse_args()
    if args.install or args.rollback:
        print(json.dumps(rollback() if args.rollback else install()))
    else:
        setup()
