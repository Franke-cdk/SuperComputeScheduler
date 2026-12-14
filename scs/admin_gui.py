"""Native admin console. All authority is checked by the same public API."""
from __future__ import annotations

import math
import queue
import threading
import tkinter as tk
from tkinter import ttk

from .admin_review import LABELS, ReviewPanel
from .desktop import clock, display_order, explain, queue_hint, state_text
from .gui import theme
from .surface import Rail, ResourceStrip, FONT, INK, SOFT

HEADINGS = dict(alias="用户", role="角色", max_running="并发 · 已用/上限", scratch_mb="暂存 MB · 已用/上限",
                priority="优先级", weight="权重", software="软件", version="版本", enabled="状态", interactive="交互",
                licenses="许可申请", name="任务", state="状态 / 顺位", reason="进度与说明", start="实际 / 预计开始")

CHECKS = {"admin_user_separation": "管理员与普通用户权限", "python_upload_solve_verified_results": "Python 计算与结果校验",
          "real_cpu_neural_training": "CPU 神经网络训练", "queue_and_independent_license_budget": "许可排队",
          "scratch_quota_rejection": "暂存配额拒绝", "real_gui_edit_save_sync_requeue": "真实窗口改参、保存并重新求解"}


def changed(text, original, key):
    try:
        return (float(text) if key == "tick_seconds" else int(text)) != original
    except ValueError:
        return True


class AdminWindow:
    def __init__(self, root, client, *, open_client=None, run_checks=None):
        self.root, self.client = root, client
        theme(root)
        self.checking = self.polling = False
        self.messages = queue.Queue()
        self.closed = False
        self.policy = None
        self.values, self.user_values = {}, {}
        self.user_drafts = {}
        self.transaction = self.preview = None
        root.title("SuperComputeScheduler · 管理员")
        root.geometry(f"{min(1280,max(1010,root.winfo_screenwidth()-80))}x{min(850,max(650,root.winfo_screenheight()-90))}")
        root.minsize(990, 650)
        self.rail = Rail(root,admin=True)
        shell = ttk.Frame(self.rail.body)
        shell.pack(fill="both", expand=True)
        buttons = ttk.Frame(shell)
        buttons.pack(fill="x",padx=16,pady=12)
        ttk.Label(buttons,textvariable=self.rail.title,font=(FONT,16,"bold"),foreground=INK).pack(side="left")
        if open_client:
            ttk.Button(buttons, text="打开普通客户端",style="Action.TButton",command=open_client).pack(side="right")
        ttk.Button(buttons, text="重新读取规则", command=self.reload).pack(side="right",padx=6)
        if run_checks:
            self.check_button = ttk.Button(buttons, text="运行本机验收", command=lambda: self.start_checks(run_checks))
            self.check_button.pack(side="right")
        self.freshness = tk.StringVar()
        ttk.Label(buttons, textvariable=self.freshness, foreground="#9b5412").pack(side="left", padx=6)
        self.metrics = tk.StringVar(value="连接中…")
        self.strip = ResourceStrip(shell,admin=True)
        self.capacity_bars = self.strip.bars
        ttk.Label(shell,textvariable=self.metrics,wraplength=840,foreground=SOFT,font=(FONT,9)).pack(
            anchor="w",padx=19,pady=(3,10))
        self.tabs = tabs = ttk.Notebook(shell,style="Workspace.TNotebook")
        tabs.pack(fill="both", expand=True,padx=16)
        self.rules = ttk.Frame(tabs, padding=12)
        self.users = users = ttk.Frame(tabs, padding=12)
        self.origin = self.rules
        adapters = ttk.Frame(tabs, padding=12)
        tasks = ttk.Frame(tabs, padding=16,style="Card.TFrame")
        self.tasks = tasks
        self.report_tab = report = ttk.Frame(tabs, padding=12)
        for panel, label in ((tasks, "全局任务队列"), (self.rules, "资源与保留规则"), (users, "用户配额"),
                             (adapters, "软件能力"), (report, "本机验收")):
            if panel != report or run_checks:
                tabs.add(panel, text=label)
        self.review = ReviewPanel(tabs, self.apply_preview, lambda: self.tabs.select(self.origin))
        self.rail.attach(self.tabs)
        self.user_table = self.table(users, ("alias", "role", "max_running", "scratch_mb", "weight", "priority"))
        self.user_table.configure(selectmode="browse")
        self.user_table.bind("<<TreeviewSelect>>", self.select_user)
        edit = ttk.Frame(users)
        edit.pack(fill="x", pady=10)
        self.user_alias = tk.StringVar(value="选择用户")
        ttk.Label(edit, textvariable=self.user_alias).grid(row=0, column=0, columnspan=4, sticky="w")
        for index, (key, label) in enumerate((("max_running", "并发数"), ("scratch_mb", "暂存 MB"),
                                              ("weight", "公平份额权重"), ("priority", "优先级 0–100"))):
            self.user_values[key] = tk.StringVar()
            ttk.Label(edit, text=label).grid(row=1, column=index, sticky="w", padx=5)
            ttk.Entry(edit, textvariable=self.user_values[key], width=15).grid(row=2, column=index, padx=5)
        self.preview_user = ttk.Button(edit, text="预览用户配额", command=self.save_user)
        self.preview_user.grid(row=2, column=4, padx=12, sticky="w")
        self.reset_user = ttk.Button(edit, text="撤销此用户修改", command=lambda: self.discard(True))
        self.reset_user.grid(row=2, column=5, sticky="w")
        ttk.Label(users, text="创建用户/轮换凭据仍需停服后 provision-user；此面板不会显示或修改 token。",
                  wraplength=900).pack(anchor="w")
        self.adapter_table = self.table(adapters, ("software", "version", "enabled", "interactive", "licenses"))
        ttk.Label(adapters, text="原创示例已实测。商业软件与 PyTorch/TensorFlow 默认关闭，需管理员配置并分别验收；GPU 分配尚未实现。",
                  wraplength=900).pack(anchor="w", pady=10)
        self.job_stamp = tk.StringVar(value="正在读取全局顺位…")
        ttk.Label(tasks, textvariable=self.job_stamp,style="Card.TLabel",foreground=SOFT).pack(anchor="w", pady=(0, 12))
        self.job_table = self.table(tasks, ("name", "software", "state", "start", "reason"))
        self.job_table.tag_configure("running",foreground="#08786a",background="#eefaf7")
        self.job_table.tag_configure("queued",foreground="#9b5412",background="#fff8e9")
        self.job_table.tag_configure("failed",foreground="#ab3442",background="#fff3f5")
        self.job_table.tag_configure("returning",foreground="#205fd2",background="#f0f6ff")
        self.idle = ttk.Label(self.job_table,text="尚无任务。打开普通客户端，选择项目并提交。",foreground=SOFT,style="Card.TLabel")
        self.report = tk.Text(report, height=12, wrap="word", font=("Microsoft YaHei UI", 10),
                              padx=18, pady=10, spacing3=4, relief="flat", foreground="#19334c")
        self.report.tag_configure("headline", font=("Microsoft YaHei UI", 14, "bold"), foreground="#135fc4")
        self.report.tag_configure("pass", foreground="#08786a")
        self.report.tag_configure("error", foreground="#a53122")
        self.report.pack(fill="both", expand=True)
        self.show_report({"说明": "验收只使用虚构示例和本机测试队列。运行前请结束本机测试中的编辑/计算任务；不会接入其他服务。"})
        self.notice = tk.StringVar(value="正在验证管理员权限…")
        ttk.Label(shell, textvariable=self.notice, wraplength=840,foreground=SOFT,font=(FONT,9)).pack(anchor="w", padx=18,pady=8)
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.message_timer = root.after(100, self.pump)
        self.reload()
        self.poll_timer = root.after(100, self.poll)

    @staticmethod
    def table(parent, columns):
        box = ttk.Frame(parent)
        box.pack(fill="both", expand=True)
        table = ttk.Treeview(box, columns=columns, show="headings", height=3)
        for key in columns:
            table.heading(key, text=HEADINGS[key], anchor="w")
            table.column(key, width=240 if key == "reason" else 130, minwidth=50)
        table.pack(side="left", fill="both", expand=True)
        scroll = ttk.Scrollbar(box, orient="vertical", command=table.yview)
        scroll.pack(side="right", fill="y")
        table.configure(yscrollcommand=scroll.set)
        return table

    def background(self, action, kind="notice"):
        def run():
            try:
                self.messages.put((kind, action()))
            except Exception as error:
                code = getattr(error, "code", "request_failed")
                if kind == "report":
                    self.messages.put(("report", {"status": "failed", "error": code}))
                elif kind in {"policy", "preview", "applied"}:
                    self.messages.put(("policy_error", (kind, code)))
                else:
                    self.messages.put(("poll_error" if kind == "snapshot" else "notice", explain(code)))
        threading.Thread(target=run, daemon=True).start()

    def start_checks(self, action):
        if self.checking:
            return
        self.checking = True
        self.check_button.state(["disabled"])
        self.tabs.select(self.report_tab)
        self.show_report({"status": "running", "说明": "正在执行真实案例，请等待。"})
        self.notice.set("本机验收运行中…")
        self.background(action, "report")

    def reload(self):
        if self.transaction:
            return
        self.transaction = "policy"
        self.background(lambda: (self.client.admin_policy(), self.client.catalog()), "policy")

    def remember_user(self):
        alias = self.user_alias.get()
        if self.policy and alias in self.policy["users"]:
            self.user_drafts[alias] = {k: v.get() for k, v in self.user_values.items()
                                       if changed(v.get(), self.policy["users"][alias][k], k)}

    def discard(self, user=False):
        if self.transaction or not self.policy:
            return
        if user:
            alias = self.user_alias.get()
            if alias not in self.policy["users"]:
                self.notice.set("请先选择一个用户。")
                return
            self.user_drafts.pop(alias, None)
            for key, var in self.user_values.items():
                var.set(str(self.policy["users"][alias][key]))
        else:
            for (section, key), var in self.values.items():
                var.set(str(self.policy[section][key]))
        self.preview = None
        self.review.reset()
        self.notice.set("已撤销本机未应用的修改，恢复为上次读取的数值。服务器规则未改变。")

    def render_policy(self, policy, catalog):
        # Reload current server values while keeping only edits relative to the old baseline.
        keep = {pair: var.get() for pair, var in self.values.items()
                if self.policy and changed(var.get(), self.policy[pair[0]][pair[1]], pair[1])}
        self.remember_user()
        selected = self.user_alias.get()
        self.user_drafts = {k: values for k, values in self.user_drafts.items() if k in policy["users"] and values}
        self.policy = policy
        self.preview = None
        self.review.reset()
        self.freshness.set("")
        for widget in self.rules.winfo_children():
            widget.destroy()
        self.values.clear()
        for col, section in enumerate(("capacity", "licenses", "policy")):
            group = ttk.Frame(self.rules,style="Card.TFrame",padding=(14,12))
            group.grid(row=0, column=col, sticky="nsew", padx=5)
            self.rules.columnconfigure(col, weight=1)
            group.columnconfigure(0, weight=1)
            ttk.Label(group,text={"capacity":"可调度容量","licenses":"许可预算","policy":"运行与清理"}[section],
                      style="Title.TLabel").grid(row=0,column=0,columnspan=2,sticky="w",pady=(0,9))
            for row, (key, value) in enumerate(policy[section].items(),1):
                var = tk.StringVar(value=keep.get((section, key), str(value)))
                self.values[section, key] = var
                ttk.Label(group, text=LABELS.get(key, key) if section != "licenses" else key,style="Card.TLabel",
                          foreground=SOFT).grid(row=row,column=0,sticky="w",pady=3)
                ttk.Entry(group,textvariable=var,width=8,state="disabled" if section=="capacity"
                          and key in {"gpu","vram_mb"} else "normal").grid(row=row,column=1,padx=3,pady=2)
        actions = ttk.Frame(self.rules)
        actions.grid(row=1, column=0, columnspan=3, sticky="w", pady=12)
        self.preview_rules = ttk.Button(actions,text="预览规则变更",style="Action.TButton",command=self.save_rules)
        self.preview_rules.pack(side="left")
        self.reset_rules = ttk.Button(actions, text="撤销本页修改", command=self.discard)
        self.reset_rules.pack(side="left", padx=10)
        ttk.Label(self.rules, text="预览会核对已预留资源、排队需求和时限。确认应用后生效。\n暂存按任务预算接纳并轮询检查，尚非文件系统硬配额。",
                  wraplength=880).grid(row=2, column=0, columnspan=3, sticky="w")
        self.user_table.delete(*self.user_table.get_children())
        for alias, user in policy["users"].items():
            self.user_table.insert("", "end", iid=alias, values=self.user_row(policy, alias))
        self.user_alias.set("选择用户")
        for var in self.user_values.values():
            var.set("")
        if selected in policy["users"]:
            self.user_table.selection_set(selected)
            self.select_user()
        self.adapter_table.delete(*self.adapter_table.get_children())
        for adapter in catalog:
            self.adapter_table.insert("", "end", values=(adapter["id"], adapter["version"], "已启用" if adapter["enabled"] else "未启用",
                "支持" if adapter["interactive"] else "关闭", "、".join(f"{k} × {v}" for k, v in adapter["licenses"].items()) or "无"))
        self.notice.set("已读取最新规则，保留了本机未应用的改动。请重新预览并核对新旧值。" if keep or self.user_drafts
                        else "管理员授权已验证，已读取服务器规则。")
        if self.tabs.select() == str(self.review.frame):
            self.tabs.select(self.origin)

    @staticmethod
    def user_row(policy, alias):
        user = policy["users"][alias]
        usage = policy.get("usage", {}).get(alias, {})
        return (alias, "管理员" if user["role"] == "admin" else "普通用户",
                f"{usage.get('running', '—')} / {user['max_running']}",
                f"{usage.get('scratch_reserved_mb', '—')} / {user['scratch_mb']}", user["weight"], user["priority"])

    def select_user(self, *_):
        selected = self.user_table.selection()
        if selected and self.policy and selected[0] != self.user_alias.get():
            self.remember_user()
            alias = selected[0]
            self.user_alias.set(alias)
            for key, var in self.user_values.items():
                var.set(self.user_drafts.get(alias, {}).get(key, str(self.policy["users"][alias][key])))

    def patch(self, alias=None):
        if alias is not None:
            if alias != self.user_alias.get():
                raise ValueError("所选用户已改变，请重新预览。")
            fields = {key: int(var.get()) for key, var in self.user_values.items()}
            changes = {k: v for k, v in fields.items() if v != self.policy["users"][alias][k]}
            return {"users": {alias: changes}} if changes else {}
        patch = {}
        for (section, key), var in self.values.items():
            current = float(var.get()) if key == "tick_seconds" else int(var.get())
            if key == "tick_seconds" and not math.isfinite(current):
                raise ValueError()
            if current != self.policy[section][key]:
                patch.setdefault(section, {})[key] = current
        return patch

    def save_rules(self):
        self.request_preview()

    def save_user(self):
        alias = self.user_alias.get()
        if not self.policy or alias not in self.policy["users"]:
            self.notice.set("请先选择一个用户。")
            return
        self.request_preview(alias)

    def request_preview(self, alias=None):
        if self.transaction or not self.policy:
            return
        self.preview = None
        self.review.reset()
        self.origin = self.users if alias is not None else self.rules
        if not self.policy.get("revision"):
            self.notice.set("当前服务端不支持变更预览，请更新服务端后重新读取规则。")
            return
        try:
            patch = self.patch(alias)
        except ValueError:
            self.notice.set("请填入有效整数。只有调度间隔可以填小数。")
            return
        if not patch:
            self.notice.set("此页没有数值变化，无需应用。")
            return
        revision = self.policy["revision"]
        self.transaction = "preview"
        self.notice.set("正在检查配额、队列和清理时间，尚未写入…")
        self.background(lambda: (alias, patch, self.client.preview_policy(patch, expected_revision=revision)), "preview")

    def apply_preview(self):
        if self.transaction or not self.preview:
            return
        alias, patch, review = self.preview
        try:
            unchanged = self.patch(alias) == patch
        except ValueError:
            unchanged = False
        if not unchanged:
            self.preview = None
            self.review.reset("表单已变动。请返回修改，重新预览。")
            self.notice.set("未应用任何改动。")
            return
        self.transaction = "applied"
        self.review.apply_button.state(["disabled"])
        self.notice.set("重新核对规则和任务，正在应用…")
        self.background(lambda: (alias, patch, self.client.apply_policy(patch, review["preview_id"])), "applied")

    def applied(self, alias, patch, result):
        self.preview = None
        self.policy["revision"] = result["revision"]
        if alias is not None:
            self.policy["users"][alias].update(patch["users"][alias])
            if self.user_alias.get() == alias:
                self.remember_user()
            else:
                draft = self.user_drafts.get(alias, {})
                self.user_drafts[alias] = {k: v for k, v in draft.items() if changed(v, self.policy["users"][alias][k], k)}
            self.user_table.item(alias, values=self.user_row(self.policy, alias))
        else:
            for section, fields in patch.items():
                self.policy[section].update(fields)
        self.review.reset("变更已应用。再次修改时请重新预览。")
        self.tabs.select(self.origin)
        self.freshness.set("")
        self.notice.set("已应用预览中的改动。其他页面的未保存内容已保留。")

    def show_report(self, value):
        self.report.configure(state="normal")
        self.report.delete("1.0", "end")
        titles = {"running": "正在检查本机实验室…", "passed": "本机验收通过", "partial": "部分通过 · 交互桌面不可用",
                  "failed": "验收未完成"}
        self.report.insert("end", titles.get(value.get("status"), "准备验收") + "\n", "headline")
        if value.get("说明"):
            self.report.insert("end", value["说明"] + "\n")
        for key, item in value.get("checks", {}).items():
            info = item if isinstance(item, dict) else {}
            status = info.get("status", item)
            detail = ""
            if "accuracy" in info:
                detail = f"    准确率 {info['accuracy']:.1%}    损失 {info['loss']:.6g}"
            elif "center_grid_value" in info:
                detail = f"    长度 {info['length']}    中心网格值 {info['center_grid_value']:.6g}"
            elif "observed_reason" in info:
                detail = "    " + explain(info["observed_reason"])
            passed = status == "passed"
            self.report.insert("end", ("通过    " if passed else "跳过    ") + CHECKS.get(key, key) + detail + "\n",
                               "pass" if passed else "error")
        if value.get("error"):
            self.report.insert("end", explain(value["error"]) + "\n", "error")
        self.report.insert("end", "\n本机示例仅验证 CPU 与原创编辑器。商业软件、GPU 和跨机部署另行验收。")
        self.report.configure(state="disabled")

    def poll(self):
        if self.closed:
            return
        if not self.polling:
            self.polling = True
            self.background(lambda: (self.client.admin_policy(), self.client.resources(), self.client.queue()), "snapshot")
        self.poll_timer = self.root.after(2000, self.poll)

    def pump(self):
        if self.closed:
            return
        try:
            while True:
                kind, data = self.messages.get_nowait()
                if kind in {"policy", "preview", "applied", "policy_error"}:
                    self.transaction = None
                if kind == "policy":
                    self.render_policy(*data)
                elif kind == "preview":
                    report = data[2]
                    self.preview = data if report["applicable"] else None
                    self.review.show(report)
                    self.tabs.select(self.review.frame)
                    self.notice.set("请核对影响后确认应用。" if self.preview else "规则尚未修改，请按提示调整数值。")
                elif kind == "applied":
                    self.applied(*data)
                elif kind == "policy_error":
                    operation, code = data
                    message = explain(code)
                    if operation == "applied" and code == "connection_unavailable":
                        message = "应用结果未确认，请重新读取规则后核对实际值。"
                    self.preview = None
                    self.review.reset(message)
                    self.notice.set(message)
                elif kind == "report":
                    self.checking = False
                    self.check_button.state(["!disabled"])
                    self.show_report(data)
                    self.notice.set({"passed": "验收通过", "partial": "部分项目已跳过", "failed": "请查看验收页的提示"}.get(data.get("status"), ""))
                elif kind == "snapshot":
                    self.polling = False
                    latest, resources, jobs = data
                    if self.policy:
                        self.policy["usage"] = latest.get("usage", {})
                        self.freshness.set("规则已更新，请重新读取" if latest.get("revision") != self.policy.get("revision") else "")
                    for alias in self.user_table.get_children():
                        if alias in latest["users"]:
                            self.user_table.item(alias, values=self.user_row(latest, alias))
                    self.strip.render(resources,jobs)
                    self.rail.sync()
                    licenses = "   ".join(f"{key} {v['reserved']}/{v['capacity']}"
                                          for key, v in resources["licenses"].items() if v["capacity"]) or "无"
                    self.metrics.set(f"许可预算   {licenses}      ·      由管理员配置，厂商实时用量请另行核对      ·      GPU / 显存未接入")
                    if jobs:
                        self.idle.place_forget()
                    else:
                        self.idle.place(relx=.5,rely=.5,anchor="center")
                    old = set(self.job_table.get_children())
                    stamp = clock(jobs[0]["eta"]["updated"] if jobs else resources.get("updated"))
                    self.job_stamp.set(f"运行 {sum(j['state']=='running' for j in jobs)}   排队 {sum(j['state']=='queued' for j in jobs)}"
                                       f"   ·   资源与申报时长粗估，顺位可能变化   ·   {stamp} 更新")
                    for index, job in enumerate(sorted(jobs, key=display_order)):
                        queued = job["state"] == "queued"
                        start = job["eta"].get("estimated_start") if queued else job.get("started")
                        when = "待定" if queued and not start else ("约 " if queued else "") + clock(start)
                        values = (job["name"], job["software"], state_text(job), when,
                                  queue_hint(job) if queued else explain(job.get("reason")))
                        if job["id"] in old:
                            old.remove(job["id"])
                            self.job_table.item(job["id"], values=values,tags=(job["state"],))
                            if self.job_table.index(job["id"]) != index:
                                self.job_table.move(job["id"], "", index)
                        else:
                            self.job_table.insert("", index, iid=job["id"], values=values,tags=(job["state"],))
                    for key in old:
                        self.job_table.delete(key)
                elif kind == "poll_error":
                    self.polling = False
                    self.strip.clear()
                    self.metrics.set("暂时无法刷新 · " + data)
                else:
                    self.notice.set(str(data))
        except queue.Empty:
            pass
        self.message_timer = self.root.after(100, self.pump)

    def close(self):
        self.closed = True
        self.root.after_cancel(self.poll_timer)
        self.root.after_cancel(self.message_timer)
        self.root.destroy()
