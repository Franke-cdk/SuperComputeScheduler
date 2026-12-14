"""Read-only review of a policy patch before an administrator applies it."""
import tkinter as tk
from tkinter import ttk

from .desktop import explain


LABELS = {"cpu": "CPU 核份额", "ram_mb": "RAM MB", "gpu": "GPU（暂不可调度）", "vram_mb": "VRAM MB",
          "scratch_mb": "暂存 MB", "retention_seconds": "完成后保留秒数", "upload_ttl_seconds": "上传过期秒数",
          "tick_seconds": "调度间隔（秒）", "max_files": "文件数上限", "max_job_seconds": "任务时限秒数",
          "max_interactive_sessions": "交互会话数", "max_running": "用户并发数", "priority": "优先级",
          "weight": "公平份额权重"}


def field_name(change):
    key = change["field"]
    if change["section"] == "licenses":
        return "许可预算 · " + key
    prefix = f"用户 {change['user']} · " if change.get("user") else ""
    return prefix + LABELS.get(key, key)


def value_text(key, value):
    if key.endswith("_seconds") and value >= 60:
        for unit, seconds in (("天", 86400), ("小时", 3600), ("分钟", 60)):
            if value % seconds == 0:
                return f"{value}（{int(value / seconds)} {unit}）"
    return str(value)


def warnings(report):
    impact = report["impact"]
    if impact["retention_shortened"]:
        yield f"已有 {impact['retention_shortened']} 项任务的暂存保留期会缩短。"
    if impact["retention_due"]:
        yield f"其中 {impact['retention_due']} 项已到新清理时间，含 {impact['unclaimed_due']} 项待取回结果。请先取回所需文件。"
    if impact["upload_shortened"]:
        yield f"{impact['upload_shortened']} 项上传的有效期会缩短，已有 {impact['upload_due']} 项达到新清理时间。"
    if impact["runtime_shortened"]:
        yield f"{impact['runtime_shortened']} 项运行中的任务时限会缩短，已有 {impact['runtime_due']} 项超过新时限，可能被停止。"
    if impact["over_concurrency"]:
        yield f"当前运行数比新并发上限多 {impact['over_concurrency']} 项。已有任务会继续，后续任务等待空位。"
    for change in report["changes"]:
        field, value = change["field"], change["after"]
        if change["section"] == "capacity" and field in {"cpu", "ram_mb", "scratch_mb"} and value < (64 if field == "ram_mb" else 1):
            yield "此容量不足以接纳新任务。"
        if change["section"] == "licenses" and not value:
            yield f"需要 {field} 许可的任务将无法提交。"
        if field == "max_files" and value < change["before"]:
            yield "文件数限制也用于收集结果，请确认现有任务的输出文件数量。"


class ReviewPanel:
    def __init__(self, tabs, apply, back):
        self.frame = ttk.Frame(tabs, padding=12)
        tabs.add(self.frame, text="变更预览")
        buttons = ttk.Frame(self.frame)
        buttons.pack(side="bottom", fill="x", pady=(10, 0))
        self.apply_button = ttk.Button(buttons, style="Action.TButton", text="确认应用", command=apply)
        self.apply_button.pack(side="left")
        ttk.Button(buttons, text="返回修改", command=back).pack(side="left", padx=10)
        ttk.Label(buttons, text="仅应用本页列出的改动。应用时将重新核对最新任务和规则。").pack(side="left")
        self.text = tk.Text(self.frame, wrap="word", font=("Microsoft YaHei UI", 10), height=9, width=70,
                            padx=14, pady=10, spacing3=5, relief="flat", foreground="#19334c")
        scroll = ttk.Scrollbar(self.frame, command=self.text.yview)
        scroll.pack(side="right", fill="y")
        self.text.configure(yscrollcommand=scroll.set)
        self.text.pack(fill="both", expand=True)
        self.text.tag_configure("title", font=("Microsoft YaHei UI", 13, "bold"), foreground="#135fc4")
        self.text.tag_configure("ok", foreground="#08786a")
        self.text.tag_configure("warning", foreground="#9b5412")
        self.text.tag_configure("blocked", foreground="#a53122")
        self.reset()

    def reset(self, notice="请在「资源与保留规则」或「用户配额」页修改数值，点击预览按钮。"):
        self.apply_button.configure(text="确认应用")
        self.apply_button.state(["disabled"])
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.text.insert("end", notice, "title")
        self.text.configure(state="disabled")

    def show(self, report):
        self.reset(f"共 {len(report['changes'])} 项改动    ·    尚未写入\n")
        self.text.configure(state="normal")
        for item in report["blockers"]:
            self.text.insert("end", f"无法应用    {field_name(item)} 至少需要 {item['minimum']}，"
                             f"当前填写 {item['requested']}。{explain(item['code'])}\n", "blocked")
        for text in warnings(report):
            self.text.insert("end", "注意    " + text + "\n", "warning")
        for change in report["changes"]:
            old, new = (value_text(change["field"], change[k]) for k in ("before", "after"))
            self.text.insert("end", f"{field_name(change)}      {old}    →    {new}\n")
        if report["applicable"]:
            urgent = any(report["impact"][key] for key in ("retention_due", "upload_due", "runtime_due"))
            if urgent:
                self.text.insert("end", "应用后，下一次调度检查就可能清理服务器文件或中止超时任务。\n", "blocked")
                self.apply_button.configure(text="确认应用并接受上述影响")
            else:
                self.text.insert("end", "当前预留与排队需求检查通过。\n", "ok")
            self.apply_button.state(["!disabled"])
        self.text.configure(state="disabled")
