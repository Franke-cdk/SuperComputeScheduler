"""An explicit, one-operation-at-a-time recovery tab in the Windows client."""
from tkinter import messagebox, ttk

from .common import Problem
from .desktop import clock, error_text, summary


LABELS = {"upload": "提交与上传", "save": "保存模型", "solve": "排队求解", "download": "取回结果"}
NOTES = {
    "upload": "将按原编号核对任务。服务尚未收到请求时会创建任务，输入未变时可续传。已接纳的任务不会重复运行。",
    "download": "将继续取回到当时选择的目录，校验文件并恢复与服务器不符的文件。请先另存本地修改。",
    "save": "将取回当时的模型版本。若原请求未到达，可能保存当前画面中的模型，请确认应用内已保存。此步不会提交求解。",
    "solve": "将按原版本和原任务编号核对或提交求解。接纳新求解会结束原编辑会话，请先妥善保存此后的更改。",
}


class RecoveryTab:
    def __init__(self, window):
        self.window = window
        self.items = {}
        self.running = None
        self.panel = panel = ttk.Frame(window.tabs, style="Card.TFrame", padding=(16, 12))
        window.tabs.add(panel, text="断线恢复")
        panel.columnconfigure(0, weight=1)
        panel.rowconfigure(1, weight=1)
        ttk.Label(panel, text="仅列出此设备和当前连接的未确认操作。选中一项，核对后再恢复。",
                  style="Card.TLabel").grid(row=0, column=0, sticky="w", pady=(0, 10))
        rows = ttk.Frame(panel)
        rows.grid(row=1, column=0, sticky="nsew")
        self.table = table = ttk.Treeview(rows, columns=("clock", "kind", "task", "job", "request"),
                                        show="headings", selectmode="browse", height=5)
        for key, label, width in zip(table["columns"], ("上次尝试", "操作", "任务", "原任务 ID", "请求 ID"),
                                     (125, 115, 255, 125, 125)):
            table.heading(key, text=label, anchor="w")
            table.column(key, width=width, minwidth=65, anchor="w")
        scrollbar = ttk.Scrollbar(rows, command=table.yview)
        scrollbar.pack(side="right", fill="y")
        table.configure(yscrollcommand=scrollbar.set)
        table.pack(fill="both", expand=True)
        self.info = ttk.Label(panel, style="Card.TLabel", wraplength=800, foreground="#52677c")
        self.info.grid(row=2, column=0, sticky="w", pady=(10, 8))
        bar = ttk.Frame(panel, style="Card.TFrame")
        bar.grid(row=3, column=0, sticky="ew")
        self.retry = ttk.Button(bar, text="恢复所选", style="Action.TButton", command=self.recover)
        self.retry.pack(side="left")
        self.ignore = ttk.Button(bar, text="仅移除提醒", command=self.dismiss)
        self.ignore.pack(side="left", padx=8)
        ttk.Button(bar, text="刷新列表", command=window.refresh).pack(side="right")
        table.bind("<<TreeviewSelect>>", self.detail)
        self.render([])

    def render(self, entries):
        selected = self.table.selection()
        self.items = {item["kind"] + "-" + item["id"]: item for item in entries}
        for key in self.table.get_children():
            if key not in self.items:
                self.table.delete(key)
        for index, (key, item) in enumerate(self.items.items()):
            job = self.window.jobs.get(item["job_id"], {})
            title = item.get("name") or job.get("name") or "等待确认"
            values = (clock(item["started"]), LABELS[item["kind"]], title[:32], item["job_id"][:12], item["id"][:12])
            if self.table.exists(key):
                self.table.item(key, values=values)
                self.table.move(key, "", index)
            else:
                self.table.insert("", index, iid=key, values=values)
        if entries and (not selected or selected[0] not in self.items):
            self.table.selection_set(next(iter(self.items)))
        self.window.tabs.tab(self.panel, text="断线恢复" + (f" ({len(entries)})" if entries else ""))
        self.detail()

    def selected(self):
        selected = self.table.selection()
        return self.items.get(selected[0]) if selected else None

    def detail(self, *_):
        item = self.selected()
        for button in (self.retry, self.ignore):
            button.state(["!disabled" if item and not self.running else "disabled"])
        if self.running:
            text = self.window.download_hint(self.running) or "正在核对原请求，请稍候…"
        elif not item:
            text = "请选择一条记录。" if self.items else "暂无待恢复操作。旧版未登记的上传仍可在任务中心选择「继续上传」。"
        else:
            revision = "    模型版本 " + item["revision_id"][:12] if item.get("revision_id") else ""
            text = "请求 " + item["id"] + revision + "\n" + NOTES[item["kind"]]
        self.info.configure(text=text)

    def dismiss(self):
        window, item = self.window, self.selected()
        client = window.client
        if self.running or not item or not client:
            return
        if messagebox.askyesno("仅移除提醒", "移除这条本机提醒？此操作不会取消任务或删除已保存的文件。",
                               default="no", parent=window.root):
            if window.client is not client:
                return
            try:
                client.dismiss_operation(item["kind"], item["id"])
                self.render(client.pending_operations())
                window.notice.set("已移除本机提醒，未取消任何任务。")
            except (Problem, OSError) as error:
                window.notice.set(error_text(error))

    def recover(self):
        window, item = self.window, self.selected()
        client = window.client
        if self.running or not item or not client:
            return
        kind, identifier, parent = item["kind"], item["id"], item["job_id"]
        key = "download" if kind == "download" else "submit"
        if key in window.busy or "resume:" + identifier in window.busy:
            window.notice.set("同类操作正在进行，请完成后重试。")
            return
        if not messagebox.askyesno("恢复" + LABELS[kind], "请求 " + identifier[:12] + "\n\n" + NOTES[kind] +
                                   "\n\n确认恢复这一项？", default="no", parent=window.root):
            return
        if window.client is not client or key in window.busy:
            return
        self.running = identifier
        if kind == "download":
            progress = window.start_download(parent)
        self.detail()

        def action():
            if kind == "download":
                status = client.job(parent).status()
                path = client.recover(kind, identifier, progress=progress)
                return path, summary(path, status["software"], status["outputs"]), status
            return client.recover(kind, identifier)

        def finish():
            self.running = None
            self.render(client.pending_operations())

        def done(result):
            finish()
            if kind == "download":
                path, short, status = result
                window.destinations.set(parent, result=str(path.parent), quota=item["local_quota_mb"],
                                        delivered=True, summary=short, summary_verified=True, files=status["outputs"],
                                        delivery_state=status["state"], version=status["version"],
                                        model_backend=status.get("model_backend", status["software"]))
                window.failed.pop(parent, None)
                window.track(parent)
                window.notice.set("原目录的文件已取回并通过校验。  " + short)
            elif kind == "save":
                window.track(parent)
                window.notice.set("模型版本已核验 · " + result["id"][:8] + "。本次只恢复保存，未提交求解。")
            else:
                if kind == "solve":
                    window.destinations.inherit(result.id, parent)
                window.track(result.id)
                window.notice.set("已按原编号核对请求，请查看任务状态 · " + result.id[:8])

        def failed(reason):
            finish()
            if kind == "download":
                window.failed[parent] = reason
            window.notice.set(reason)

        window.background(key, action, done, failed)
