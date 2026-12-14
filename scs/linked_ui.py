"""Windows linked-folder workflow. Project scripts are never run by the client."""
from __future__ import annotations

import json
import os
import queue
import threading
import tkinter as tk
import uuid
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from . import model_files
from .common import Problem, atomic_json, child, digest, read_json
from .desktop import STATES, error_text, explain, peer_offer_text, queue_hint
from .surface import Stages, BLUE, TEAL, INK, SOFT, FONT, CARD, pill
from .linked import CONFIG, SCRIPT, RESULTS, backend_of, inputs
from .library_ui import size_text
from .preflight import DEFAULT_RESOURCES


def edit_demo(parent, path):
    original = digest(path)
    values = model_files.demo_parameters(read_json(path))
    top = tk.Toplevel(parent)
    top.title("本机模型检查 · 一维 Poisson 方程")
    frame = ttk.Frame(top, padding=20)
    frame.pack(fill="both", expand=True)
    ttk.Label(frame, text="修改本地输入，不占服务器名额", font=("Microsoft YaHei UI", 13, "bold")).grid(
        row=0, column=0, columnspan=2, sticky="w", pady=8)
    fields = {}
    for num, (key, title) in enumerate((("length", "长度 Length"), ("source", "源项 Source"), ("points", "网格点数")), 1):
        ttk.Label(frame, text=title).grid(row=num, column=0, sticky="w", padx=(0, 14), pady=6)
        fields[key] = tk.StringVar(top, value=str(values[key]))
        ttk.Entry(frame, textvariable=fields[key], width=25).grid(row=num, column=1)
    note = tk.StringVar(top, value="保存后回到「链接文件夹」，检查并提交求解。")
    ttk.Label(frame, textvariable=note, wraplength=370).grid(row=4, column=0, columnspan=2, pady=8)

    def save():
        try:
            data = model_files.demo_parameters({k: v.get() for k, v in fields.items()})
            if digest(model_files.source_file(path)) != original:
                raise Problem("local_model_changed")
            atomic_json(path, data)
            top.destroy()
        except (OSError, Problem) as error:
            note.set(error_text(error))

    top.save = ttk.Button(frame, text="保存本机模型", command=save, style="Action.TButton")
    top.save.grid(row=5, column=1, sticky="e")
    top.fields = fields
    return top


def open_document(parent, path, version):
    path = model_files.source_file(path)
    if model_files.kind(path) == "model-solve":
        return edit_demo(parent, path)
    if messagebox.askyesno("在客户电脑打开工程",
                            f"{path.name}\n服务端版本 {version}。请确认工程可信，已安装兼容软件且本机有许可。"
                            "\n将使用 Windows 默认文件关联。检查后请保存并关闭软件再提交。",
                            parent=parent, default="no"):
        model_files.open_native(path)


def review_copy(parent, folder, job):
    """Make a verified editable copy without changing the local result archive."""
    chosen = filedialog.askdirectory(parent=parent, title="选择保存复查副本的本地项目文件夹")
    if not chosen:
        return
    pending = queue.Queue()
    top = tk.Toplevel(parent)
    top.title("本机复查")
    note = tk.StringVar(top, value="正在核对原生工程并创建独立副本…")
    ttk.Label(top, textvariable=note, padding=20, wraplength=540).pack()

    def work():
        try:
            pending.put((model_files.copy_result(folder, job, chosen), None))
        except Exception as error:
            pending.put((None, error_text(error)))

    def show():
        if not top.winfo_exists():
            return
        try:
            target, error = pending.get_nowait()
        except queue.Empty:
            top.after(80, show)
            return
        if error:
            note.set(error)
            return
        note.set(f"已核验，原结果保持不变。\n{target}\n要再次求解，可将副本所在文件夹选为新链接。")
        ttk.Button(top, text="打开副本目录", command=lambda: os.startfile(target.parent)).pack(pady=(0, 14))
        try:
            open_document(top, target, job["version"])
        except (Problem, OSError) as exc:
            note.set(note.get() + "\n" + error_text(exc))

    threading.Thread(target=work, daemon=True).start()
    top.after(80, show)


class RepairDialog(tk.Toplevel):
    """Stage explicit local path changes without touching files or an existing task."""
    roles = {"entry": "项目入口", "dependency": "依赖", "adapter": "适配脚本"}

    def __init__(self, panel, report):
        super().__init__(panel)
        self.panel, self.link, self.report = panel, panel.link, report
        self.entries = report["missing"]
        self.changes = {}
        self.title("修复清单 · 仅修改本地配置")
        box = ttk.Frame(self, padding=16)
        box.pack(fill="both", expand=True)
        ttk.Label(box, text="选中缺失项，指定它在项目中的新位置。保存前请同步检查代码和模型内部的相对引用。",
                  wraplength=640).pack(anchor="w", pady=(0, 10))
        frame = ttk.Frame(box)
        frame.pack(fill="both", expand=True)
        self.table = ttk.Treeview(frame, columns=("role", "path", "change"), show="headings",
                                  height=6, selectmode="browse")
        for key, title, width in (("role", "用途", 95), ("path", "缺失的相对路径", 255), ("change", "待保存的处理方式", 280)):
            self.table.heading(key, text=title, anchor="w")
            self.table.column(key, width=width, anchor="w")
        scroll = ttk.Scrollbar(frame, command=self.table.yview)
        self.table.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.table.pack(fill="both", expand=True)
        for i, item in enumerate(self.entries):
            self.table.insert("", "end", iid=str(i), values=(self.roles[item["role"]], item["path"],
                              "请恢复原脚本" if item["role"] == "adapter" else "待处理"))
        self.note, self.detail = tk.StringVar(self), tk.StringVar(self)
        ttk.Label(box, textvariable=self.detail, wraplength=640).pack(anchor="w", pady=6)
        row = ttk.Frame(box)
        row.pack(fill="x")
        self.replace = ttk.Button(row, text="重新选择…", command=self.pick)
        self.remove = ttk.Button(row, text="从清单移除", command=lambda: self.record(None))
        self.undo = ttk.Button(row, text="撤销本项", command=self.reset_item)
        for button in (self.replace, self.remove, self.undo):
            button.pack(side="left", padx=(0, 6))
        self.reload = ttk.Button(row, text="重新检查", command=self.rescan)
        self.reload.pack(side="right")
        ttk.Label(box, textvariable=self.note, foreground="#935118", wraplength=640).pack(anchor="w", pady=10)
        actions = ttk.Frame(box)
        actions.pack(fill="x")
        ttk.Button(actions, text="取消", command=self.destroy).pack(side="left")
        self.save = ttk.Button(actions, text="保存修复", style="Action.TButton", command=self.apply)
        self.save.pack(side="right")
        self.table.bind("<<TreeviewSelect>>", self.select)
        self.table.selection_set("0")
        self.select()
        self.grab_set()

    def current(self):
        selection = self.table.selection()
        return self.entries[int(selection[0])] if selection else None

    def select(self, event=None):
        item = self.current()
        name = item["path"] if item else None
        for button, enabled in ((self.replace, item and item["role"] != "adapter"),
                                (self.remove, item and item["role"] == "dependency"),
                                (self.undo, name in self.changes),
                                (self.save, len(self.changes) == len(self.entries))):
            button.state(["!disabled" if enabled else "disabled"])
        change = self.changes.get(name) or "仅移出清单，保留磁盘文件"
        self.detail.set((name or "") + ("  →  " + change if name in self.changes else ""))
        if any(entry["role"] == "adapter" for entry in self.entries):
            self.note.set(explain("link_restore_adapter") + "。重新检查会清空本次选择。")
        else:
            self.note.set(f"已处理 {len(self.changes)} / {len(self.entries)} 项。重新检查会清空本次选择。"
                          "保存只更新清单，不提交任务。")

    def pick(self):
        item = self.current()
        if not item or item["role"] == "adapter":
            return
        chosen = filedialog.askopenfilename(parent=self, initialdir=self.link.root, title="选择项目内的新文件")
        if not chosen:
            return
        try:
            name = Path(chosen).absolute().relative_to(self.link.root).as_posix()
            list(inputs(self.link.root, [name]))
            if item["role"] == "entry" and backend_of(name) != backend_of(item["path"]):
                raise Problem("link_repair_backend")
            self.record(name)
        except ValueError:
            self.note.set(explain("linked_entry_outside"))
        except (Problem, OSError) as exc:
            self.note.set(error_text(exc))

    def record(self, name):
        item = self.current()
        if not item or item["role"] == "adapter" or (name is None and item["role"] != "dependency"):
            return
        self.changes[item["path"]] = name
        self.table.set(self.table.selection()[0], "change", name or "仅移出清单")
        self.select()

    def reset_item(self):
        item = self.current()
        if item and item["path"] in self.changes:
            self.changes.pop(item["path"])
            self.table.set(self.table.selection()[0], "change", "待处理")
            self.select()

    def rescan(self):
        try:
            if self.link is not self.panel.link:
                raise Problem("link_repair_stale")
            self.panel.populate(self.link, remember=False)
            self.destroy()
            self.panel.show_repair()
        except (Problem, OSError) as exc:
            self.note.set(error_text(exc))

    def apply(self):
        try:
            if self.link is not self.panel.link:
                raise Problem("link_repair_stale")
            self.link.repair({k: v for k, v in self.changes.items() if v is not None},
                             remove=[k for k, v in self.changes.items() if v is None],
                             revision=self.report["revision"])
            self.panel.populate(self.link, remember=False)
            self.panel.window.notice.set("已保存本地清单。请核对文件和内部引用，确认后再提交。")
            self.destroy()
        except (Problem, OSError) as exc:
            self.note.set(error_text(exc))


class ScratchPlanner(ttk.Frame):
    """Estimate locally from a draft. Applying adjusts one field, never writes or submits."""
    def __init__(self, tabs, calculate, scratch):
        super().__init__(tabs, padding=14)
        self.calculate, self.scratch = calculate, scratch
        self.plan = None
        self.output = tk.StringVar(self, value="0")
        self.extra = tk.StringVar(self, value="8")
        self.direct = tk.BooleanVar(self, value=False)
        self.info = tk.StringVar(self)
        self.note = tk.StringVar(self)
        ttk.Label(self, text="估算服务器暂存", style="Title.TLabel").pack(anchor="w")
        ttk.Label(self, text="按当前输入清单估算。只在本机计算，不上传文件或占用配额。").pack(anchor="w", pady=(4, 10))
        row = ttk.Frame(self)
        row.pack(anchor="w")
        for label, variable in (("预计结果总量 MB", self.output), ("日志与额外空间 MB", self.extra)):
            ttk.Label(row, text=label).pack(side="left")
            ttk.Entry(row, width=7, textvariable=variable).pack(side="left", padx=(5, 12))
        self.direct_check = ttk.Checkbutton(self, text="生成的 Python 适配器只直接写入 SCS_OUTPUT_DIR",
                                            variable=self.direct)
        self.direct_check.pack(anchor="w", pady=8)
        ttk.Label(self, textvariable=self.info, foreground=INK, wraplength=490, justify="left").pack(anchor="w", pady=6)
        actions = ttk.Frame(self)
        actions.pack(fill="x", pady=(6, 4))
        self.refresh = ttk.Button(actions, text="重新估算", command=self.preview)
        self.refresh.pack(side="left")
        self.apply = ttk.Button(actions, text="调高至建议值", command=self.use, style="Action.TButton")
        self.apply.pack(side="left", padx=8)
        self.apply.state(["disabled"])
        ttk.Label(self, textvariable=self.note, foreground=BLUE, wraplength=490).pack(anchor="w", pady=(4, 0))
        for var in (self.output, self.extra, self.direct):
            var.trace_add("write", self.invalidate)

    def invalidate(self, *_):
        self.plan = None
        self.apply.state(["disabled"])
        self.info.set("")
        self.note.set("估算条件已更改，请点「重新估算」。")

    def preview(self):
        self.invalidate()
        try:
            output, extra = int(self.output.get()), int(self.extra.get())
            if not (0 <= output <= 10**9 and 0 <= extra <= 10**9):
                raise ValueError()
            plan = self.calculate(output, extra, self.direct.get())
        except ValueError:
            self.note.set("请填写整数。结果与额外空间不能为负，暂存申请至少 1 MB。")
            return
        except (OSError, Problem) as exc:
            self.note.set(error_text(exc))
            return
        self.plan = plan
        known = plan["kind"] == "template_python"
        self.direct_check.state(["!disabled" if known else "disabled"])
        if known:
            basis = "已包含输入和运行副本。"
            if plan["output_copies"] == 2:
                basis += "匹配结果按工作目录与回传目录两份计。"
            else:
                basis += "结果按直接写入的一份计。"
        else:
            kind = "自写或改动过的脚本" if plan["kind"] == "custom_python" else "求解器"
            basis = kind + "的工作空间未知。结果只计一份，请另加中间文件和缓存占用。"
        minimum = plan["minimum_scratch_mb"]
        suggested = plan["suggested_mb"]
        self.info.set(f"输入 {size_text(plan['input_bytes'])}　·　服务端最低 {minimum} MB　·　当前申请 {plan['requested_mb']} MB\n"
                      f"{basis}\n建议 {suggested} MB = 最低 {minimum} + 结果 {output} × {plan['output_copies']} + 额外 {extra}")
        if plan["shortfall_mb"] and suggested <= 10**9:
            self.apply.state(["!disabled"])
        if suggested > 10**9:
            self.note.set("估算超出单项申请范围，请拆分项目或减少中间数据。")
        else:
            text = f"少 {plan['shortfall_mb']} MB。" if plan["shortfall_mb"] else "不用调高。"
            self.note.set(text + ("尚未计入结果。" if not output else "") +
                          "仅供参考。保存暂存申请后仍需检查配额。")

    def use(self):
        before = self.plan
        self.preview()
        if not self.plan:
            return
        if self.plan != before:
            self.note.set("估算依据有变化。请核对新建议后再决定。")
            return
        if self.apply.instate(["!disabled"]):
            self.scratch.set(str(self.plan["suggested_mb"]))
            self.preview()
            self.note.set("已调高「任务与资源」中的暂存申请。点击「保存设置」后生效，不会自动提交。")


class LinkPanel(ttk.Frame):
    def __init__(self, window):
        super().__init__(window.tabs, padding=(16, 12), style="Card.TFrame")
        self.window = window
        self.link = self.identifier = None
        self.pending_copy = None
        self.path = tk.StringVar(self)
        self.info = tk.StringVar(self)
        self.detail = tk.StringVar(self)
        self.history_snapshot = None
        self.heading = tk.StringVar(self)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(4, weight=1)
        bar = ttk.Frame(self, style="Card.TFrame")
        bar.grid(row=0, column=0, sticky="ew")
        self.pick = ttk.Button(bar, text="选择链接文件夹…", style="Action.TButton", command=self.choose)
        self.pick.pack(side="right")
        self.use_copy = ttk.Button(bar, text="用副本作输入", command=self.adopt)
        if window.presets:
            self.example = ttk.Button(bar, text="试用本地模型", command=self.demo)
            self.example.pack(side="right", padx=8)
        ttk.Label(bar, textvariable=self.heading, style="Title.TLabel",width=1).pack(side="left",fill="x",expand=True)
        ttk.Label(self, textvariable=self.path, style="Card.TLabel", foreground="#325e84",
                  width=1).grid(row=1, column=0, sticky="ew", pady=(8, 0))
        self.flow = Stages(self)
        self.flow.grid(row=2,column=0,sticky="ew",pady=(4,2))
        ttk.Label(self, textvariable=self.info, style="Card.TLabel", wraplength=815,
                  foreground="#16528b").grid(row=3, column=0, sticky="w", pady=(0, 6))
        self.area = ttk.Frame(self,style="Card.TFrame")
        self.area.grid(row=4,column=0,sticky="nsew")
        self.area.columnconfigure(0,weight=3,uniform="projects")
        self.area.columnconfigure(1,weight=2,uniform="projects")
        self.area.rowconfigure(0,weight=1)
        area = ttk.Frame(self.area,style="Card.TFrame")
        area.grid(row=0,column=0,sticky="nsew",padx=(0,7))
        trail = ttk.Frame(self.area,style="Card.TFrame")
        trail.grid(row=0,column=1,sticky="nsew",padx=(7,0))
        self.history = ttk.Treeview(trail,columns=("title","status"),show="headings",height=3,selectmode="browse")
        for key,caption,width in (("title","项目任务  /  最近 20 次",185),("status","当前状态",100)):
            self.history.heading(key,text=caption,anchor="w")
            self.history.column(key,width=width,minwidth=54,anchor="w")
        self.history.tag_configure("ok",foreground=TEAL)
        self.history.tag_configure("alert",foreground="#b52d31")
        self.history.tag_configure("working",foreground=BLUE)
        scroll = ttk.Scrollbar(trail,command=self.history.yview)
        self.history.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right",fill="y")
        self.history.pack(fill="both",expand=True)
        self.history.bind("<<TreeviewSelect>>",self.select_history)
        self.no_history = ttk.Label(self.history,text="提交后可在这里切换任务",style="Card.TLabel",foreground=SOFT)
        self.intro = tk.Canvas(self,bg="#f4f8fe",width=1,height=1,highlightthickness=0)
        self.intro.grid(row=4,column=0,sticky="nsew")
        self.intro.bind("<Configure>",self.draw_intro)
        self.files = ttk.Treeview(area, columns=("role", "path"), show="headings", height=3)
        self.files.tag_configure("missing", foreground="#af332c", background="#fff1ed")
        for key, title, width in (("role", "用途", 116), ("path", "仅上传下列相对路径", 330)):
            self.files.heading(key, text=title, anchor="w")
            self.files.column(key, width=width, anchor="w")
        scroll = ttk.Scrollbar(area, command=self.files.yview)
        self.files.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.files.pack(fill="both", expand=True)
        self.transfer_bar = ttk.Progressbar(self, maximum=100)
        self.transfer_bar.grid(row=5, column=0, sticky="ew", pady=(5,0))
        self.transfer_bar.grid_remove()
        ttk.Label(self, textvariable=self.detail, style="Card.TLabel", foreground="#52677c",
                  wraplength=815).grid(row=6, column=0, sticky="w", pady=8)
        actions = ttk.Frame(self, style="Card.TFrame")
        actions.grid(row=7, column=0, sticky="ew")
        self.buttons = []
        for text, command in (("项目设置", self.settings), ("本机检查模型", self.inspect_model),
                              ("定位任务", self.locate), ("结果与报错", self.results), ("复查副本…", self.review),
                              ("高级配置", self.edit_config)):
            button = ttk.Button(actions, text=text, command=command, style="Compact.TButton")
            button.pack(side="left", padx=(0, 6))
            self.buttons.append(button)
        self.submit = ttk.Button(actions, text="检查并提交…", command=self.check, style="Action.TButton")
        self.submit.pack(side="right")
        self.reset()

    def paint(self, step, failed=False):
        self.flow.set(step,failed)

    def draw_intro(self,event=None):
        c = self.intro
        w, h = c.winfo_width(),c.winfo_height()
        if w < 60:
            return
        c.delete("all")
        x, y = w*.29, h*.5
        if h >= 124:
            for dy in (-43,-22,0):
                c.create_line(x-66,y+dy-7,x-92,y+dy-7,x-107,y+dy+6,x-135,y+dy+6,
                              width=2,fill="#bdd3f5")
                c.create_oval(x-138,y+dy+3,x-132,y+dy+9,fill="#8eb4eb",outline="")
            pill(c,x-65,y-39,59,36,BLUE,9)
            pill(c,x-65,y-28,125,73,BLUE,8)
            pill(c,x-48,y-21,93,60,"#b3d3ff",6)
            pill(c,x-42,y-13,93,60,CARD,6)
            c.create_polygon(x-59,y+49,x-49,y-3,x+74,y-3,x+62,y+49,fill="#478bf6")
            c.create_oval(x+32,y+14,x+75,y+57,fill=TEAL,outline="#f4f8fe",width=4)
            c.create_line(x+54,y+45,x+54,y+27,x+46,y+35,x+54,y+27,x+62,y+35,
                          fill=CARD,width=2,capstyle="round",joinstyle="round")
        xpos = w*.46 if h>=124 else 22
        c.create_text(xpos,y-28,text="从已有项目开始",font=(FONT,15,"bold"),fill=INK,anchor="w")
        action = "选择链接文件夹，指定代码或仿真工程。" if self.window.client else "先点右上方「连接服务」，选择管理员提供的连接文件。"
        c.create_text(xpos,y+5,text=action,font=(FONT,10),fill=SOFT,anchor="w")
        c.create_text(xpos,y+31,text="Python  ·  MATLAB  ·  FDTD  ·  MODE  ·  COMSOL",font=("Segoe UI",10,"bold"),
                      fill=BLUE,anchor="w")

    def history_rows(self):
        if not self.link or not self.window.destinations:
            return
        window = self.window
        rows = []
        for key in reversed(window.destinations.items):
            saved = window.destinations.items[key]
            if not saved.get("linked") or saved.get("project") != str(self.link.root):
                continue
            job = window.jobs.get(key,{})
            state = job.get("state")
            delivered = saved.get("delivered")
            failure = saved.get("delivery_state") in {"failed","interrupted"}
            label = STATES.get(state,"等待同步")
            tag = "alert" if state in {"failed","interrupted"} else "working"
            if progress := window.download_hint(key, brief=True):
                label,tag = progress,"working"
            elif delivered:
                label,tag = ("报错已取回","alert") if failure else ("已取回","ok")
            elif key in window.failed:
                label,tag = "取回异常","alert"
            name = job.get("name",saved.get("software","任务"))
            rows.append((key,str(name)[:15]+"  ·  "+key[:6],label,tag))
            if len(rows)==20:
                break
        if self.history_snapshot != rows:
            # Keep selection and scroll position stable while percentages change.
            if self.history_snapshot and [r[0] for r in self.history_snapshot] == [r[0] for r in rows]:
                for old, row in zip(self.history_snapshot, rows):
                    if row != old:
                        key, title, status, tag = row
                        self.history.item(key, values=(title, status), tags=(tag,))
                self.history_snapshot = rows
                return
            self.history_snapshot = rows
            self.history.delete(*self.history.get_children())
            for key,title,status,tag in rows:
                self.history.insert("", "end", iid=key,values=(title,status),tags=(tag,))
            if rows:
                self.no_history.place_forget()
            else:
                self.no_history.place(relx=.5,rely=.6,anchor="center")
            if self.identifier and self.history.exists(self.identifier):
                self.history.selection_set(self.identifier)
                self.history.see(self.identifier)

    def select_history(self,event=None):
        selected = self.history.selection()
        if (not self.link or not selected or selected[0]==self.identifier
                or "submit" in self.window.busy or not self.window.destinations):
            return
        key = selected[0]
        record = self.window.destinations.items.get(key,{})
        if record.get("linked") and record.get("project")==str(self.link.root):
            self.identifier=key
            self.paint(0)
            self.detail.set("正在同步所选任务状态…")
            self.refresh()

    def reset(self):
        self.link = self.identifier = None
        self.transfer_bar.grid_remove()
        self.diagnosis = None
        self.history_snapshot = None
        self.history.delete(*self.history.get_children())
        self.area.grid_remove()
        self.intro.grid()
        self.draw_intro()
        self.heading.set("我的项目")
        self.pending_copy = None
        self.use_copy.pack_forget()
        self.path.set("请选择现有项目文件夹。不会自动扫描或执行项目代码。")
        self.info.set("首次选择时指定项目入口，自动生成可编辑配置。Python 项目会配套生成适配脚本。")
        self.detail.set("只上传清单内文件。结果和报错保存在链接文件夹的 SCS-Results 子目录。")
        self.files.delete(*self.files.get_children())
        self.paint(0)
        self.update_actions()
        client = self.window.client
        if client:
            try:
                saved = read_json(child(client.state, "links/" + client._recovery.scope + ".json"))
                self.populate(client.link(saved["root"]), remember=False)
            except (OSError, ValueError, TypeError, KeyError, Problem):
                pass

    def update_actions(self):
        busy = "submit" in self.window.busy
        connected = bool(self.window.client and self.window.catalog)
        for button in [self.pick] + ([self.example] if hasattr(self, "example") else []):
            button.state(["!disabled" if connected and not busy else "disabled"])
        data = self.window.destinations.items.get(self.identifier, {}) if self.window.destinations else {}
        delivered = data.get("delivered")
        incomplete = bool(self.diagnosis and self.diagnosis["missing"])
        editable = self.link and not incomplete
        review = delivered and model_files.artifact(dict(data, outputs=data.get("files", []), state=data.get("delivery_state")))
        for button, enabled in zip(self.buttons, [editable, getattr(self, "model", False) and editable,
                                                 self.identifier, delivered, review, editable], strict=True):
            button.state(["!disabled" if enabled and not busy else "disabled"])
        self.submit.configure(text="修复清单…" if incomplete else "检查并提交…")
        self.submit.state(["!disabled" if (connected or incomplete) and self.link and not busy else "disabled"])
        self.use_copy.state(["!disabled" if connected and self.pending_copy and not busy and not incomplete else "disabled"])

    def populate(self, link, *, remember=True):
        data, diagnosis = link._diagnosis()
        missing = {item["path"] for item in diagnosis["missing"]}
        if remember:
            client = link.client
            atomic_json(child(client.state, "links/" + client._recovery.scope + ".json"), {"root": str(link.root)})
        if self.link is not link:
            self.pending_copy = None
            self.use_copy.pack_forget()
        self.link = link
        self.diagnosis = diagnosis
        self.heading.set(data["project"]+"   /   "+data["name"])
        self.intro.grid_remove()
        self.area.grid()
        self.path.set(str(link.root))
        self.model = backend_of(data["entry"]) in model_files.INPUTS
        self.files.delete(*self.files.get_children())
        for file in data["files"]:
            role = "入口" if data["entry"] == file else "服务器适配脚本" if file == SCRIPT else "依赖"
            if file in missing:
                self.files.insert("", "end", values=("缺失 · " + role, file), tags=("missing",))
            else:
                self.files.insert("", "end", values=(role, file))
        self.info.set(f"{data['name']}   ·   {data['software']} {data['version']}   ·   {len(data['files'])} 个文件"
                      f"   ·   批处理   ·   预计 {data['estimated_seconds']} 秒")
        if missing:
            self.info.set(f"有 {len(missing)} 个文件缺失。点「修复清单…」恢复项目，已完成的任务仍可查看。")
        self.detail.set("保存并关闭本地编辑器后再提交。本地许可证由本机软件管理。" if self.model else
                        "在「项目设置」中选择依赖文件和回传规则。请先检查脚本，确认只提交可信代码。")
        if missing:
            self.detail.set("入口或依赖改名时，可重新选择项目内的文件。脚本遗失时，请先从自己的备份恢复。")
        matches = [key for key, dest in self.window.destinations.items.items()
                   if dest.get("linked") and dest.get("project") == str(link.root)]
        if self.identifier not in matches:
            self.identifier = matches[-1] if matches else None
        self.paint(0)
        self.refresh()

    def show_repair(self):
        if not self.diagnosis["ready"]:
            return RepairDialog(self, self.diagnosis)
        self.window.notice.set("文件已恢复，请核对清单后再提交。")

    def choose(self):
        name = filedialog.askdirectory(parent=self, title="选择已有项目作为链接文件夹")
        if not name:
            return
        try:
            link = self.window.client.link(name)
            if link.config.exists():
                self.populate(link)
                return
            entry = filedialog.askopenfilename(parent=self, initialdir=name, title="选择项目入口或仿真工程",
                                               filetypes=[("项目入口", "*.py *.m *.fsp *.lms *.mph *.json")])
            if not entry:
                return
            relative = Path(entry).absolute().relative_to(link.root).as_posix()
            self.window.background("submit", lambda: link.initialize(relative), lambda _: self.populate(link))
        except ValueError:
            self.window.notice.set(explain("linked_entry_outside"))
        except (Problem, OSError) as error:
            self.window.notice.set(error_text(error))

    def demo(self):
        self.window.tabs.select(self)
        client = self.window.client
        project = Path(self.window.presets["交互模型"]["project_dir"])
        def prepare():
            path = client.prepare_model(project / "input" / "model" / "model.json", project)
            link = client.link(path.parent)
            link.initialize(path.name, name="本机建模", resources={"cpu": 1, "ram_mb": 256, "scratch_mb": 16})
            return link
        def ready(link):
            self.populate(link)
            self.inspect_model()
        self.window.background("submit", prepare, ready)

    def settings(self):
        link = self.link
        try:
            before = digest(child(link.root, CONFIG))
            data = link.settings()
        except (OSError, Problem) as exc:
            self.window.notice.set(error_text(exc))
            return
        top = tk.Toplevel(self)
        top.title("项目设置 · " + data["name"])
        tabs = ttk.Notebook(top)
        tabs.pack(fill="both", expand=True, padx=14, pady=12)
        files, task = (ttk.Frame(tabs, padding=14) for _ in range(2))
        tabs.add(files, text="输入与回传")
        tabs.add(task, text="任务与资源")
        ttk.Label(files, text="仅提交以下文件。可以多选项目内的模块、模型依赖或数据文件。").pack(anchor="w")
        listing = tk.Listbox(files, height=7, width=68, selectmode="extended", exportselection=False)
        listing.insert("end", *data["files"])
        listing.pack(fill="both", expand=True, pady=6)
        row = ttk.Frame(files)
        row.pack(fill="x")
        note = tk.StringVar(top)
        backend = backend_of(data["entry"])
        fixed = {data["entry"], SCRIPT} if backend == "python" else {data["entry"]}

        def add():
            chosen = filedialog.askopenfilenames(parent=top, initialdir=link.root, title="添加本项目内的依赖文件")
            try:
                names = list(listing.get(0, "end"))
                for file in chosen:
                    name = Path(file).absolute().relative_to(link.root).as_posix()
                    if name not in names:
                        names.append(name)
                link._validate(dict(data, files=names))
                listing.delete(0, "end")
                listing.insert("end", *names)
                note.set("")
            except ValueError:
                note.set(explain("linked_entry_outside"))
            except (OSError, Problem) as exc:
                note.set(error_text(exc))

        def remove():
            for index in reversed(listing.curselection()):
                if listing.get(index) not in fixed:
                    listing.delete(index)

        top.add_files = ttk.Button(row, text="添加依赖…", command=add)
        top.add_files.pack(side="left")
        ttk.Button(row, text="移除所选依赖", command=remove).pack(side="left", padx=6)
        if backend == "python":
            ttk.Label(files, text="自动生成的 Python 适配脚本使用以下规则，每行一项。").pack(anchor="w", pady=(12, 4))
            group = ttk.Frame(files)
            group.pack(fill="x")
            fields = {}
            for i, (key, title) in enumerate((("return_files", "回传文件匹配规则"), ("arguments", "命令行参数"))):
                group.columnconfigure(i, weight=1)
                ttk.Label(group, text=title).grid(row=0, column=i, sticky="w")
                fields[key] = tk.Text(group, width=29, height=4, undo=True)
                fields[key].insert("1.0", "\n".join(data[key]))
                fields[key].grid(row=1, column=i, sticky="ew", padx=(0, 4))
            top.rules = fields
        else:
            ttk.Label(files, text="输出由服务端适配器决定。工具箱、函数参数等可在「高级配置」设置。").pack(anchor="w", pady=10)
        task.columnconfigure(1, weight=1)
        values = {}
        for i, (key, title) in enumerate((("client", "客户代号"), ("project", "项目"), ("name", "任务名称"),
                                         ("estimated_seconds", "预计运行秒数"), ("cpu", "CPU 份额"),
                                         ("ram_mb", "内存 MB"), ("scratch_mb", "服务端暂存 MB"),
                                         ("local_quota_mb", "本地结果限额 MB"))):
            initial = data["resources"].get(key, DEFAULT_RESOURCES[key]) if key in DEFAULT_RESOURCES else data[key]
            values[key] = tk.StringVar(top, value=str(initial))
            ttk.Label(task, text=title).grid(row=i, column=0, sticky="w", padx=(0, 14), pady=5)
            ttk.Entry(task, textvariable=values[key]).grid(row=i, column=1, sticky="ew")
        adapters = {a["id"] + "  /  " + a["version"]: a for a in self.window.catalog
                    if a["enabled"] and a["backend"] == backend and not a.get("interactive_only")}
        original = data["software"] + "  /  " + data["version"]
        selected = tk.StringVar(top, value=original)
        ttk.Label(task, text="已启用的软件与版本").grid(row=8, column=0, sticky="w", padx=(0, 14), pady=5)
        ttk.Combobox(task, values=list(adapters), state="readonly", textvariable=selected).grid(row=8, column=1, sticky="ew")
        if original not in adapters:
            note.set("当前版本尚未启用或不匹配，请在「任务与资源」中选择管理员已启用的版本。")
        else:
            note.set("仅修改本机配置。保存后仍需点击「检查并提交」。")

        def estimate(output, extra, direct):
            if link is not self.link or digest(child(link.root, CONFIG)) != before:
                raise Problem("linked_project_changed")
            requested = int(values["scratch_mb"].get())
            if not 1 <= requested <= 10**9:
                raise ValueError()
            draft = dict(data, files=list(listing.get(0, "end")),
                         resources=dict(data["resources"], scratch_mb=requested))
            if backend == "python":
                draft["return_files"] = fields["return_files"].get("1.0", "end-1c").splitlines()
            return link._estimate(draft, output_mb=output, extra_mb=extra, direct_output=direct)

        top.planner = ScratchPlanner(tabs, estimate, values["scratch_mb"])
        tabs.add(top.planner, text="暂存估算")
        tabs.bind("<<NotebookTabChanged>>",
                  lambda e: top.planner.preview() if tabs.select() == str(top.planner) else None)

        def save():
            try:
                changed = dict(data, files=list(listing.get(0, "end")), resources=dict(data["resources"]))
                for key, value in values.items():
                    target = changed["resources"] if key in DEFAULT_RESOURCES else changed
                    parsed = value.get().strip() if key in {"client", "project", "name"} else int(value.get())
                    if isinstance(parsed, int) and parsed < 1:
                        raise ValueError()
                    # Preserve implicit resource defaults when only another field was edited.
                    if key in target or parsed != DEFAULT_RESOURCES.get(key):
                        target[key] = parsed
                if selected.get() in adapters:
                    adapter = adapters[selected.get()]
                    changed.update(software=adapter["id"], version=adapter["version"])
                if backend == "python":
                    for key, widget in fields.items():
                        raw = widget.get("1.0", "end-1c")
                        if raw != "\n".join(data[key]):
                            changed[key] = raw.splitlines()
                self.save_settings(link, changed, before)
                top.destroy()
            except ValueError:
                note.set("资源、配额与预计运行时间需要填写正整数。")
            except (OSError, Problem) as exc:
                note.set(error_text(exc))

        bottom = ttk.Frame(top)
        bottom.pack(fill="x", padx=14, pady=(0, 14))
        ttk.Label(bottom, textvariable=note, wraplength=410).pack(side="left")
        top.save = ttk.Button(bottom, text="保存设置", command=save, style="Action.TButton")
        top.save.pack(side="right")
        top.grab_set()
        return top

    def save_settings(self, link, data, before):
        link._validate(data)
        if link is not self.link or digest(child(link.root, CONFIG)) != before:
            raise Problem("linked_project_changed")
        atomic_json(link.config, data)
        self.populate(link)

    def edit_config(self):
        link = self.link
        try:
            before = digest(child(link.root, CONFIG))
            data = read_json(link.config)
        except (ValueError, OSError, Problem) as error:
            self.window.notice.set(error_text(error))
            return
        top = tk.Toplevel(self)
        top.title("链接配置 · 仅保存到本地")
        ttk.Label(top, text="files 逐项列出相对路径，return_files 选择 Python 生成的结果。修改脚本请用本机代码编辑器。",
                  padding=10, wraplength=600).pack(anchor="w")
        text = tk.Text(top, width=76, height=20, font=("Consolas", 10), undo=True)
        text.insert("1.0", json.dumps(data, ensure_ascii=False, indent=2))
        text.pack(fill="both", expand=True, padx=10)
        note = tk.StringVar(top)
        ttk.Label(top, textvariable=note, wraplength=590).pack(anchor="w", padx=10)

        def save():
            try:
                changed = json.loads(text.get("1.0", "end"))
                self.save_settings(link, changed, before)
                top.destroy()
            except (Problem, OSError, ValueError, TypeError) as error:
                note.set(error_text(error) if isinstance(error, (Problem, OSError)) else explain("invalid_link_config"))

        ttk.Button(top, text="保存配置", command=save).pack(anchor="e", padx=10, pady=10)
        top.grab_set()

    def inspect_model(self):
        try:
            data = self.link.settings()
            open_document(self, child(self.link.root, data["entry"]), data["version"])
        except (Problem, OSError) as error:
            self.window.notice.set(error_text(error))

    def check(self):
        link, window = self.link, self.window
        was_incomplete = not self.diagnosis["ready"]
        try:
            self.populate(link, remember=False)
        except (OSError, Problem) as error:
            window.notice.set(error_text(error))
            return
        if was_incomplete or not self.diagnosis["ready"]:
            return self.show_repair()
        window.notice.set("正在核对链接清单、文件摘要和服务器预算…")
        def ready(review):
            self.populate(link)
            if not self.diagnosis["ready"]:
                window.notice.set("预检期间有文件缺失，请先修复清单。")
                return
            report, spec = review["report"], review["spec"]
            if report["state"] == "blocked":
                if spec["software"] == "python-trusted" and report["reason"] == "adapter_disabled":
                    window.notice.set("本机双角色示例不开放任意代码。隔离测试请由管理员在启动中心启用可信 Python，"
                                      "使用「管理端和服务」启动，随后在「项目设置」核对版本。")
                    return
                tip = "请到「项目设置 → 暂存估算」核对。" if "scratch" in report["reason"] else ""
                window.notice.set(explain(report["reason"]) + f"。最低暂存 {report['minimum_scratch_mb']} MB。" + tip)
                return
            why = explain(report["reason"]) or "当前预算可用"
            plan = review["scratch_plan"]
            budget = f"暂存申请 {plan['requested_mb']} MB，最低 {report['minimum_scratch_mb']} MB。"
            if "peer_capacity" in report:
                budget += "\n将向获准的互助节点 " + spec["params"]["peer"] + " 发送模型数值。"
                budget += f"\n本次申请    CPU {report['requested']['cpu']} · 内存 {report['requested']['ram_mb']} MB"
                peer = report["peer_capacity"]
                if peer["offered"]:
                    parts = [peer_offer_text(kind,peer["offered"],peer["available"]) for kind in ("compute","storage")]
                    label = "对方可用 / 上限" if peer["available"] is not None else "对方额度"
                    budget += f"\n{label}    " + " · ".join(parts)
                if peer["reason"] and peer["reason"] != report["reason"]:
                    budget += "\n" + explain(peer["reason"])
                if report["state"] == "waiting":
                    budget += "\n仍可排队。若要修改额度，先取消本次提交并打开项目设置。"
            if plan["shortfall_mb"]:
                budget += "\n预留日志和结果的空间可能不足，建议先到项目设置估算。"
            question = (f"{spec['software']} {spec['version']}   ·   {report['file_count']} 个文件   ·   "
                        f"{size_text(report['input_bytes'])}\n{why}\n{budget}\n"
                        f"结果和错误日志将回到 {RESULTS} 下的独立任务目录。\n"
                        "请核对列表，确认本地修改已保存、文件和适配脚本可信。现在提交？")
            if not messagebox.askyesno("确认链接任务", question, parent=self, default="no"):
                window.notice.set("尚未提交。")
                return
            if self.link is not link or window.client is not link.client:
                return
            key = str(uuid.uuid4())
            window.destinations.set(key, project=str(link.root), result=str(link.result_dir),
                                    quota=review["quota"], auto=True, linked=True, software=spec["software"])
            self.identifier = key
            self.paint(1)
            self.detail.set("重新核对输入并按清单上传，断线时可用原任务编号恢复。")
            def failed(reason):
                window.notice.set(reason)
                self.detail.set(reason)
                self.paint(1, True)
                if not (link.client.state / "jobs" / (key + ".json")).exists():
                    window.destinations.discard_attempt(key)
                    self.identifier = None
            window.background("submit", lambda: link.submit(reviewed=review, job_id=key),
                              lambda _: window.notice.set("任务已提交，正在跟踪执行状态。"), failed)
        window.background("submit", link.inspect, ready)

    def refresh(self):
        self.update_actions()
        self.history_rows()
        if self.link and self.identifier and (hint := self.window.download_hint(self.identifier)):
            self.paint(4)
            self.detail.set(self.identifier[:8] + "   ·   " + hint)
            p = self.window.transfer
            if p and p["total_bytes"]:
                self.transfer_bar["value"] = 100 * p["ready_bytes"] / p["total_bytes"]
                self.transfer_bar.grid()
            else:
                self.transfer_bar.grid_remove()
            return
        self.transfer_bar.grid_remove()
        if not self.link or not self.identifier:
            return
        key, window = self.identifier, self.window
        item = window.destinations.items.get(key, {})
        job = window.jobs.get(key)
        if item.get("delivered"):
            failed = item.get("delivery_state") in {"failed", "interrupted"}
            self.paint(4 if failed else 5, failed)
            self.detail.set(("求解失败。报错文件已取回，请检查 stderr.log 和 scs-error.json。" if failed
                             else "回传完成，全部交付文件校验通过。") + "   " + RESULTS + "/" + key)
        elif key in window.failed:
            self.paint(4, True)
            self.detail.set(window.failed[key])
        elif job:
            state = job["state"]
            self.paint({"uploading": 1, "queued": 2, "running": 3}.get(state, 4),
                       state in {"failed", "interrupted", "expired", "canceled"})
            if state == "uploading":
                total = sum(e["size"] for e in job["inputs"])
                hint = f"已上传 {size_text(sum(job.get('upload_offsets', [])))} / {size_text(total)}"
            elif state == "queued":
                hint = queue_hint(job)
            elif state in {"completed", "returning"}:
                hint = "等待取回或正在校验，已有断点请查看「断线恢复」。"
            else:
                hint = window.hint(job) or explain(job.get("reason"))
            self.detail.set(key[:8] + "   ·   " + hint)

    def locate(self):
        self.window.locate_result(self.identifier)

    def results(self):
        try:
            folder = self.window.client.job(self.identifier).local_result_dir()
            os.startfile(folder)
        except (OSError, Problem) as error:
            self.window.notice.set(error_text(error))

    def review(self):
        job = self.window.client.job(self.identifier)
        link = self.link
        data = self.window.destinations.items[self.identifier]
        def create():
            settings = link.settings()
            path = job.copy_local_model(link.root, local_quota_mb=data["quota"])
            return path, settings
        def opened(result):
            path, settings = result
            self.pending_copy = path, settings
            self.use_copy.pack(side="right", padx=6)
            self.window.notice.set("副本已核验。编辑、保存并关闭后可点「用副本作输入」再提交。")
            self.detail.set(str(path))
            open_document(self, path, data.get("version", ""))
        self.window.background("submit", create, opened)

    def adopt(self):
        if not self.pending_copy:
            return
        path, settings = self.pending_copy
        if not messagebox.askyesno("更新下次任务的入口",
                                    f"{path.name}\n请确认已保存并关闭副本。将保留原始文件、结果和资源设置。"
                                    "\n请核对模型相对引用的依赖文件。仅更换入口，不会提交。继续？",
                                    parent=self, default="no"):
            return
        try:
            self.link.use_model_copy(path, expected=settings)
            self.pending_copy = None
            self.use_copy.pack_forget()
            self.populate(self.link)
            self.window.notice.set("已切换至复查副本。请核对清单，再点「检查并提交…」创建新任务。")
        except (Problem, OSError) as exc:
            self.window.notice.set(error_text(exc))
