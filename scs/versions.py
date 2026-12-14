"""Pick an immutable local model snapshot without browsing UUID folders."""
from datetime import datetime
import tkinter as tk
from tkinter import ttk


def choose(parent, editor, revisions, from_solve, start):
    dialog = tk.Toplevel(parent)
    dialog.title("继续编辑模型")
    dialog.transient(parent)
    dialog.geometry("720x420")
    dialog.minsize(660, 390)
    panel = ttk.Frame(dialog, padding=18)
    panel.pack(fill="both", expand=True)
    title = "本次求解使用的版本" if from_solve else "选择一个已同步的版本"
    ttk.Label(panel, text=title, font=("Microsoft YaHei UI", 14, "bold")).pack(anchor="w")
    req = editor["resources"]
    ttk.Label(panel, text=f"{editor['name'][:24]}   ·   {editor['software']} {editor['version']}    CPU {req['cpu']}"
              f"    内存 {req['ram_mb']} MB    暂存 {req['scratch_mb']} MB").pack(anchor="w", pady=(4, 12))
    listing = ttk.Frame(panel)
    listing.pack(fill="both", expand=True)
    columns = ("saved", "id", "files", "size")
    table = ttk.Treeview(listing, columns=columns, show="headings", selectmode="browse", height=4)
    for key, name, width in zip(columns, ("保存时间", "版本", "文件数", "大小"), (210, 145, 90, 110)):
        table.heading(key, text=name, anchor="w")
        table.column(key, width=width, anchor="w")
    scroll = ttk.Scrollbar(listing, command=table.yview)
    scroll.pack(side="right", fill="y")
    table.configure(yscrollcommand=scroll.set)
    table.pack(fill="both", expand=True)
    for revision in sorted(revisions, key=lambda r: r["created"], reverse=True):
        stamp = datetime.fromtimestamp(revision["created"]).strftime("%Y-%m-%d  %H:%M:%S")
        files = revision["manifest"]
        size = sum(f["size"] for f in files)
        amount = f"{size:,} B" if size < 1024 else f"{size / 1024:,.1f} KB"
        table.insert("", "end", iid=revision["id"], values=(stamp, revision["id"][:12], len(files), amount))
    table.selection_set(table.get_children()[0])
    prompt = "本机会校验并上传所选副本，使用原项目和软件版本重新排队。原模型及结果保留。"
    if editor["state"] == "running":
        prompt += "原会话仍在运行。并发或许可不足时，新任务会等待原会话结束。"
    ttk.Label(panel, text=prompt, wraplength=610, foreground="#52677c").pack(anchor="w", pady=12)
    controls = ttk.Frame(panel)
    controls.pack(fill="x")

    def submit():
        selected = table.selection()
        if selected:
            dialog.destroy()
            start(selected[0])

    ttk.Button(controls, text="新建编辑任务", style="Action.TButton", command=submit).pack(side="right")
    ttk.Button(controls, text="返回", command=dialog.destroy).pack(side="right", padx=8)
    dialog.bind("<Escape>", lambda _: dialog.destroy())
    dialog.grab_set()
    table.focus_set()
