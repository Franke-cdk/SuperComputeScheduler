"""Collect an increment, keeping the checkpoint and total unambiguous."""
import tkinter as tk
from tkinter import filedialog, ttk

from .neural import MAX_EPOCHS


def choose_epochs(parent, job, start):
    previous = job["training_checkpoint"]["epoch"]
    remaining = MAX_EPOCHS - previous
    dialog = tk.Toplevel(parent)
    dialog.title("从检查点继续训练")
    dialog.transient(parent)
    dialog.resizable(False, False)
    panel = ttk.Frame(dialog, padding=22)
    panel.pack(fill="both", expand=True)
    ttk.Label(panel, text=f"已保存到第 {previous:,} 轮", font=("Microsoft YaHei UI", 15, "bold")).pack(anchor="w")
    req = job["resources"]
    ttk.Label(panel, text=f"{job['name'][:24]}   ·   {job['id'][:8]}    CPU {req['cpu']}    "
              f"内存 {req['ram_mb']} MB    暂存 {req['scratch_mb']} MB").pack(anchor="w", pady=(5, 14))
    number = tk.StringVar(dialog, str(min(1000, remaining)))
    line = ttk.Frame(panel)
    line.pack(fill="x")
    ttk.Label(line, text="新增轮数").pack(side="left")
    field = ttk.Entry(line, width=10, textvariable=number)
    field.pack(side="left", padx=12)
    ttk.Label(line, text=f"可增加 1 至 {remaining:,} 轮").pack(side="left")
    message = ttk.Label(panel, font=("Microsoft YaHei UI", 12, "bold"))
    message.pack(anchor="w", pady=(8, 14))
    directory = None
    if any(f["path"].casefold() == "dataset.json" for f in job["inputs"]):
        data = ttk.Frame(panel)
        data.pack(fill="x", pady=(0, 8))
        label = ttk.Label(data, text="使用原输入目录中的 dataset.json")
        label.pack(side="left")

        def locate():
            nonlocal directory
            selected = filedialog.askdirectory(parent=dialog, title="选择包含相同 dataset.json 的目录")
            if selected:
                directory = selected
                label.configure(text="已重新选择目录，提交前核对原文件哈希")

        ttk.Button(data, text="重新定位…", command=locate).pack(side="right")
        note = "仅上传核验后的原数据和 checkpoint.json。"
    else:
        note = "原任务使用内置 XOR 数据，仅上传核验后的 checkpoint.json。"
    ttk.Label(panel, text=note + "保留学习率和检查点间隔，作为新任务排队。原结果不会被覆盖。",
              wraplength=490, foreground="#52677c").pack(anchor="w", pady=(4, 16))
    buttons = ttk.Frame(panel)
    buttons.pack(fill="x")

    def validate(*_):
        value = number.get().strip()
        count = int(value) if 0 < len(value) <= 6 and value.isascii() and value.isdecimal() else 0
        if 1 <= count <= remaining:
            message.configure(text=f"{previous:,} + {count:,}  →  目标 {previous + count:,} 轮", foreground="#08786a")
            submit.state(["!disabled"])
            return count
        message.configure(text=f"请输入 1 至 {remaining:,} 的整数", foreground="#b12b3b")
        submit.state(["disabled"])

    def confirm():
        count = validate()
        if count:
            dialog.destroy()
            start(count, directory)

    submit = ttk.Button(buttons, text="提交续训", style="Action.TButton", command=confirm)
    submit.pack(side="right")
    ttk.Button(buttons, text="返回", command=dialog.destroy).pack(side="right", padx=8)
    dialog.bind("<Escape>", lambda _: dialog.destroy())
    field.bind("<Return>", lambda _: confirm())
    number.trace_add("write", validate)
    validate()
    dialog.grab_set()
    field.focus_set()
    field.selection_range(0, "end")
