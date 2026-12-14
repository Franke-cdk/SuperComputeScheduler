"""Windows startup checklist. Explicit launch only, with a shareable static-code summary."""
import json
import os
import tkinter as tk
from tkinter import ttk

from .doctor import LABELS, LIMITS, MESSAGES, ROOT, TITLES, diagnose

INK = "#122b44"
BLUE = "#135fc4"
MUTED = "#52677c"
COLOURS = {"pass": "#08786a", "warn": "#8b5718", "fail": "#ae342b", "skip": MUTED}
FONT = "Microsoft YaHei UI"


class SetupWindow:
    def __init__(self, root, report):
        self.root = root
        self.requested = False
        root.title("SuperComputeScheduler · 启动检查")
        root.geometry("910x555")
        root.minsize(810, 525)
        root.configure(bg="#f1f5f9")
        header = tk.Frame(root, bg=INK, padx=21, pady=13)
        header.pack(fill="x")
        tk.Label(header, text="SuperComputeScheduler    /    启动检查", font=(FONT, 16, "bold"),
                 fg="white", bg=INK).pack(anchor="w")
        tk.Label(header, text=LIMITS, font=(FONT, 10), fg="#bde6ed", bg=INK).pack(anchor="w", pady=(4, 0))
        self.headline = tk.Label(root, anchor="w", font=(FONT, 13, "bold"), bg="#f1f5f9")
        self.headline.pack(fill="x", padx=20, pady=(11, 7))
        bottom = tk.Frame(root, bg="#f1f5f9")
        bottom.pack(side="bottom", fill="x", padx=20, pady=(4, 13))
        self.note = tk.Label(bottom, anchor="w", font=(FONT, 10), bg="#f1f5f9", fg=MUTED, wraplength=760)
        self.note.pack(fill="x", pady=7)
        bar = tk.Frame(bottom, bg="#f1f5f9")
        bar.pack(fill="x")
        self.recheck = ttk.Button(bar, text="重新检查", command=lambda: self.render(diagnose()), padding=(10, 7))
        self.copy = ttk.Button(bar, text="复制脱敏摘要", command=self.copy_codes, padding=(10, 7))
        self.guide = ttk.Button(bar, text="打开离线图解", command=self.open_guide, padding=(10, 7))
        for button in (self.recheck, self.copy, self.guide):
            button.pack(side="left", padx=(0, 9))
        self.start = tk.Button(bar, text="启动管理员和客户端", command=self.launch, padx=15, pady=6, relief="flat",
                               bg=BLUE, fg="white", activebackground="#104f9f", activeforeground="white",
                               disabledforeground="#bde6ed", font=(FONT, 10, "bold"))
        self.start.pack(side="right")
        table = tk.Frame(root, bg="white", padx=14, pady=6)
        table.pack(fill="both", expand=True, padx=20)
        table.columnconfigure(2, weight=1)
        self.cells = {}
        for idx, (key, label) in enumerate(TITLES.items()):
            table.rowconfigure(idx, weight=1)
            tk.Label(table, text=label, font=(FONT, 10, "bold"), bg="white", fg=INK).grid(row=idx, column=0, sticky="w")
            status = tk.Label(table, bg="white", font=(FONT, 10, "bold"))
            status.grid(row=idx, column=1, padx=17, sticky="w")
            help_text = tk.Label(table, justify="left", anchor="w", wraplength=580, font=(FONT, 10), fg=INK, bg="white")
            help_text.grid(row=idx, column=2, sticky="w")
            self.cells[key] = status, help_text
        self.render(report)

    def render(self, report):
        self.report = report
        for row in report["checks"]:
            status, message = self.cells[row["check"]]
            status.configure(text=LABELS[row["status"]], fg=COLOURS[row["status"]])
            message.configure(text=MESSAGES[row["code"]][1])
        ready = report["ready"]
        self.start.configure(state="normal" if ready else "disabled")
        self.guide.state(["!disabled" if os.name == "nt" and (ROOT / "docs" / "local-lab.html").is_file() else "disabled"])
        failed = sum(row["status"] == "fail" for row in report["checks"])
        self.headline.configure(text="启动检查通过，可以尝试打开本机实验室" if ready else f"有 {failed} 项需要处理，请修复后重新检查",
                                fg=COLOURS["pass" if ready else "fail"])
        self.note.configure(text="如果管理员窗口已打开，请回到该窗口，点击「打开普通客户端」。"
                            if ready else "如需协助，可复制脱敏摘要。请勿发送本机配置、凭据或项目文件。")

    def copy_codes(self):
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(json.dumps(self.report, ensure_ascii=True))
            self.note.configure(text="已复制检查项和状态代码。摘要不含目录、设备信息、账户或凭据。")
        except tk.TclError:
            self.note.configure(text="暂时无法复制。可在源码目录运行 python -m scs doctor --json 查看状态代码。")

    def open_guide(self):
        try:
            os.startfile(ROOT / "docs" / "local-lab.html")
        except (OSError, AttributeError):
            self.note.configure(text="请用浏览器打开源码包内的 docs/local-lab.html。")

    def launch(self):
        if self.report["ready"]:
            self.requested = True
            self.root.destroy()


def show(report):
    root = tk.Tk()
    window = SetupWindow(root, report)
    root.mainloop()
    return window.requested
