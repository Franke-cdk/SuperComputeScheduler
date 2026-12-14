"""Local startup checks. No controller, network requests, secrets or queue access."""
import argparse
import json
import os
import sys
import tempfile
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REQUIRED = (
    "__init__", "__main__", "adapter_template", "admin_gui", "admin_review", "cli", "collection_ui", "common",
    "config", "connector", "core", "desktop", "doctor", "drafts", "forecast", "gui", "interactive_worker", "launcher",
    "library_ui", "linked", "linked_ui", "local_lab", "metrics", "model_files", "neural", "policy", "preflight",
    "preflight_ui", "preview", "receipts", "recovery",
    "recovery_ui", "sdk", "server", "sessions", "setup_ui", "training_ui", "versions", "viewer",
    "window_stream", "winjob", "worker", "distribution", "host", "privacy",
    "solver_bridge", "vendor_gui_bridge", "interactive_demo", "surface", "hub",
    "pool", "poisson", "contributor", "sharing_ui", "updates", "update_ui",
    "observations", "observation_ui",
)
TITLES = {
    "python": "Python 环境", "files": "程序文件", "tk": "桌面组件", "sqlite": "数据库组件",
    "state": "实验室目录", "write": "临时读写", "guide": "离线图解",
}
# Only these static texts and codes may enter a report. No exception strings or path values.
MESSAGES = {
    "python_ok": ("pass", "Python 版本满足 Windows 客户端要求。"),
    "python_old": ("fail", "请使用 Python 3.11 或更高版本。安装时勾选 Tcl/Tk。"),
    "python_other": ("warn", "当前环境不在 Windows 64 位 CPython 验收范围内，窗口和进程限制需要另行验证。"),
    "files_ok": ("pass", "本机实验室所需的 Python 模块齐全，已通过语法检查。"),
    "files_missing": ("fail", "请将完整源码包解压到新的文件夹，保留 scs 和 docs。请勿在压缩包内直接双击。"),
    "files_invalid": ("fail", "部分程序文件无法读取或解析，请核对 Python 版本并重新解压完整源码包。"),
    "tk_ok": ("pass", "已创建并关闭隐藏的 Tk 窗口。"),
    "tk_missing": ("fail", "当前 Python 缺少 Tcl/Tk。请在 Python 安装程序中添加 Tcl/Tk 组件。"),
    "tk_failed": ("fail", "Tk 无法初始化。请在已登录的桌面重试，仍失败时检查 Tcl/Tk 安装。"),
    "sqlite_ok": ("pass", "已用独立内存数据库验证 SQLite。"),
    "sqlite_failed": ("fail", "SQLite 无法读写。请使用包含 sqlite3 的完整 Python 安装。"),
    "state_ok": ("pass", "目录适用于首次启动，或具有本机实验室标记和必要文件。"),
    "state_source": ("fail", "请将 SCS_PRIVATE_DIR 或 --state 改为源码目录以外的专用文件夹。"),
    "state_foreign": ("fail", "目标已有其他内容。请选择新的空目录，勿清空或覆盖原文件。"),
    "state_invalid": ("fail", "实验室标记或必要文件异常。请先保留原目录，恢复备份或另选空目录测试。"),
    "state_unavailable": ("fail", "目录不可访问。请检查路径、磁盘与权限，选择可用的本地专用目录。"),
    "write_ok": ("pass", "在可用的上级目录内完成独立临时文件写入、改名和清理。"),
    "write_failed": ("fail", "临时文件无法写入、改名或清理。请检查可用空间与权限，或改用其他专用目录。"),
    "not_checked": ("skip", "请先解决前面的错误，再重新检查。"),
    "guide_ok": ("pass", "可以打开本机操作卡，离线练习提交、取回和故障恢复。"),
    "guide_missing": ("warn", "未找到 docs/local-lab.html。请从源码包恢复 docs 文件夹。"),
}
LABELS = {"pass": "通过", "warn": "提醒", "fail": "需处理", "skip": "未检查"}
LIMITS = "不启动服务，不检查端口、控制器锁、商业许可或真实求解。"


def python_check():
    if sys.version_info < (3, 11):
        return "python_old"
    if os.name != "nt" or sys.maxsize <= 2**32 or sys.implementation.name != "cpython":
        return "python_other"
    return "python_ok"


def files_check():
    for name in REQUIRED:
        path = ROOT / "scs" / (name + ".py")
        if not path.is_file():
            return "files_missing"
        compile(path.read_bytes(), name, "exec")
    return "files_ok"


def tk_check():
    try:
        import tkinter as tk
        from tkinter import ttk
    except ImportError:
        return "tk_missing"
    root = tk.Tk()
    try:
        root.withdraw()
        ttk.Frame(root).destroy()
    finally:
        root.destroy()
    return "tk_ok"


def sqlite_check():
    import sqlite3
    with closing(sqlite3.connect(":memory:")) as conn:
        conn.execute("CREATE TABLE sample (value INTEGER)")
        conn.execute("INSERT INTO sample VALUES (1)")
        if conn.execute("SELECT value FROM sample").fetchone() == (1,):
            return "sqlite_ok"
    return "sqlite_failed"


def state_location(state):
    if state is None:
        from .common import private_location
        state = private_location() / "local-lab"
    return Path(state).expanduser().resolve()


def state_check(path):
    if path == ROOT or ROOT in path.parents:
        return "state_source"
    if not path.exists():
        return "state_ok"
    if not path.is_dir() or not os.access(path, os.R_OK | os.W_OK):
        return "state_unavailable"
    marker = path / "lab.json"
    if not marker.exists():
        return "state_foreign" if next(path.iterdir(), None) is not None else "state_ok"
    if marker.resolve() != marker or not marker.is_file() or marker.stat().st_size > 4096:
        return "state_invalid"
    try:
        info = json.loads(marker.read_bytes())
    except (ValueError, RecursionError):
        return "state_invalid"
    if (not isinstance(info, dict) or info.get("kind") != "scs-isolated-local-lab" or info.get("schema") != 1
            or type(info.get("port")) is not int or not 1 <= info["port"] <= 65535):
        return "state_invalid"
    # Check only presence. Never open configuration, connection files, locks, jobs or databases.
    for name in ("config.json", "client.json", "admin.json", "scheduler.sqlite"):
        required = path / "controller" / name
        if required.resolve() != required or not required.is_file():
            return "state_invalid"
    return "state_ok"


def write_check(path):
    # Use a temporary sibling, even for an existing lab. Never create or initialize the target.
    parent = next(p for p in path.parents if p.exists())
    if not parent.is_dir():
        return "write_failed"
    with tempfile.TemporaryDirectory(prefix=".scs-start-", dir=parent) as temp:
        test = Path(temp) / "probe"
        test.write_bytes(b"scs")
        if test.rename(Path(temp) / "renamed").read_bytes() != b"scs":
            return "write_failed"
    return "write_ok"


def diagnose(state=None):
    rows = []

    def add(key, probe, fallback):
        try:
            code = probe()
            if code not in MESSAGES:
                code = fallback
        except Exception:
            code = fallback
        rows.append({"check": key, "status": MESSAGES[code][0], "code": code})
        return code

    add("python", python_check, "python_old")
    add("files", files_check, "files_invalid")
    add("tk", tk_check, "tk_failed")
    add("sqlite", sqlite_check, "sqlite_failed")
    try:
        path = state_location(state)
    except Exception:
        path = None
    state_code = add("state", lambda: state_check(path), "state_unavailable")
    if state_code == "state_ok":
        add("write", lambda: write_check(path), "write_failed")
    else:
        add("write", lambda: "not_checked", "not_checked")
    add("guide", lambda: "guide_ok" if (ROOT / "docs" / "local-lab.html").is_file() else "guide_missing",
        "guide_missing")
    return {"schema": 1, "ready": not any(row["status"] == "fail" for row in rows), "checks": rows}


def text_report(report, *, custom=False):
    title = "启动检查通过" if report["ready"] else "请先处理以下问题"
    lines = [title]
    for row in report["checks"]:
        lines.append(f"[{LABELS[row['status']]}] {TITLES[row['check']]}    {MESSAGES[row['code']][1]}")
    lines.append(LIMITS)
    if report["ready"]:
        lines.append("启动时请为 python -m scs local-lab --state 指定这次检查的目录。" if custom
                     else "下一步可在启动中心选择本机双角色示例，源码版可双击 Start-Local-Lab.cmd。")
    return "\n".join(lines)


def run(state=None, *, as_json=False, window=False):
    report = diagnose(state)
    if window and state is None and not as_json:
        if all(row["status"] != "fail" for row in report["checks"] if row["check"] in {"files", "tk", "python"}):
            try:
                from .setup_ui import show
                launch = show(report)
            except Exception:
                print(text_report(report))
                print("检查窗口无法打开，请核对程序文件与 Tcl/Tk。")
                return 1
            if launch:
                from .launcher import start
                return start()
            return 0
    print(json.dumps(report, ensure_ascii=True) if as_json else text_report(report, custom=state is not None))
    return 0 if report["ready"] else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="SuperComputeScheduler startup checks")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--window", action="store_true")
    mode.add_argument("--json", action="store_true")
    flags = parser.parse_args()
    raise SystemExit(run(as_json=flags.json, window=flags.window))
