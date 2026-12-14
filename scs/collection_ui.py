"""First-delivery queue for the Windows client. Only the confirmed rows are processed."""
from collections import deque
import math
from tkinter import filedialog, messagebox, ttk

from .common import Problem
from .desktop import clock, error_text, summary
from .library_ui import size_text
from .sdk import waiting_results


WARNING_SECONDS = 15 * 60


def remaining(job):
    """Use server times from the same snapshot, including when the device clock differs."""
    deadline, now = job.get("expires_at"), job.get("eta", {}).get("updated")
    if deadline is None or now is None:
        return "未提供", False
    seconds = deadline - now
    if seconds <= 0:
        return "已到预计时间", True
    if seconds < 60:
        return "不足 1 分钟", True
    minutes = math.ceil(seconds / 60)
    return (f"约 {minutes} 分钟" if minutes < 120 else f"约 {math.ceil(minutes / 60)} 小时",
            seconds <= WARNING_SECONDS)


def total_size(jobs):
    return size_text(sum(f["size"] for job in jobs for f in job["outputs"]))


class CollectionTab:
    def __init__(self, window):
        self.window = window
        self.panel = panel = ttk.Frame(window.tabs, style="Card.TFrame", padding=(14, 10))
        window.tabs.add(panel, text="待取回")
        panel.columnconfigure(0, weight=1)
        panel.rowconfigure(1, weight=1)
        self.banner = ttk.Label(panel, style="Title.TLabel")
        self.banner.grid(row=0, column=0, sticky="w", pady=(0, 8))
        box = ttk.Frame(panel)
        box.grid(row=1, column=0, sticky="nsew")
        self.table = table = ttk.Treeview(box, columns=("left", "time", "name", "project", "size", "state"),
                                        show="headings", height=4, selectmode="extended")
        for key, title, width in zip(table["columns"], ("预计剩余", "预计清理", "任务", "项目", "大小", "处理方式"),
                                     (110, 116, 195, 126, 93, 167)):
            table.heading(key, text=title, anchor="w")
            table.column(key, width=width, minwidth=52, anchor="w")
        table.tag_configure("soon", foreground="#a3361f", background="#fff3e7")
        table.tag_configure("regular", foreground="#19334c")
        scrollbar = ttk.Scrollbar(box, command=table.yview)
        scrollbar.pack(side="right", fill="y")
        table.configure(yscrollcommand=scrollbar.set)
        table.pack(fill="both", expand=True)
        self.detail = ttk.Label(panel, style="Card.TLabel", foreground="#52677c", wraplength=805)
        self.detail.grid(row=2, column=0, sticky="w", pady=(8, 6))
        bar = ttk.Frame(panel, style="Card.TFrame")
        bar.grid(row=3, column=0, sticky="ew")
        self.start = ttk.Button(bar, text="取回所选…", style="Action.TButton", command=self.confirm)
        self.urgent = ttk.Button(bar, text="只选临期", command=lambda: self.choose(True))
        self.all = ttk.Button(bar, text="全选可取回", command=lambda: self.choose(False))
        self.locate = ttk.Button(bar, text="定位任务", command=self.locate_job)
        self.stop = ttk.Button(bar, text="本项结束后停止", command=self.stop_after)
        for button in (self.start, self.urgent, self.all, self.locate):
            button.pack(side="left", padx=(0, 7))
        self.stop.pack(side="right")
        self.note = ttk.Label(panel, style="Card.TLabel", foreground="#16528b", wraplength=805)
        self.note.grid(row=4, column=0, sticky="w", pady=(8, 0))
        table.bind("<<TreeviewSelect>>", self.selection)
        table.bind("<Double-1>", lambda e: self.locate_job() if table.identify_row(e.y) else None)
        self.reset()

    def reset(self):
        self.jobs, self.received = {}, set()
        self.online, self.running, self.stopping = False, False, False
        self.plan = deque()
        self.note.configure(text="按 Ctrl 或 Shift 多选。自动取回与断线恢复的任务单独处理。")
        self.render()

    def update(self, jobs, received):
        self.jobs = {j["id"]: j for j in waiting_results(jobs)}
        self.received, self.online = received, True
        self.render()

    def offline(self):
        self.online = False
        if self.running:
            self.stopping = True
        self.render()

    def route(self, key):
        window = self.window
        item = window.destinations.items.get(key, {})
        if progress := window.download_hint(key, brief=True):
            return progress, False
        if "download-" + key in window.recovery.items:
            return ("文件已登记 · 待确认" if key in self.received else "请到断线恢复"), False
        if key in self.received or item.get("delivered"):
            return "已登记 · 请核对", False
        if item.get("auto") and key not in window.failed:
            return "等待自动取回", False
        return ("手动 · 原目录" if item.get("result") else "手动 · 需选目录"), True

    def render(self):
        urgent = 0
        for key in self.table.get_children():
            if key not in self.jobs:
                self.table.delete(key)
        for index, (key, job) in enumerate(self.jobs.items()):
            left, soon = remaining(job)
            urgent += int(soon)
            values = (left, clock(job.get("expires_at")), job["name"], job["project"],
                      total_size([job]), self.route(key)[0])
            tags = ("soon" if soon else "regular",)
            if self.table.exists(key):
                self.table.item(key, values=values, tags=tags)
                if self.table.index(key) != index:
                    self.table.move(key, "", index)
            else:
                self.table.insert("", index, iid=key, values=values, tags=tags)
        count = len(self.jobs)
        tab = f"待取回 ({count})" if count else "待取回"
        if not self.online and count:
            tab += " · 离线"
        elif urgent:
            tab += f" · 临期 {urgent}"
        self.window.tabs.tab(self.panel, text=tab)
        title = f"我的待取回结果 {count} 项    ·    预计 15 分钟内清理 {urgent} 项"
        if not self.online:
            title = "等待连接    ·    已列出的时间取自上次刷新"
        self.banner.configure(text=title, foreground="#a3361f" if urgent else "#19334c")
        self.selection()

    def chosen(self):
        keys = set(self.table.selection())
        return [job for key, job in self.jobs.items() if key in keys and self.route(key)[1]]

    def choose(self, soon):
        keys = [key for key, job in self.jobs.items() if self.route(key)[1] and (not soon or remaining(job)[1])]
        self.table.selection_set(keys)
        if keys:
            self.table.see(keys[0])
        self.selection()

    def selection(self, *_):
        selected = self.table.selection()
        jobs = self.chosen()
        ready = self.online and not self.running and "download" not in self.window.busy
        eligible = [j for k, j in self.jobs.items() if self.route(k)[1]]
        for button, enabled in ((self.start, ready and jobs), (self.all, ready and eligible),
                                (self.urgent, ready and any(remaining(j)[1] for j in eligible)),
                                (self.locate, len(selected) == 1), (self.stop, self.running and not self.stopping)):
            button.state(["!disabled" if enabled else "disabled"])
        tip = "仅列出本账户尚未确认交付的成功批处理。清理时间会随管理员规则变化。"
        if selected:
            tip = f"已选 {len(selected)} 项    可批量取回 {len(jobs)} 项 · {total_size(jobs)}"
            if len(selected) == 1:
                key = selected[0]
                if key in self.jobs:
                    tip += "    " + self.jobs[key]["software"] + "    ID " + key[:12]
                    if "download-" + key in self.window.recovery.items:
                        tip += "    请点「定位任务」核对并恢复。"
                    elif key in self.window.failed:
                        tip += "\n" + self.window.failed[key]
                    elif self.route(key)[1]:
                        item = self.window.destinations.items.get(key, {})
                        if item.get("result"):
                            tip += f"\n原限额 {item['quota']} MB    {item['result']}"
                        else:
                            tip += "\n请在下一步选择目录，使用「新建任务」中的本地限额。"
        self.detail.configure(text=tip)

    def locate_job(self):
        selection = self.table.selection()
        if len(selection) != 1:
            return
        key = selection[0]
        if not self.window.locate_download(key):
            self.window.locate_result(key)

    def confirm(self):
        window, jobs = self.window, self.chosen()
        client = window.client
        if not jobs or not self.online or not client or self.running or "download" in window.busy:
            return
        plan, paths = [], {}
        shared = None
        for job in jobs:
            record = window.destinations.items.get(job["id"], {})
            folder, quota = record.get("result"), record.get("quota")
            if not folder:
                if not shared:
                    shared = filedialog.askdirectory(parent=window.root, mustexist=False,
                        title="为没有保存位置的任务选择结果目录，已有设置保持不变")
                    if not shared or window.client is not client:
                        return
                folder, quota = shared, window.fields["local_quota_mb"].get()
            try:
                quota = int(quota)
                if quota < 1:
                    raise ValueError()
            except (ValueError, TypeError):
                self.note.configure(text="请检查本地限额。没有原目录时沿用「新建任务」中的限额。")
                return
            plan.append((job, folder, quota))
            paths[(folder, quota)] = paths.get((folder, quota), 0) + 1
        preview = [f"{n} 项 · 限额 {q} MB · {folder}" for (folder, q), n in paths.items()]
        targets = "\n".join(preview[:5])
        if len(preview) > 5:
            targets += f"\n另有 {len(preview)-5} 组原保存设置，可返回单选查看。"
        if not messagebox.askyesno("确认取回所选", f"按清理时间先后取回 {len(jobs)} 项，共 {total_size(jobs)}。\n\n"
                + targets + "\n\n每项另建任务子目录。已有目录、下载断点或登记记录时跳过。是否开始？",
                parent=window.root, default="no"):
            return
        if (window.client is not client or not self.online or self.running or "download" in window.busy
                or any(j["id"] not in self.jobs or not self.route(j["id"])[1] for j in jobs)):
            self.note.configure(text="待取回列表已变化，请刷新后重新选择。")
            return
        self.plan = deque(plan)
        self.count, self.successes, self.errors, self.warnings = len(plan), 0, [], 0
        self.running, self.stopping = True, False
        self.table.selection_set(())
        self.next_job()

    def stop_after(self):
        self.stopping = True
        self.note.configure(text="正在完成当前文件组。其余任务将保留在待取回列表。")
        self.selection()

    def next_job(self):
        window = self.window
        if not self.plan or self.stopping or not self.online:
            skipped = len(self.plan)
            self.plan.clear()
            self.running = False
            notice = f"已取回 {self.successes} 项    未取回 {len(self.errors)} 项    未开始 {skipped} 项"
            if self.warnings:
                notice += f"    其中 {self.warnings} 项请到本地结果库查看"
            if self.errors:
                notice += "    首项提示 " + self.errors[0]
            self.note.configure(text=notice)
            window.notice.set(notice)
            self.render()
            window.refresh_library()
            return
        data, folder, quota = self.plan.popleft()
        key = data["id"]
        job = window.client.job(key)
        progress = window.start_download(key)
        self.note.configure(text=f"正在取回 {self.count - len(self.plan)} / {self.count}    {data['name'][:45]}")

        def download():
            try:
                path = job.collect(folder, local_quota_mb=quota, progress=progress)
            except Problem as error:
                if error.code == "connection_unavailable":
                    return None, error_text(error)
                raise
            try:
                short = summary(path, data["software"], data["outputs"])
            except (Problem, OSError):
                short = ""
            return path, short

        def failed(reason):
            window.failed[key] = reason
            self.errors.append(key[:8] + " · " + reason)
            self.next_job()

        def done(result):
            path, short = result
            if path is None:
                self.offline()
                failed(short)
                return
            try:
                window.destinations.set(key, result=str(path.parent), quota=quota, delivered=True,
                                        summary=short, summary_verified=True, files=data["outputs"],
                                        delivery_state=data["state"], version=data["version"],
                                        model_backend=data.get("model_backend", data["software"]))
            except (OSError, Problem, ValueError):
                # Already acknowledged and indexed by the SDK. Do not invite a second transfer.
                self.warnings += 1
            self.successes += 1
            window.failed.pop(key, None)
            self.jobs.pop(key, None)
            self.next_job()

        window.background("download", download, done, failed)
        self.render()
