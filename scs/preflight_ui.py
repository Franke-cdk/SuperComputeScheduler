"""Submission checks in the Windows task form. No job or transfer is started here."""
from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import ttk

from .common import MIB, tree_bytes
from .desktop import clock, explain, submission
from .library_ui import size_text

STATES = {
    "ready": ("当前资源够用", "#08786a"),
    "waiting": ("可以提交，当前需要排队", "#8c5100"),
    "blocked": ("当前无法提交", "#ae3027"),
}


def inspect_form(client, values):
    source, spec, target = submission(values)
    report = client.preflight(source, **spec)
    folder = Path(target["result"])
    used = tree_bytes(folder) if folder.exists() else 0
    return dict(report, local_used=used, local_quota=target["quota"] * MIB)


def show_report(parent, report, apply_minimum):
    top = tk.Toplevel(parent)
    top.title("提交前检查")
    top.transient(parent)
    top.bind("<Escape>", lambda _: top.destroy())
    card = ttk.Frame(top, padding=16, style="Card.TFrame")
    card.pack(fill="both", expand=True)
    title, color = STATES[report["state"]]
    ttk.Label(card, text=title + "    ·    " + clock(report["checked_at"]), style="Title.TLabel",
              foreground=color).pack(anchor="w")

    def line(text, ink="#52677c"):
        ttk.Label(card, text=text, style="Card.TLabel", foreground=ink,
                  wraplength=540, justify="left").pack(anchor="w", pady=(5, 0))

    reason = report["reason"]
    line(explain(reason) if reason else "通过当前规则检查。队列和预算可能变化，提交时将再次核对。", color)
    minimum = report["minimum_scratch_mb"]
    line(f"输入 {report['file_count']} 个文件（上限 {report['max_files']}） · "
         f"{size_text(report['input_bytes'])} · 最低暂存 {minimum} MB")
    requested, free = report["requested"], report["free"]
    available = min(report["user_scratch_free_mb"], free["scratch_mb"])
    rows = [
        ("CPU 份额", requested["cpu"], free["cpu"]),
        ("内存 MB", requested["ram_mb"], free["ram_mb"]),
        ("我的暂存 MB", requested["scratch_mb"], report["user_scratch_free_mb"]),
        ("服务端暂存 MB", requested["scratch_mb"], free["scratch_mb"]),
        ("我的并发名额", 1, report["free_slots"]),
    ]
    rows.extend(("许可 · " + pool, item["requested"], item["free"]) for pool, item in report["licenses"].items())
    peer = report.get("peer_capacity")
    if peer and peer["available"] is not None:
        for key,label in (("cpu","对方 CPU 份额"), ("ram_mb","对方内存 MB"), ("scratch_mb","对方暂存 MB")):
            rows.append((label,requested[key],peer["available"][key]))
    if peer and peer["reason"] and peer["reason"] != reason:
        line(explain(peer["reason"]),color)
    table = ttk.Frame(card)
    table.pack(fill="both", expand=True, pady=(10, 0))
    tree = ttk.Treeview(table, columns=("item", "want", "free"), show="headings", height=min(len(rows), 6))
    for key, name, width in (("item", "调度预算", 234), ("want", "本次申请", 144), ("free", "当前可用", 144)):
        tree.heading(key, text=name)
        tree.column(key, width=width, anchor="center")
    tree.tag_configure("short", foreground="#ae3027")
    for item, want, left in rows:
        tree.insert("", "end", values=(item, want, left), tags=("short",) if want > left else ())
    scroll = ttk.Scrollbar(table, command=tree.yview)
    tree.configure(yscrollcommand=scroll.set)
    scroll.pack(side="right", fill="y")
    tree.pack(fill="both", expand=True)

    estimate, limit = report["estimated_seconds"], report["max_job_seconds"]
    if estimate > limit:
        line(f"估时 {estimate} 秒超过运行时限 {limit} 秒，任务可能被提前终止。", "#8c5100")
    else:
        line(f"申报估时 {estimate} 秒 · 运行时限 {limit} 秒")
    used, quota = report["local_used"], report["local_quota"]
    if used >= quota:
        line("本地结果目录已达到限额，取回前请提高限额或更换目录。", "#8c5100")
    else:
        line(f"本地结果目录已用 {size_text(used)} · 限额 {size_text(quota)} · 取回时再核算")
    if minimum > available:
        line("最低暂存也超出当前可用预算，请缩小输入或等待旧任务清理。", "#ae3027")
    line("本次未上传文件、未创建任务或预留资源。许可按管理员预算核算。\n"
         "最低暂存只满足输入规则，请为求解、模型版本和输出留足空间。")
    actions = ttk.Frame(card, style="Card.TFrame")
    actions.pack(fill="x", pady=(12, 0))
    ttk.Button(actions, text="返回表单", command=top.destroy).pack(side="right")
    if reason == "inputs_exceed_half_scratch_budget" and minimum <= available:
        def fill():
            top.destroy()
            apply_minimum(minimum)

        ttk.Button(actions, text=f"填入最低暂存 {minimum} MB", command=fill,
                   style="Action.TButton").pack(side="right", padx=8)
    top.grab_set()
    return top
