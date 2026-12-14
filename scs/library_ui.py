"""Search and audit local results without starting a server or invoking a solver."""
from __future__ import annotations

import os
import queue
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import ttk

from .common import Problem, private_root, read_json
from .desktop import STATES, error_text
from .preview import prepare, preview
from .receipts import LABELS
from .sdk import Client


def offline_client(lab=None, credentials=None, state=None):
    """Read an existing client profile. Never initialize a controller or access admin credentials."""
    try:
        if credentials is None:
            base = Path(lab) if lab else private_root() / "local-lab"
            if read_json(base / "lab.json").get("kind") != "scs-isolated-local-lab":
                raise ValueError()
            connection = base / "controller" / "client.json"
            state = base / "client-state"
        else:
            connection = Path(credentials)
            state = Path(state or os.environ.get("SCS_CLIENT_STATE_DIR") or private_root() / "client-state")
        if not (state / "device.json").is_file():
            raise ValueError()
        return Client.from_file(connection, state_dir=state)
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        raise Problem("local_lab_results_unavailable" if credentials is None else "offline_connection_unavailable") from None


def size_text(size):
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} KB"
    return f"{size / 1024**2:.1f} MB"


class LibraryPanel(ttk.Frame):
    def __init__(self, parent, *, locate=None):
        super().__init__(parent, padding=(14, 10), style="Card.TFrame")
        self.locate = locate
        self.client = None
        self.rows, self.checks = {}, {}
        self.busy = False
        self.skipped = 0
        self.pending = queue.Queue()
        self.generation = 0
        self.timer = None
        self.query = tk.StringVar(self)
        self.filter = tk.StringVar(self, "全部软件")
        self.total, self.note = tk.StringVar(self), tk.StringVar(self)
        self.rowconfigure(2, weight=1)
        self.columnconfigure(0, weight=1)
        ttk.Label(self, text="本机已取回的文件    ·    无需服务器在线    ·    预览核验所读文件，完整检查请点「核验全部文件」",
                  style="Card.TLabel", foreground="#52677c").grid(row=0, column=0, sticky="w", pady=(0, 8))
        tools = ttk.Frame(self, style="Card.TFrame")
        tools.grid(row=1, column=0, sticky="ew", pady=(0, 8))
        ttk.Label(tools, text="搜索", style="Card.TLabel").pack(side="left")
        ttk.Entry(tools, textvariable=self.query, width=23).pack(side="left", padx=7)
        self.software = ttk.Combobox(tools, width=15, state="readonly", textvariable=self.filter, values=["全部软件"])
        self.software.pack(side="left")
        ttk.Button(tools, text="清空筛选", command=self.clear).pack(side="left", padx=7)
        self.reload = ttk.Button(tools, text="刷新本地列表", command=self.refresh)
        self.reload.pack(side="right")
        ttk.Label(tools, textvariable=self.total, style="Card.TLabel").pack(side="right", padx=10)
        box = ttk.Frame(self)
        box.grid(row=2, column=0, sticky="nsew")
        self.table = table = ttk.Treeview(box, columns=("when", "name", "project", "software", "files", "size", "check"),
                                        show="headings", height=4, selectmode="browse")
        for key, label, width in zip(table["columns"], ("登记时间", "任务名", "项目", "软件", "文件", "总大小", "本次核验"),
                                     (118, 170, 125, 113, 58, 92, 106)):
            table.heading(key, text=label, anchor="w")
            table.column(key, width=width, minwidth=42, anchor="w")
        table.tag_configure("ok", foreground="#08786a")
        table.tag_configure("bad", foreground="#a53122")
        scroll = ttk.Scrollbar(box, command=table.yview)
        scroll.pack(side="right", fill="y")
        table.configure(yscrollcommand=scroll.set)
        table.pack(fill="both", expand=True)
        self.detail = ttk.Label(self, style="Card.TLabel", wraplength=820, foreground="#19334c")
        self.detail.grid(row=3, column=0, sticky="w", pady=7)
        controls = ttk.Frame(self, style="Card.TFrame")
        controls.grid(row=4, column=0, sticky="ew")
        self.view = ttk.Button(controls, text="查看结果", style="Action.TButton", command=lambda: self.run("preview"))
        self.verify = ttk.Button(controls, text="核验全部文件", command=lambda: self.run("verify"))
        self.directory = ttk.Button(controls, text="打开结果目录", command=lambda: self.run("folder"))
        self.copy = ttk.Button(controls, text="复制任务 ID", command=self.copy_id)
        self.actions = [self.view, self.verify, self.directory, self.copy]
        if locate:
            self.actions.append(ttk.Button(controls, text="定位原任务", command=self.locate_job))
        for button in self.actions:
            button.pack(side="left", padx=(0, 7))
        ttk.Label(self, textvariable=self.note, style="Card.TLabel", foreground="#16528b", wraplength=820
                  ).grid(row=5, column=0, sticky="w", pady=(8, 0))
        table.bind("<<TreeviewSelect>>", self.select)
        table.bind("<Return>", lambda _: self.view.invoke())
        table.bind("<Double-1>", lambda e: self.view.invoke() if table.identify_row(e.y) else None)
        self.query.trace_add("write", self.filter_rows)
        self.filter.trace_add("write", self.filter_rows)
        self.bind("<Destroy>", self.destroyed)
        self.bind_client(None)

    def destroyed(self, event):
        if event.widget is self and self.timer:
            self.after_cancel(self.timer)
            self.timer = None

    def bind_client(self, client):
        self.generation += 1
        self.client = client
        self.busy = False
        self.refresh_due = False
        self.rows, self.checks = {}, {}
        self.skipped = 0
        self.software.configure(values=["全部软件"])
        for child in self.winfo_children():
            if isinstance(child, tk.Toplevel):
                child.destroy()
        self.clear()
        self.note.set("按任务名、客户、项目、软件、版本或任务 ID 搜索。" if client else "请先选择原用户连接文件。")
        self.select()

    def clear(self):
        self.query.set("")
        self.filter.set("全部软件")

    def selected(self):
        selected = self.table.selection()
        return self.rows.get(selected[0]) if selected else None

    def filter_rows(self, *_):
        selected = self.table.selection()
        match, software = self.query.get().strip().casefold(), self.filter.get()
        self.table.delete(*self.table.get_children())
        count = 0
        for key, row in self.rows.items():
            if software != "全部软件" and row["software"] != software:
                continue
            if match and not any(match in row[k].casefold() for k in (*LABELS, "id")):
                continue
            count += 1
            stamp = time.strftime("%m-%d %H:%M", time.localtime(row["indexed_at"]))
            tag, status, _ = self.checks.get(key, ("", "未核验", ""))
            self.table.insert("", "end", iid=key, tags=(tag,), values=(stamp, row["name"], row["project"],
                              row["software"], row["file_count"], size_text(row["bytes"]), status))
        if count:
            self.table.selection_set(selected[0] if selected and self.table.exists(selected[0]) else self.table.get_children()[0])
        self.total.set(f"{count} / {len(self.rows)} 项" + (f"   跳过 {self.skipped} 条异常记录" if self.skipped else ""))
        self.select()

    def select(self, *_):
        row = self.selected()
        for button in self.actions:
            button.state(["!disabled" if row and not self.busy else "disabled"])
        self.reload.state(["!disabled" if self.client and not self.busy else "disabled"])
        if not row:
            self.detail.configure(text="暂无匹配结果。请清空筛选。" if self.rows else "使用当前用户取回结果后，文件将在这里列出。")
            return
        state = "计算成功" if row["state"] in {"returning", "completed"} else STATES.get(row["state"], "已取回")
        text = f"{row['client'][:20]} / {row['project'][:20]}    {row['software']} {row['version']}    {state}    {row['id']}"
        if row["id"] in self.checks:
            text += "\n" + self.checks[row["id"]][2]
        self.detail.configure(text=text)

    def copy_id(self):
        if row := self.selected():
            self.clipboard_clear()
            self.clipboard_append(row["id"])
            self.note.set("任务 ID 已复制。")

    def locate_job(self):
        if row := self.selected():
            if not self.locate(row["id"]):
                self.note.set("当前未加载原任务。联网刷新任务中心后重试，本地文件仍可查看。")

    def refresh(self):
        if self.busy:
            self.refresh_due = True
        else:
            self.run("list")

    def run(self, action):
        if self.busy or not self.client:
            return
        entry = self.selected()
        if not entry and action != "list":
            return
        key = entry["id"] if entry else None
        index = self.client._results_index
        generation = self.generation
        pending = self.pending
        self.busy = True
        self.select()
        self.note.set("正在核对本机文件的 SHA-256…" if action == "verify" else "正在读取本地记录…")

        def work():
            try:
                if action == "list":
                    result = index.list()
                elif action == "verify":
                    result = index.verify(key)
                else:
                    job = index.read(key)
                    folder = index.folder(job)
                    result = (folder, job, prepare(folder, job)) if action == "preview" else folder
                pending.put((generation, action, key, result, None))
            except Exception as error:
                pending.put((generation, action, key, None, error_text(error)))

        threading.Thread(target=work, daemon=True).start()
        if not self.timer:
            self.timer = self.after(60, self.pump)

    def pump(self):
        self.timer = None
        while True:
            try:
                generation, action, key, value, error = self.pending.get_nowait()
            except queue.Empty:
                break
            if generation != self.generation:
                continue
            self.busy = False
            self.select()
            if error:
                if key and action != "list":
                    self.checks[key] = ("bad", "需检查", error)
                    self.filter_rows()
                self.note.set(error)
            elif action == "list":
                entries, self.skipped = value
                self.rows = {r["id"]: r for r in entries}
                self.checks.clear()
                choices = ["全部软件", *sorted({r["software"] for r in entries})]
                self.software.configure(values=choices)
                if self.filter.get() not in choices:
                    self.filter.set("全部软件")
                self.filter_rows()
                self.note.set("按任务名、客户、项目、软件、版本或任务 ID 搜索。核验只检查交付清单中的文件。")
            elif action == "verify":
                self.report(key, value)
            elif action == "preview":
                preview(self, *value)
                self.note.set("已按本机清单检查预览使用的文件。")
            elif action == "folder":
                try:
                    if os.name == "nt":
                        os.startfile(value)
                        self.note.set("已打开结果目录。")
                    else:
                        self.note.set("本机目录 · " + str(value))
                except OSError as exc:
                    self.note.set(error_text(exc))
        if self.busy:
            self.timer = self.after(60, self.pump)
        elif self.refresh_due:
            self.refresh_due = False
            self.refresh()

    def report(self, key, report):
        if report["ok"]:
            stamp = time.strftime("%H:%M:%S")
            self.checks[key] = ("ok", "通过 " + stamp, f"清单中 {report['total']} 个文件的大小和 SHA-256 全部一致。")
            self.note.set("本次核验通过。文件移动或修改后请重新核验。")
        else:
            issues = [(label, report[k]) for k, label in (("missing", "缺失"), ("changed", "内容不符"),
                      ("unreadable", "无法读取")) if report[k]]
            note = "   ".join(f"{label} {len(files)} 个" for label, files in issues)
            self.checks[key] = ("bad", "未通过", note + "    首个异常文件 " + issues[0][1][0][:50])
            self.note.set("请恢复原文件，或在服务端清理前选原任务「另存结果…」。")
        self.filter_rows()


def main(lab=None, credentials=None, state=None):
    from .gui import theme
    client = offline_client(lab=lab, credentials=credentials, state=state)
    root = tk.Tk()
    root.title("SuperComputeScheduler · 本地结果库（离线）")
    root.geometry("960x580")
    root.minsize(870, 430)
    theme(root)
    panel = LibraryPanel(root)
    panel.pack(fill="both", expand=True, padx=12, pady=12)
    panel.bind_client(client)
    panel.refresh()
    root.mainloop()
