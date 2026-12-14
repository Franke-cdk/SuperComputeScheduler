"""Windows task centre, shared by the local lab and connected clients."""
from __future__ import annotations

import os
import queue
import threading
import tkinter as tk
import uuid
from collections import deque
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from .common import ACTIVE, ROOT, Problem, atomic_json, private_root, read_json
from .connector import Connector
from .collection_ui import CollectionTab
from .sharing_ui import SharingPanel
from .desktop import (Destinations, STATES, clock, display_order, error_text, estimate, explain,
                      queue_hint, state_text, submission, summary)
from .drafts import check_adapter, form_values, review
from .neural import MAX_EPOCHS
from . import preflight_ui
from .recovery_ui import RecoveryTab
from .library_ui import LibraryPanel, size_text
from .linked_ui import LinkPanel
from .surface import Rail, ResourceStrip, icon
from .sdk import Client


BG, WHITE, INK, MUTED = "#f1f5fa", "#ffffff", "#142d4d", "#58708a"
BLUE, TEAL = "#205fd2", "#047c70"
FONT = "Microsoft YaHei UI"
FILTERS = {"全部状态": None, "进行中": ACTIVE, "排队中": {"queued"}, "运行中": {"running"},
           "待取回": {"returning"}, "已完成": {"completed"},
           "需要检查": {"failed", "interrupted"}, "已结束": {"expired", "canceled"}}
DEFAULTS = dict(project_dir="", input_dir="", result_dir="", client="Example Client", project="Tutorial",
                name="示例任务", software="python-demo", version="demo-1", cpu="1", ram_mb="256", scratch_mb="64",
                estimated_seconds="10", local_quota_mb="4096", gpu="0", vram_mb="0", params="{}",
                toolboxes="", mode="batch")


def theme(root):
    icon(root)
    style = ttk.Style(root)
    if style.theme_use() != "clam":
        style.theme_use("clam")
    font = (FONT, 10)
    style.configure(".", font=font, foreground=INK, background=BG)
    style.configure("TButton", padding=(10, 6), borderwidth=1, background=WHITE, bordercolor="#d7e2ef",
                    lightcolor=WHITE, darkcolor=WHITE, relief="flat", focuscolor="#739bec")
    style.configure("Compact.TButton", padding=(7, 6),width=-5,background="#edf3fa",
                    bordercolor="#edf3fa",lightcolor="#edf3fa",darkcolor="#edf3fa")
    style.map("TButton", background=[("active", "#e2efff")])
    style.configure("Action.TButton", background=BLUE, foreground=WHITE, borderwidth=0, padding=(14, 7))
    style.map("Action.TButton", background=[("disabled", "#cbd5e1"), ("active", "#0e4996")],
              foreground=[("disabled", "#516479"), ("!disabled", WHITE)])
    style.configure("TEntry", padding=5, fieldbackground=WHITE,bordercolor="#d7e3f0",
                    lightcolor=WHITE,darkcolor=WHITE)
    style.map("TEntry",bordercolor=[("focus",BLUE)])
    style.configure("TCombobox", padding=4)
    style.map("TCombobox", fieldbackground=[("readonly", WHITE)], foreground=[("readonly", INK)])
    style.configure("TNotebook", background=BG, borderwidth=0, tabmargins=0)
    style.layout("Workspace.TNotebook.Tab", [])
    style.configure("Workspace.TNotebook",background=BG,borderwidth=0,tabmargins=0,
                    bordercolor=BG,lightcolor=BG,darkcolor=BG)
    style.layout("Vertical.TScrollbar",[("Vertical.Scrollbar.trough",{"sticky":"nswe","children":[
        ("Vertical.Scrollbar.thumb",{"expand":True,"sticky":"nswe"})]})])
    style.configure("Vertical.TScrollbar",width=8,arrowsize=8,borderwidth=0,
                    bordercolor="#eff4fa",troughcolor="#f7faff",background="#d3e0ed",
                    lightcolor="#d3e0ed",darkcolor="#d3e0ed",relief="flat")
    style.map("Vertical.TScrollbar",background=[("disabled","#f7faff"),("active","#99b1d1")])
    style.configure("TNotebook.Tab", padding=(18, 6), background=BG, foreground=MUTED)
    style.map("TNotebook.Tab", background=[("selected", WHITE)], foreground=[("selected", BLUE)])
    style.configure("Card.TFrame", background=WHITE)
    style.configure("Card.TLabel", background=WHITE, font=font)
    style.configure("Title.TLabel", background=WHITE, font=(FONT, 12, "bold"))
    style.configure("Treeview", rowheight=34, fieldbackground=WHITE, background=WHITE, borderwidth=0,
                    relief="flat",bordercolor=WHITE,lightcolor=WHITE,darkcolor=WHITE)
    style.configure("Treeview.Heading", padding=(7,6), background="#edf3fa", foreground=MUTED,
                    relief="flat",borderwidth=0,font=(FONT,9,"bold"))
    style.map("Treeview", background=[("selected", "#d9ebff")], foreground=[("selected", "#123f76")])
    style.configure("Horizontal.TProgressbar", background=TEAL, troughcolor="#e3ecf1", borderwidth=0,
                    lightcolor=TEAL, darkcolor=TEAL)


class Window:
    def __init__(self, root, *, settings=None, client=None, presets=None):
        self.root, self.client, self.connector = root, None, None
        self.presets = presets or {}
        self.jobs, self.catalog, self.viewers = {}, [], {}
        self.messages = queue.Queue()
        self.downloading = self.transfer = None
        self.transfer_events = deque(maxlen=1)
        self.busy = set()
        self.failed = {}
        self.destinations = None
        self.draft = None
        self.follow = self.open_when_ready = None
        self.closed = False
        self.settings = Path(settings) if settings else private_root() / "desktop.json"
        self.fields = {k: tk.StringVar(root, value=v) for k, v in DEFAULTS.items()}
        self.auto = tk.BooleanVar(root, value=bool(presets))
        self.connection = tk.StringVar(root, value="选择连接文件开始")
        self.notice = tk.StringVar(root, value="在左侧切换项目、任务和本地结果。")
        self.metrics, self.details = tk.StringVar(root), tk.StringVar(root)
        self.mine = tk.BooleanVar(root, value=True)
        self.filter = tk.StringVar(root, value="全部状态")
        self.search, self.total = tk.StringVar(root), tk.StringVar(root)
        if self.settings.exists():
            try:
                saved = read_json(self.settings)
                for name in self.fields:
                    if isinstance(saved.get(name), str):
                        self.fields[name].set(saved[name])
                self.auto.set(saved.get("auto") is True)
            except (OSError, ValueError, AttributeError):
                self.notice.set("无法读取本机偏好，已使用默认值。")
        root.title("SuperComputeScheduler  ·  计算工作台")
        root.geometry(f"{min(1310, max(990, root.winfo_screenwidth()-80))}x{min(860, max(640, root.winfo_screenheight()-90))}")
        root.minsize(980, 640)
        theme(root)
        self.rail = Rail(root)
        self.header()
        self.tabs = ttk.Notebook(self.rail.body,style="Workspace.TNotebook")
        self.tabs.pack(fill="both", expand=True, padx=16, pady=(8, 0))
        self.home = ttk.Frame(self.tabs, style="Card.TFrame", padding=(14, 8))
        self.form = ttk.Frame(self.tabs, style="Card.TFrame", padding=(16, 10))
        self.linked = LinkPanel(self)
        self.tabs.add(self.linked, text="链接文件夹")
        self.tabs.add(self.home, text="任务中心")
        self.tabs.add(self.form, text="新建任务")
        self.dashboard()
        self.build_form()
        self.recovery = RecoveryTab(self)
        self.library = LibraryPanel(self.tabs, locate=self.locate_result)
        self.tabs.add(self.library, text="本地结果库")
        self.collection = CollectionTab(self)
        self.sharing = SharingPanel(self)
        self.tabs.bind("<<NotebookTabChanged>>", self.refresh_library)
        self.rail.attach(self.tabs)
        ttk.Label(self.rail.body, textvariable=self.notice, wraplength=830, foreground="#315678",
                  font=(FONT,9)).pack(anchor="w", padx=18, pady=7)
        self.filter.trace_add("write", self.refresh_list)
        self.mine.trace_add("write", self.refresh_list)
        self.search.trace_add("write", self.refresh_list)
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.timer = root.after(80, self.pump)
        if client:
            self.connect(client)
        self.selected_detail()

    def header(self):
        bar = tk.Frame(self.rail.body, bg=BG, padx=17, pady=12)
        bar.pack(fill="x")
        tk.Label(bar, textvariable=self.rail.title,font=(FONT,16,"bold"),bg=BG,fg=INK).pack(side="left")
        for name, fn in (("使用指南", self.help), ("刷新", self.refresh)):
            ttk.Button(bar, text=name, command=fn).pack(side="right", padx=(7, 0))
        if not self.presets:
            ttk.Button(bar, text="连接服务", command=self.connect_file).pack(side="right")
        self.badge = tk.Label(bar,textvariable=self.connection,bg="#e2ebf7",fg="#326094",
                              padx=10,pady=4,font=(FONT,9))
        self.badge.pack(side="left",padx=14)
        self.strip = ResourceStrip(self.rail.body)
        self.bars = self.strip.bars
        self.metrics.set("连接后显示服务器负载、许可与队列。")
        ttk.Label(self.rail.body,textvariable=self.metrics,foreground=MUTED,
                  font=(FONT,9),wraplength=835).pack(anchor="w",padx=20,pady=(2,0))

    def dashboard(self):
        home = self.home
        home.columnconfigure(0, weight=1)
        home.rowconfigure(2, weight=1)
        top = ttk.Frame(home, style="Card.TFrame")
        top.grid(row=0, column=0, sticky="ew", pady=(2, 8))
        ttk.Button(top, text="＋ 新建任务", style="Action.TButton", command=lambda: self.tabs.select(self.form)).pack(side="left")
        self.quick_buttons = []
        if self.presets:
            self.local_model = ttk.Button(top, text="本地建模", command=self.linked.demo)
            self.local_model.pack(side="left", padx=6)
            for label, caption in (("Python 计算", "运行 Python"), ("神经网络", "训练 XOR"), ("交互模型", "远程编辑")):
                button = ttk.Button(top, text=caption, command=lambda key=label: self.quick(key))
                button.pack(side="left", padx=3)
                self.quick_buttons.append(button)
            ttk.Label(top, text="仿真优先使用本地建模", style="Card.TLabel", foreground=TEAL).pack(side="right")
        else:
            ttk.Label(top, text="连接后选择项目和输入文件夹，即可提交任务。", style="Card.TLabel").pack(side="left", padx=15)
        line = ttk.Frame(home, style="Card.TFrame")
        line.grid(row=1, column=0, sticky="ew", pady=(0, 7))
        ttk.Label(line, textvariable=self.total, style="Card.TLabel", foreground=TEAL).pack(side="left")
        ttk.Button(line, text="清空筛选", command=self.clear_filter).pack(side="right")
        ttk.Entry(line, textvariable=self.search, width=17).pack(side="right", padx=6)
        ttk.Label(line, text="搜索", style="Card.TLabel").pack(side="right")
        ttk.Combobox(line, state="readonly", values=list(FILTERS), textvariable=self.filter, width=9).pack(side="right", padx=10)
        tk.Checkbutton(line, text="只看我的", variable=self.mine, font=(FONT, 10), bg=WHITE, activebackground=WHITE).pack(side="right")
        box = ttk.Frame(home, style="Card.TFrame")
        box.grid(row=2, column=0, sticky="nsew")
        box.columnconfigure(0, weight=1)
        box.rowconfigure(0, weight=1)
        columns = ("name", "project", "software", "status", "action", "state", "created")
        self.table = ttk.Treeview(box, columns=columns, displaycolumns=tuple(k for k in columns if k != "state"),
                                  height=5, show="headings", selectmode="browse")
        for key, name, width in zip(columns, ("任务", "项目", "软件", "状态 / 顺位", "进度与提示", "API", "提交时间"),
                                    (160, 106, 118, 94, 235, 60, 102)):
            self.table.heading(key, text=name, anchor="w")
            self.table.column(key, width=width, minwidth=55, anchor="w")
        self.table.tag_configure("odd", background="#f6f9fc")
        for state, color in (("running", BLUE), ("queued", "#956215"), ("returning", TEAL),
                             ("failed", "#b12b3b"), ("interrupted", "#b12b3b"), ("expired", MUTED)):
            self.table.tag_configure(state, foreground=color)
        self.table.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(box, command=self.table.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        self.table.configure(yscrollcommand=scroll.set)
        self.table.bind("<<TreeviewSelect>>", self.selected_detail)
        self.table.bind("<Double-1>", lambda e: self.primary.invoke() if self.table.identify_row(e.y) else None)
        self.table.bind("<Return>", lambda e: self.primary.invoke())
        self.empty = ttk.Label(box, style="Card.TLabel", foreground=MUTED)
        self.detail_title = ttk.Label(home, style="Title.TLabel")
        self.detail_title.grid(row=3, column=0, sticky="w", pady=(9, 1))
        ttk.Label(home, textvariable=self.details, style="Card.TLabel", foreground=MUTED,
                  wraplength=850, font=(FONT, 9)).grid(row=4, column=0, sticky="w")
        controls = ttk.Frame(home, style="Card.TFrame")
        controls.grid(row=5, column=0, sticky="ew", pady=(7, 2))
        self.primary = ttk.Button(controls, style="Action.TButton", command=lambda: self.primary_action())
        self.open_result = ttk.Button(controls, text="打开结果目录", command=self.open_folder)
        self.edit_again = ttk.Button(controls, text="继续编辑…", command=self.continue_task)
        self.save_as = ttk.Button(controls, text="另存结果…", command=lambda: self.retrieve(choose=True))
        self.copy = ttk.Button(controls, text="复制任务 ID", command=self.copy_id)
        self.reuse = ttk.Button(controls, text="复用设置", command=self.load_draft)
        self.cancel_button = ttk.Button(controls, text="取消任务", command=self.cancel)
        for button in (self.reuse, self.edit_again, self.open_result, self.save_as, self.copy, self.cancel_button):
            button.configure(style="Compact.TButton")
        for control in (self.primary, self.reuse, self.edit_again, self.open_result, self.save_as, self.copy):
            control.pack(side="left", padx=(0, 7))
        self.cancel_button.pack(side="right")

    def build_form(self):
        self.form_pages = form = ttk.Notebook(self.form)
        form.pack(fill="both", expand=True)
        basic, advanced = (ttk.Frame(form, padding=10) for _ in range(2))
        form.add(basic, text="项目与输入")
        form.add(advanced, text="资源与参数")
        basic.columnconfigure(1, weight=1)
        top = ttk.Frame(basic)
        top.grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 6))
        if self.presets:
            ttk.Label(top, text="填入示例").pack(side="left")
            for label, preset in self.presets.items():
                ttk.Button(top, text=label, command=lambda p=preset: self.apply_preset(preset=p)).pack(side="left", padx=5)
        else:
            ttk.Label(top, text="输入文件夹中的全部文件将传至任务暂存，请只放本次需要的输入。").pack(side="left")
        for row, (key, label) in enumerate((("project_dir", "项目目录"), ("input_dir", "输入目录"), ("result_dir", "结果目录")), 1):
            ttk.Label(basic, text=label).grid(row=row, column=0, sticky="w")
            ttk.Entry(basic, textvariable=self.fields[key]).grid(row=row, column=1, sticky="ew", padx=8, pady=2)
            ttk.Button(basic, text="浏览…", command=lambda k=key: self.folder(k)).grid(row=row, column=2)
        group = ttk.Frame(basic)
        group.grid(row=4, column=0, columnspan=3, sticky="ew", pady=6)
        self.entry_grid(group, (("name", "任务名称"), ("project", "项目"), ("client", "客户"),
                                ("software", "软件"), ("version", "版本"), ("mode", "模式")))
        ttk.Label(basic, text="batch 为批处理，interactive 可操作真实窗口。可先检查资源，提交时才上传整个输入目录。", foreground=MUTED).grid(
            row=5, column=0, columnspan=3, sticky="w")
        self.entry_grid(advanced, (("cpu", "CPU 份额"), ("ram_mb", "内存 MB"), ("scratch_mb", "暂存 MB"),
                                   ("estimated_seconds", "估时 · 秒"), ("local_quota_mb", "本地限额 MB"), ("toolboxes", "工具箱 · 逗号分隔")))
        ttk.Label(advanced, text="任务参数 JSON").grid(row=2, column=0, sticky="w", pady=10)
        ttk.Entry(advanced, textvariable=self.fields["params"]).grid(row=2, column=1, columnspan=5, sticky="ew")
        ttk.Label(advanced, text="神经网络示例可填写 " + '{"epochs": 2000}' +
                  "。本版本只调度 CPU，GPU 和显存保持为 0。\n暂存至少为输入总量的两倍。编辑转求解时，需要同时容纳模型版本和新任务。",
                  justify="left", wraplength=780, foreground=MUTED).grid(row=3, column=0, columnspan=6, sticky="w", pady=8)
        controls = ttk.Frame(self.form, style="Card.TFrame")
        controls.pack(fill="x", pady=(8, 0))
        self.submit_button = ttk.Button(controls, text="提交任务", style="Action.TButton", command=self.submit)
        self.submit_button.pack(side="right")
        self.precheck = ttk.Button(controls, text="提交前检查", command=self.preflight, state="disabled")
        self.precheck.pack(side="right", padx=(6, 8))
        tk.Checkbutton(controls, text="计算结束后自动取回并校验结果", variable=self.auto, font=(FONT, 10),
                       bg=WHITE, activebackground=WHITE).pack(side="left")
        self.restore = ttk.Button(controls, text="撤销复用", command=self.restore_form)
        self.draft_label = ttk.Label(controls, style="Card.TLabel", foreground=TEAL)

    def entry_grid(self, frame, entries):
        for i, (key, title) in enumerate(entries):
            r, c = i // 3, (i % 3) * 2
            frame.columnconfigure(c+1, weight=1)
            ttk.Label(frame, text=title).grid(row=r, column=c, sticky="w", padx=(0, 5))
            if key in ("mode", "software", "version"):
                field = ttk.Combobox(frame, textvariable=self.fields[key], state="readonly", width=14)
                if key == "software":
                    self.software_widget = field
                    field.bind("<<ComboboxSelected>>", self.choose_software)
                elif key == "mode":
                    self.mode_widget = field
                else:
                    field.configure(state="disabled")
            else:
                field = ttk.Entry(frame, textvariable=self.fields[key], width=13)
            field.grid(row=r, column=c+1, sticky="ew", pady=5, padx=(0, 10))

    def folder(self, name):
        chosen = filedialog.askdirectory(parent=self.root, mustexist=name != "result_dir")
        if chosen:
            self.fields[name].set(chosen)
            if name == "project_dir":
                for key, suffix in (("input_dir", "input"), ("result_dir", "result")):
                    if self.draft and key == "input_dir":
                        continue
                    self.fields[key].set(str(Path(chosen) / suffix))

    def choose_software(self, event=None):
        adapter = next((a for a in self.catalog if a["id"] == self.fields["software"].get()), None)
        if adapter:
            modes = [] if adapter.get("interactive_only") else ["batch"]
            if adapter["interactive"]:
                modes.append("interactive")
            self.mode_widget.configure(values=modes)
            self.fields["version"].set(adapter["version"])
            if event or self.fields["mode"].get() not in modes:
                self.fields["mode"].set(modes[0])

    def help(self):
        file = ROOT / "docs" / "local-lab.html"
        if file.exists() and os.name == "nt":
            os.startfile(file)
        else:
            messagebox.showinfo("使用指南", "在新建任务页选择三个目录和软件，提交后在任务中心查看。"
                                "\n选中正在运行的交互任务打开窗口。批处理结束后取回结果。", parent=self.root)

    def apply_preset(self, preset):
        self.restore_form()
        for key, value in preset.items():
            if key in self.fields:
                self.fields[key].set(str(value))
        self.choose_software()
        self.notice.set("已填入示例，可调整参数后提交。")

    def form_snapshot(self):
        return {**{k: v.get() for k, v in self.fields.items()}, "auto": self.auto.get()}

    def persist(self):
        # A copied job can include private arguments. Preserve the prior form until the draft is closed.
        atomic_json(self.settings, self.draft["previous"] if self.draft else self.form_snapshot())

    def restore_form(self):
        if not self.draft:
            return
        previous = self.draft["previous"]
        self.draft = None
        for key, field in self.fields.items():
            field.set(previous[key])
        self.auto.set(previous["auto"])
        self.choose_software()
        self.restore.pack_forget()
        self.draft_label.pack_forget()
        self.submit_button.configure(text="提交任务")
        self.notice.set("已还原复用前的表单。")

    def load_draft(self):
        data = self.selected()
        client = self.client
        if not data or not client or not data.get("mine") or "submit" in self.busy:
            return
        if self.draft:
            self.tabs.select(self.form)
            self.notice.set("已有复用草稿。请先完成提交，或点「撤销复用」后选择另一项。")
            return
        identifier = data["id"]
        self.notice.set("正在核对本机提交记录、任务归属与软件版本…")

        def loaded(draft):
            saved = self.destinations.items.get(identifier, {})
            values = form_values(draft, saved, self.catalog)
            self.draft = {"previous": self.form_snapshot(), "inputs": draft["expected_inputs"], "id": identifier}
            for key, field in self.fields.items():
                field.set(values[key])
            self.auto.set(saved.get("auto") is True)
            self.choose_software()
            self.form_pages.select(0)
            self.tabs.select(self.form)
            self.submit_button.configure(text="核对并提交…")
            self.restore.pack(side="right", padx=8)
            self.draft_label.configure(text="复用中 · " + identifier[:8])
            self.draft_label.pack(side="left", padx=10)
            self.notice.set("已填入设置，尚未提交。请确认本机目录和参数。提交前会检查输入变化。")

        self.background("submit", client.job(identifier).draft, loaded)

    def refresh(self):
        if self.connector:
            self.connector.wake.set()

    def refresh_library(self, *_):
        self.sharing.refresh()
        if self.tabs.select() == str(self.library):
            self.library.refresh()

    def locate_result(self, identifier):
        if not self.jobs.get(identifier, {}).get("mine"):
            return False
        self.tabs.select(self.home)
        self.follow = identifier
        self.clear_filter()
        self.refresh_list()
        return True

    def locate_download(self, identifier):
        entry = "download-" + identifier
        if not self.recovery.table.exists(entry):
            return False
        self.recovery.table.selection_set(entry)
        self.recovery.table.see(entry)
        self.tabs.select(self.recovery.panel)
        return True

    def connect_file(self):
        if self.sharing.service and self.sharing.service.thread.is_alive():
            self.notice.set("请先在「互助」暂停接单，等已接任务结束后再切换。")
            return
        if self.collection.running:
            self.notice.set("请先等取回结束，或在「待取回」点「本项结束后停止」。")
            return
        path = filedialog.askopenfilename(parent=self.root, title="选择用户连接文件", filetypes=[("JSON", "*.json")])
        if path:
            try:
                self.connect(Client.from_file(path))
            except (Problem, OSError, ValueError, KeyError, TypeError):
                self.notice.set(explain("invalid_connection"))

    def connect(self, client):
        destinations = Destinations(client)
        self.restore_form()
        if self.connector:
            self.connector.close()
        self.client, self.destinations = client, destinations
        self.strip.clear()
        self.badge.configure(bg="#e2ebf7",fg="#326094")
        self.metrics.set("正在读取服务器资源…")
        self.jobs, self.catalog, self.busy, self.failed = {}, [], set(), {}
        self.downloading = self.transfer = None
        self.transfer_events = deque(maxlen=1)
        self.linked.reset()
        self.recovery.running = None
        self.recovery.render([])
        self.collection.reset()
        self.sharing.reset()
        self.library.bind_client(client)
        self.refresh_library()
        self.follow = self.open_when_ready = None
        self.refresh_list()
        self.connection.set("连接中…")
        # Event threads can outlive the window while an HTTP read completes.
        # Do not keep Tk widgets alive through their callback.
        inbox = self.messages
        self.connector = Connector(client, lambda msg: inbox.put((client, *msg))).start()

    def background(self, key, action, done, failed=None):
        if not self.client or key in self.busy:
            return
        client = self.client
        self.busy.add(key)
        self.update_buttons()

        def run():
            try:
                value = action()
                event = (key, done, value)
            except Exception as error:
                event = (key, failed or self.notice.set, error_text(error))
            self.messages.put((client, "done", event))
        threading.Thread(target=run, daemon=True).start()

    def update_buttons(self):
        self.collection.selection()
        self.linked.refresh()
        blocked = not self.catalog or "submit" in self.busy
        if self.presets:
            self.local_model.state(["disabled" if blocked else "!disabled"])
        for b in [self.submit_button, self.precheck, *self.quick_buttons]:
            b.state(["disabled" if blocked else "!disabled"])
        self.selected_detail()

    def quick(self, key):
        values = {**DEFAULTS, **{k: str(v) for k, v in self.presets[key].items()}}
        self.launch(values, auto=True, show=values["mode"] == "interactive")

    def preflight(self):
        if not self.client or not self.catalog or "submit" in self.busy:
            return
        client, values, draft = self.client, self.form_snapshot(), self.draft
        self.notice.set("正在统计本地目录并核对服务端预算，尚未提交…")

        def current():
            if self.client is client and self.draft is draft and self.form_snapshot() == values:
                return True
            self.notice.set("连接或表单已变化，请重新检查。")
            return False

        def fill(minimum):
            if current():
                self.fields["scratch_mb"].set(str(minimum))
                self.form_pages.select(1)
                self.notice.set("已填入最低暂存，尚未提交。请为运行和输出预留余量，再点「提交前检查」。")

        def checked(report):
            if current():
                title = preflight_ui.STATES[report["state"]][0]
                self.notice.set(f"提交前检查 · {title}。尚未提交。")
                preflight_ui.show_report(self.root, report, fill)

        self.background("submit", lambda: preflight_ui.inspect_form(client, values), checked)

    def submit(self):
        draft, client = self.draft, self.client
        values = self.form_snapshot()
        if not draft:
            self.launch(values, auto=values["auto"], show=False)
            return
        try:
            check_adapter(values, self.catalog)
            source, spec, target = submission(values)
        except (ValueError, OSError, Problem) as error:
            self.notice.set(error_text(error))
            return
        self.notice.set("正在核对当前输入目录和原提交清单…")

        def current():
            return self.client is client and self.draft is draft and self.form_snapshot() == values

        def checked(result):
            inputs, text = result
            if not current():
                self.notice.set("表单已变化，尚未提交。请再次核对。")
                return
            if not messagebox.askyesno("核对新任务", text, parent=self.root, default="no"):
                self.notice.set("尚未提交，可以继续修改复用草稿。")
                return
            if current():
                check_adapter(values, self.catalog)
                self.launch(values, auto=values["auto"], show=False, expected_inputs=inputs)

        self.background("submit", lambda: review(source, spec, target, draft["inputs"], auto=values["auto"]), checked)

    def launch(self, values, *, auto, show, expected_inputs=None):
        if not self.client or "submit" in self.busy:
            return
        client = self.client
        draft = self.draft if expected_inputs is not None else None
        try:
            source, spec, target = submission(values)
            self.persist()
            identifier = str(uuid.uuid4())
            self.destinations.set(identifier, **target, auto=auto)
        except (ValueError, OSError, Problem) as error:
            self.notice.set(error_text(error))
            return
        self.notice.set("正在核验并上传输入…")

        def send():
            try:
                return client.submit(source, job_id=identifier, expected_inputs=expected_inputs, **spec)
            except Problem as error:
                if expected_inputs is not None and error.code == "draft_inputs_changed":
                    return None
                raise

        def submitted(job):
            if job is None:
                self.destinations.discard_attempt(identifier)
                self.notice.set(error_text(Problem("draft_inputs_changed")))
                return
            if draft and self.draft is draft and self.form_snapshot() == values:
                self.restore_form()
            self.track(job.id, show)

        self.background("submit", send, submitted)

    def track(self, identifier, show=False):
        self.follow = identifier
        self.open_when_ready = identifier if show else None
        self.tabs.select(self.home)
        self.clear_filter()
        self.notice.set("已提交，正在跟踪新任务。" + (" 获得资源后将自动打开实时画面。" if show else ""))
        self.refresh_list()
        self.refresh()

    def selected(self):
        items = self.table.selection()
        return self.jobs.get(items[0]) if items else None

    def copy_id(self):
        if job := self.selected():
            self.root.clipboard_clear()
            self.root.clipboard_append(job["id"])
            self.notice.set("任务 ID 已复制。")

    def resume(self):
        data = self.selected()
        if data:
            if data.get("source_revision"):
                self.tabs.select(self.recovery.panel)
                key = "solve-" + data["id"]
                if self.recovery.table.exists(key):
                    self.recovery.table.selection_set(key)
                self.notice.set("请核对「排队求解」请求，使用原请求编号恢复。")
                return
            client = self.client
            self.background("resume:" + data["id"], lambda: client.resume(data["id"]), lambda job: self.track(job.id))

    def cancel(self):
        data = self.selected()
        if not data or data["state"] not in ACTIVE:
            return
        if not messagebox.askyesno("取消任务", f"确定要取消「{data['name']}」吗？\n运行中的进程会停止，未保存的编辑将丢失。",
                                   default="no", parent=self.root):
            return
        job = self.client.job(data["id"])
        self.background("cancel:" + job.id, job.cancel, lambda result: self.notice.set("任务状态 · " + STATES[result["state"]]))

    def start_download(self, identifier):
        # A worker retains only its own one-slot inbox, even after an account switch.
        self.downloading = identifier
        self.transfer = None
        self.transfer_events = deque(maxlen=1)
        return self.transfer_events.append

    def download_hint(self, identifier, *, brief=False):
        if "download" not in self.busy or self.downloading != identifier:
            return None
        p = self.transfer
        if not p:
            return "正在取回"
        phase = {"checking": "检查本地文件", "receiving": "回传中", "retrying": "等待重试",
                 "verifying": "核验 SHA-256", "verified": "文件已核验", "confirming": "等待服务确认",
                 "complete": "已确认"}[p["phase"]]
        percent = f" {p['ready_bytes'] * 100 // p['total_bytes']}%" if p["total_bytes"] else ""
        if brief:
            return phase + percent
        return (f"{phase}{percent}   {size_text(p['ready_bytes'])} / {size_text(p['total_bytes'])}"
                f"   已核验 {p['verified_files']}/{p['total_files']} 个文件"
                f"   本次接收 {size_text(p['transferred_bytes'])}")

    def show_transfer(self):
        if "download" not in self.busy or not self.transfer_events:
            return
        event = self.transfer_events.pop()
        key = self.downloading
        if event["job_id"] != key:
            return
        self.transfer = event
        if self.table.exists(key):
            self.table.set(key, "action", self.download_hint(key))
            if key in self.table.selection():
                self.selected_detail()
        if self.collection.table.exists(key):
            self.collection.table.set(key, "state", self.download_hint(key, brief=True))
        if self.linked.identifier == key:
            self.linked.refresh()
        if self.recovery.running == key:
            self.recovery.detail()

    def retrieve(self, data=None, *, choose=False):
        data = data or self.selected()
        if not data or "download" in self.busy:
            return
        job = self.client.job(data["id"])
        dst = self.destinations
        saved = dst.items.get(job.id, {})
        folder = saved.get("result")
        quota = saved.get("quota")
        if choose or not folder:
            folder = filedialog.askdirectory(parent=self.root, title="选择保存位置，将自动创建任务子目录", mustexist=False)
            if not folder:
                return
            try:
                quota = int(self.fields["local_quota_mb"].get())
            except ValueError:
                self.notice.set(explain("invalid_form"))
                return
        progress = self.start_download(job.id)
        self.notice.set("正在取回并逐文件校验 · " + data["name"])

        def download():
            target = job.results(folder, local_quota_mb=quota, progress=progress)
            return target, summary(target, data["software"], data["outputs"])

        def done(result):
            target, short = result
            dst.set(job.id, result=str(target.parent), quota=quota, delivered=True, summary=short,
                    summary_verified=True, files=data["outputs"], delivery_state=data["state"],
                    model_backend=data.get("model_backend", data["software"]), version=data["version"])
            self.failed.pop(job.id, None)
            self.refresh_library()
            self.notice.set("结果已校验并保存到本机。  " + short)

        def failed(reason):
            self.failed[job.id] = reason
            self.notice.set(reason)
        self.background("download", download, done, failed)

    def open_folder(self):
        data = self.selected()
        if not data:
            return
        try:
            path = self.destinations.folder(data["id"])
            if path and path.is_dir() and os.name == "nt":
                os.startfile(path)
            else:
                self.notice.set("本地目录不存在。若服务器仍有文件，可点“另存结果”重新取回。")
        except (Problem, OSError) as error:
            self.notice.set(error_text(error))

    def open_ui(self, data=None):
        data = data or self.selected()
        if not data:
            return
        client = self.client
        job = client.job(data["id"])
        self.open_when_ready = None
        old = self.viewers.get(job.id)
        if old and old.top.winfo_exists():
            old.top.deiconify()
            old.top.lift()
            return
        saved = self.destinations.items.get(job.id)
        if not saved:
            path = filedialog.askdirectory(parent=self.root, title="选择本地项目以保存模型版本")
            if not path:
                return
            saved = dict(project=path, result=str(Path(path) / "result"), quota=4096, auto=False)
            self.destinations.set(job.id, **saved)
        self.notice.set("正在连接任务的真实窗口…")

        def show(descriptor):
            from .viewer import SessionViewer
            self.viewers[job.id] = SessionViewer(self.root, job, descriptor, Path(saved["project"]) / "models",
                notify=lambda text: self.messages.put((client, "notice", text)),
                queued=lambda child: self.messages.put((client, "solve", (job.id, child))),
                quota=saved["quota"])
            self.notice.set("会话已连接。关闭画面后仍占用资源，结束编辑可保存并排队或取消任务。")
        self.background("viewer:" + job.id, job.wait_ui, show)

    def continue_task(self):
        data = self.selected()
        if not data or not data.get("mine") or "submit" in self.busy:
            return
        if data["software"] != "neural-demo":
            self.choose_revision()
            return
        if not data.get("training_checkpoint") or data["training_checkpoint"]["epoch"] >= MAX_EPOCHS:
            return
        from .training_ui import choose_epochs
        client = self.client
        saved = self.destinations.items.get(data["id"], {})
        try:
            folder = self.destinations.folder(data["id"])
        except (OSError, Problem) as error:
            self.notice.set(error_text(error))
            return
        if not folder:
            self.notice.set("请先取回包含检查点的结果。")
            return

        def start(count, directory):
            if self.client is not client or "submit" in self.busy:
                return
            identifier = str(uuid.uuid4())
            try:
                self.destinations.set(identifier, result=saved["result"], quota=saved["quota"],
                                      project=saved.get("project", ""), auto=saved.get("auto", False))
            except (OSError, Problem) as error:
                self.notice.set(error_text(error))
                return
            self.notice.set("正在核对本地检查点和原数据，校验通过后提交续训…")
            self.background("submit", lambda: client.job(data["id"]).continue_training(
                folder, additional_epochs=count, dataset_dir=directory, job_id=identifier),
                lambda job: self.track(job.id))

        choose_epochs(self.root, data, start)

    def choose_revision(self):
        data = self.selected()
        if not data or not data.get("mine") or "submit" in self.busy:
            return
        source = data.get("source_revision")
        editor = self.jobs.get(source["session_id"]) if source else data
        if not editor or not editor.get("mine"):
            self.notice.set(explain("revision_not_found"))
            return
        revisions = [r for r in editor.get("revisions", {}).values()
                     if r["local_synced"] and (not source or r["id"] == source["revision_id"])]
        if not revisions:
            self.notice.set(explain("revision_not_synced_to_client"))
            return
        from .versions import choose
        client = self.client
        def start(revision):
            if client is not self.client or "submit" in self.busy:
                return
            identifier = str(uuid.uuid4())
            origin = editor["id"]
            if not self.destinations.items.get(origin, {}).get("project"):
                path = filedialog.askdirectory(parent=self.root, title="选择新模型和结果的本地保存项目")
                if not path:
                    return
                self.destinations.set(origin, project=path, result=str(Path(path) / "result"), quota=4096, auto=False)
            self.destinations.inherit(identifier, origin)
            self.notice.set("正在校验原模型版本，将按原软件和资源申请新的编辑会话…")
            self.background("submit", lambda: client.job(data["id"]).reopen_model(revision, job_id=identifier),
                            lambda job: self.track(job.id, show=True))
        choose(self.root, editor, revisions, bool(source), start)

    def clear_filter(self):
        self.filter.set("全部状态")
        self.search.set("")

    def hint(self, job):
        key = job["id"]
        if job["state"] == "queued":
            return queue_hint(job)
        if progress := self.download_hint(key):
            return progress
        if key in self.failed:
            return self.failed[key]
        if job.get("mine") and job["state"] == "returning" and "download-" + key in self.recovery.items:
            return "文件已登记，请恢复确认" if key in self.collection.received else "请在断线恢复中继续取回"
        record = self.destinations.items.get(key, {}) if self.destinations else {}
        if record.get("delivered"):
            short = "取回时 " + record["summary"] if record.get("summary_verified") and record.get("summary") else ""
            if info := job.get("training_checkpoint"):
                epoch = info["epoch"]
                action = "可继续训练" if epoch < MAX_EPOCHS else "已达示例轮次上限"
                return f"检查点 {epoch} 轮    {short}    {action}"
            if job["software"] == "neural-demo":
                return (short or "已取回本地") + "    没有可复用的检查点记录"
            return short or "已取回本地"
        if info := job.get("training_checkpoint"):
            if job["state"] == "expired":
                return "暂存已清理，此设备没有取回记录"
            if info["epoch"] < MAX_EPOCHS:
                tip = explain(job.get("reason"))
                if not tip and record.get("auto") and job["state"] in {"returning", "completed"}:
                    tip = "等待自动取回"
                return (tip + "    " if tip else "") + f"检查点 {info['epoch']} 轮，取回后可继续训练"
        if job.get("reason"):
            return explain(job["reason"])
        progress = job.get("progress")
        if progress:
            parts = []
            if "epoch" in progress:
                parts.append(f"轮次 {progress['epoch']}/{progress.get('epochs', '—')}")
            if "loss" in progress:
                parts.append(f"损失 {progress['loss']:.5g}")
            if "accuracy" in progress:
                parts.append(f"准确率 {progress['accuracy']:.1%}")
            if parts:
                return "  ".join(parts)
        if job["state"] == "running":
            return "可打开实时画面" if job["mode"] == "interactive" else "计算中"
        if job["state"] == "returning":
            return "等待自动取回" if record.get("auto") else "请选择取回结果"
        return ""

    def selected_detail(self, *_):
        job = self.selected()
        training = bool(job and job["software"] == "neural-demo")
        self.edit_again.configure(text="继续训练…" if training else "继续编辑…")
        self.primary_action = lambda: None
        self.primary.configure(text="选择任务")
        controls = (self.primary, self.reuse, self.edit_again, self.cancel_button, self.open_result, self.save_as, self.copy)
        for button in controls:
            button.state(["disabled"])
        if not job:
            self.detail_title.configure(text="选择一项任务查看详情")
            self.details.set("可按任务、客户、项目、软件或 ID 搜索。仅显示有权查看的任务信息。")
            return
        key, state = job["id"], job["state"]
        req = job["resources"]
        source = job.get("reopened_from") or job.get("source_revision")
        version = f"    ·    模型版本 {source['revision_id'][:8]}" if source else ""
        if prior := job.get("continued_from"):
            version = f"    ·    续训 {prior['epoch']} → {prior['target_epoch']} 轮"
        self.detail_title.configure(text=f"{job['name'][:28]}    ·    {state_text(job)}    ·    {key[:8]}" + version)
        licenses = "、".join(f"{k} × {v}" for k, v in job["licenses"].items()) or "无"
        labels = f"{job['client'][:15]} / {job['project'][:18]}" if job.get("mine") else "其他用户"
        hint = self.hint(job)[:100]
        if state == "queued" and job["eta"].get("queue_position"):
            hint += "    ·    顺位按全局队列计算，资源够用的任务可能先启动"
        self.details.set(f"{labels}    {job['software']} {job['version']}    CPU {req['cpu']}    内存 {req['ram_mb']} MB    "
                         f"暂存 {req['scratch_mb']} MB    许可 {licenses}\n{estimate(job)}\n{hint or ' '}")
        if not job.get("mine", False):
            return
        self.copy.state(["!disabled"])
        if ("submit" not in self.busy and state != "uploading" and not self.destinations.items.get(key, {}).get("linked")
                and not any(k in job for k in ("continued_from", "reopened_from", "source_revision"))):
            self.reuse.state(["!disabled"])
        if "submit" not in self.busy and (job.get("source_revision") or
                any(r["local_synced"] for r in job.get("revisions", {}).values())):
            self.edit_again.state(["!disabled"])
        if state in ACTIVE and "cancel:" + key not in self.busy:
            self.cancel_button.state(["!disabled"])
        if state not in ACTIVE and state != "expired" and job["outputs"] and "download" not in self.busy:
            self.save_as.state(["!disabled"])
        record = self.destinations.items.get(key, {}) if self.destinations else {}
        action = None
        if state == "running" and job["mode"] == "interactive":
            if "viewer:" + key not in self.busy:
                action = "打开实时界面", self.open_ui
        elif state == "uploading" and "resume:" + key not in self.busy:
            action = "继续上传", self.resume
        elif record.get("delivered"):
            self.open_result.state(["!disabled"])
            if (training and "submit" not in self.busy and job.get("training_checkpoint")
                    and job["training_checkpoint"]["epoch"] < MAX_EPOCHS):
                self.edit_again.state(["!disabled"])
            action = "查看结果", self.preview
        elif state == "returning" and "download-" + key in self.recovery.items:
            action = "核对断线记录", lambda: self.locate_download(key)
        elif state not in ACTIVE and state != "expired" and job["outputs"] and "download" not in self.busy:
            action = ("取回结果" if state in ("returning", "completed") else "取回日志与输出"), self.retrieve
        if action:
            self.primary_action = action[1]
            self.primary.configure(text=action[0])
            self.primary.state(["!disabled"])
        else:
            self.primary.configure(text={"running": "运行中", "queued": "排队中", "expired": "已清理"}.get(state, "暂无操作"))

    def preview(self):
        if job := self.selected():
            from .preview import preview
            try:
                saved = self.destinations.items[job["id"]]
                folder = self.destinations.folder(job["id"])
                local = {**job, "outputs": saved.get("files", job["outputs"])}
                preview(self.root, folder, local)
                # A deliberate preview can register an older desktop download after an upgrade.
                if saved.get("files") and not saved.get("summary_verified") and job.get("mine"):
                    self.client._results_index.remember(local, folder.parent, existing=True)
            except (ValueError, Problem, OSError) as error:
                self.notice.set(error_text(error))

    def refresh_list(self, *_):
        selected = self.table.selection()
        match = self.search.get().strip().casefold()
        scope = FILTERS[self.filter.get()]
        rows = []
        for job in self.jobs.values():
            if self.mine.get() and not job.get("mine", True):
                continue
            if scope and job["state"] not in scope:
                continue
            if match and not any(match in job[k].casefold() for k in ("name", "software", "id", "client", "project")):
                continue
            rows.append(job)
        rows.sort(key=display_order)
        self.total.set(f"{len(rows)} 项   运行 {sum(j['state']=='running' for j in rows)}   "
                       f"排队 {sum(j['state']=='queued' for j in rows)}   待取回 {sum(j['state']=='returning' for j in rows)}")
        old = set(self.table.get_children())
        for index, job in enumerate(rows):
            key, state = job["id"], job["state"]
            name, project = (job["name"], job["project"]) if job.get("mine", True) else ("其他用户", "—")
            values = (name, project, job["software"], state_text(job), self.hint(job), state, clock(job["created"]))
            tags = (state, "odd" if index % 2 else "even")
            if key in old:
                self.table.item(key, values=values, tags=tags)
                if self.table.index(key) != index:
                    self.table.move(key, "", index)
                old.remove(key)
            else:
                self.table.insert("", index, iid=key, values=values, tags=tags)
        for key in old:
            self.table.delete(key)
        if not rows:
            self.empty.configure(text="暂无匹配任务，试试清空筛选。" if self.jobs else "选择上方示例或新建任务，进度和结果会出现在这里。")
            self.empty.place(relx=0.5, rely=0.65, anchor="center")
        else:
            self.empty.place_forget()
            if self.follow and self.table.exists(self.follow):
                self.table.selection_set(self.follow)
                self.table.see(self.follow)
                self.follow = None
            elif not selected or not self.table.exists(selected[0]):
                self.table.selection_set(rows[0]["id"])
        self.selected_detail()

    def render(self, snapshot):
        self.connection.set(("本机实验室" if self.presets else "用户客户端") + "  ·  已连接 Connected")
        r = snapshot["resources"]
        self.sharing.render(r)
        self.strip.render(r,snapshot["jobs"])
        self.badge.configure(bg="#ddf4ee",fg=TEAL)
        obs = r["observed"]
        quota = r.get("my_quota")
        if quota:
            remaining = quota['scratch_mb'] - quota['scratch_reserved_mb']
            self.connection.set(f"已连接 Connected    我的并发 {quota['running']}/{quota['max_running']}    剩余暂存 {remaining} MB")
        pools = "   ".join(f"{k} {v['reserved']}/{v['capacity']}" for k, v in r["licenses"].items() if v["capacity"]) or "无"
        self.metrics.set(f"许可预算   {pools}      ·      主机内存实测 {obs['ram_used_mb'] or '—'} MB"
                         f"      ·      暂存实测 {r['scratch_observed_mb']:.1f} MB      ·      GPU / 显存未接入")
        if "pool" in r:
            pool = r["pool"]
            offered = pool["offered"]
            self.metrics.set(f"互助在线 {pool['online']} 台    ·    合计贡献 {offered['cpu']} 份 CPU / "
                             f"{offered['ram_mb']} MB 内存 / {offered['scratch_mb']} MB 暂存    ·    上方为协调端读数与预算")
        if not self.destinations:
            self.destinations = Destinations(self.client)
        if self.catalog != snapshot["catalog"]:
            self.catalog = snapshot["catalog"]
            choices = [a["id"] for a in self.catalog if a["enabled"]]
            self.software_widget["values"] = choices
            if not self.draft:
                if choices and self.fields["software"].get() not in choices:
                    self.fields["software"].set(choices[0])
                self.choose_software()
        # Older servers distinguish redacted rows by label only. Actions are
        # still checked by the API. Never auto-download an unbound row.
        self.jobs = {j["id"]: j if "mine" in j else dict(j, mine=j["client"] != "[private]") for j in snapshot["jobs"]}
        for job in self.jobs.values():
            source = job.get("source_revision")
            if job.get("mine") and source:
                self.destinations.inherit(job["id"], source["session_id"])
        self.collection.update(snapshot["jobs"], snapshot.get("received", set()))
        self.rail.sync()
        self.refresh_list()
        self.update_buttons()
        editor = self.jobs.get(self.open_when_ready)
        if editor and editor["state"] == "running":
            self.open_ui(editor)
        if "download" not in self.busy:
            for job in reversed(list(self.jobs.values())):
                item = self.destinations.items.get(job["id"], {})
                auto_state = (job["state"] in {"returning", "completed"} or
                              item.get("linked") and job["state"] in {"failed", "interrupted"} and job["outputs"])
                if (job.get("mine") and job["mode"] == "batch" and auto_state
                        and item.get("auto") and not item.get("delivered") and job["id"] not in self.failed
                        and "download-" + job["id"] not in self.recovery.items
                        and job["id"] not in self.collection.received):
                    self.retrieve(job)
                    break

    def pump(self):
        try:
            self.show_transfer()
            while True:
                client, kind, data = self.messages.get_nowait()
                if client is not self.client:
                    continue
                if kind == "snapshot":
                    self.render(data)
                elif kind == "pending":
                    self.recovery.render(data)
                    self.collection.render()
                    self.rail.sync()
                elif kind == "connection":
                    self.badge.configure(bg="#fff1d9",fg="#995310")
                    if data.startswith("Disconnected"):
                        self.collection.offline()
                        self.strip.clear()
                        self.metrics.set("连接中断，已暂停显示服务器资源。任务列表保留上次快照。")
                    self.connection.set("连接中断，正在重连…" if data.startswith("Disconnected") else "事件中断，继续刷新")
                elif kind == "notice":
                    self.notice.set(data)
                elif kind == "solve":
                    editor, identifier = data
                    self.destinations.inherit(identifier, editor)
                    self.track(identifier)
                elif kind == "done":
                    key, fn, value = data
                    self.busy.discard(key)
                    if key == "download":
                        self.transfer = self.downloading = None
                        self.transfer_events.clear()
                    fn(value)
                    if key == "download":
                        self.refresh_list()
                    self.update_buttons()
                    self.refresh()
        except queue.Empty:
            pass
        except (OSError, Problem, ValueError) as error:
            self.notice.set(error_text(error))
        finally:
            if not self.closed:
                self.timer = self.root.after(80, self.pump)

    def close(self):
        self.closed = True
        self.sharing.stop()
        self.root.after_cancel(self.timer)
        if self.connector:
            self.connector.close()
        for viewer in self.viewers.values():
            if viewer.top.winfo_exists():
                viewer.close()
        try:
            self.persist()
        finally:
            self.root.destroy()


def main():
    root = tk.Tk()
    Window(root)
    root.mainloop()
