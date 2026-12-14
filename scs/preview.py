"""Read-only previews of local, verified example outputs."""
import csv
import io
import math
import os
import tkinter as tk
from tkinter import ttk

from .common import MIB, Problem
from .desktop import summary
from .receipts import checked_bytes


def series(folder, software, outputs):
    if software == "model-solve":
        filename, x, y, title = "solution.csv", "x", "u", "仿真解   u(x)"
    elif software == "neural-demo":
        filename, x, y, title = "metrics.csv", "epoch", "loss", "训练损失   Loss / Epoch"
    else:
        return "", []
    raw = checked_bytes(folder, outputs, filename, 8 * MIB)
    if raw is None:
        return "", []
    points = []
    with io.StringIO(raw.decode("utf-8"), newline="") as stream:
        for row in csv.DictReader(stream):
            point = float(row[x]), float(row[y])
            if all(math.isfinite(v) for v in point):
                points.append(point)
    return title, points


def chart(canvas, points):
    canvas.delete("all")
    if not points:
        return
    left, right = 79, max(150, canvas.winfo_width()-48)
    top, bottom = 19, max(75, canvas.winfo_height()-32)
    xs, ys = zip(*points)
    xmin, xmax, ymin, ymax = min(xs), max(xs), min(ys), max(ys)
    for i in range(5):
        y = top + (bottom - top)*i/4
        canvas.create_line(left, y, right, y, fill="#e0e8ee")
        canvas.create_text(left-10, y, text=f"{ymax-(ymax-ymin)*i/4:.4g}", anchor="e", fill="#52677c")
        canvas.create_text(left+(right-left)*i/4, bottom+16, text=f"{xmin+(xmax-xmin)*i/4:.4g}", fill="#52677c")
    coords = []
    for x, y in [*points[:-1:max(1, len(points)//1600)], points[-1]]:
        coords.extend([left+(right-left)*(x-xmin)/(xmax-xmin or 1), bottom-(bottom-top)*(y-ymin)/(ymax-ymin or 1)])
    if len(coords) >= 4:
        canvas.create_line(*coords, width=2.5, fill="#135fc4")
    x, y = coords[-2:]
    canvas.create_oval(x-4, y-4, x+4, y+4, fill="#08786a", outline="")


def prepare(folder, job):
    if not folder or not folder.is_dir():
        raise Problem("directory_unavailable")
    try:
        short = summary(folder, job["software"], job["outputs"])
        title, points = series(folder, job["software"], job["outputs"])
    except (csv.Error, ValueError, TypeError, KeyError, OverflowError):
        raise Problem("invalid_result_preview") from None
    return short, title, points


def preview(root, folder, job, prepared=None):
    short, title, points = prepared if prepared is not None else prepare(folder, job)
    top = tk.Toplevel(root)
    top.title("本地结果 · " + job["name"])
    top.geometry("740x570")
    panel = ttk.Frame(top, padding=18)
    panel.pack(fill="both", expand=True)
    ttk.Label(panel, text=job["name"][:40], font=("Microsoft YaHei UI", 15, "bold")).pack(anchor="w")
    ttk.Label(panel, text=short or "已取回本地，可打开目录查看文件。",
              foreground="#08786a").pack(anchor="w", pady=8)
    if points:
        if prior := job.get("continued_from"):
            ttk.Label(panel, text=f"接续任务 {prior['job_id'][:8]} 的第 {prior['epoch']} 轮检查点。"
                      f"下图为本次训练区间，目标为累计 {prior['target_epoch']} 轮。").pack(anchor="w")
        ttk.Label(panel, text=title).pack(anchor="w")
        canvas = tk.Canvas(panel, height=205, bg="white", highlightthickness=0)
        canvas.pack(fill="both", expand=True, pady=6)
        canvas.bind("<Configure>", lambda _: chart(canvas, points))
    if os.name == "nt":
        ttk.Button(panel, text="打开结果目录", command=lambda: os.startfile(folder)).pack(side="bottom", anchor="e", pady=6)
        from .model_files import artifact
        if artifact(job):
            from .linked_ui import review_copy
            ttk.Button(panel, text="核验并在本机复查副本…",
                       command=lambda: review_copy(top, folder, job)).pack(side="bottom", anchor="e", pady=3)
    files = ttk.Treeview(panel, columns=("name", "size"), height=4, show="headings")
    files.heading("name", text="交付文件", anchor="w")
    files.heading("size", text="大小", anchor="w")
    files.column("name", width=430)
    files.column("size", width=120)
    scroll = ttk.Scrollbar(panel, command=files.yview)
    scroll.pack(side="right", fill="y")
    files.configure(yscrollcommand=scroll.set)
    files.pack(fill="both", expand=True)
    for f in job["outputs"]:
        files.insert("", "end", values=(f["path"], f"{f['size']:,} B"))
    return top
