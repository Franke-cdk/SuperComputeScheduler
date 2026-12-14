"""Native client for authenticated, live owned-window pixels and input."""
from __future__ import annotations

import base64
import queue
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

from .desktop import error_text, explain


class SessionViewer:
    def __init__(self, parent, job, descriptor, model_dir, notify=None, queued=None, quota=4096):
        self.job, self.descriptor = job, descriptor
        self.model_dir = Path(model_dir)
        self.queued, self.quota = queued, quota
        self.finished = False
        self.saved_note = ""
        self.notify = notify or (lambda text: None)
        self.stop = threading.Event()
        self.events, self.messages = queue.Queue(), queue.Queue()
        self.window_id = max(descriptor["windows"], key=lambda w: w["width"] * w["height"])["window"]
        self.busy = False
        self.last_motion = 0
        self.can_control = descriptor["can_control"]
        self.last_input_error = None
        self.top = tk.Toplevel(parent)
        self.top.title("SuperComputeScheduler · live application session")
        self.top.geometry(f"940x{min(700, max(560, parent.winfo_screenheight()-100))}")
        self.top.minsize(740, 560)
        shell = ttk.Frame(self.top, padding=12)
        shell.pack(fill="both", expand=True)
        ttk.Label(shell, text="实时编辑 · 任务窗口", font=("Segoe UI", 17, "bold")).pack(anchor="w")
        tip = ("点 Length，按 Ctrl+A 后输入 2.0，再点「保存并排队求解」。" if descriptor.get("select_all")
               else "鼠标与键盘操作发送至当前任务窗口。")
        ttk.Label(shell, text=tip + "编辑期间持续占用资源和许可。", wraplength=900).pack(anchor="w", pady=6)
        bar = ttk.Frame(shell)
        bar.pack(fill="x", pady=6)
        self.window_choice = ttk.Combobox(bar, state="readonly", width=14)
        self.window_choice.pack(side="left", padx=(0, 8))
        self.window_choice.bind("<<ComboboxSelected>>", self.select_window)
        ttk.Button(bar, text="接管控制", command=self.take_control).pack(side="left", padx=4)
        self.save_button = ttk.Button(bar, text="保存版本到本机", command=lambda: self.save(False))
        self.save_button.pack(side="left", padx=4)
        self.solve_button = ttk.Button(bar, text="保存并排队求解", command=lambda: self.save(True))
        self.solve_button.pack(side="left", padx=4)
        ttk.Button(bar, text="关闭画面", command=self.close).pack(side="right")
        panel = ttk.Frame(shell)
        panel.pack(fill="both", expand=True)
        panel.rowconfigure(0, weight=1)
        panel.columnconfigure(0, weight=1)
        self.canvas = tk.Canvas(panel, background="#172132", highlightthickness=0, takefocus=True)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        vertical = ttk.Scrollbar(panel, orient="vertical", command=self.canvas.yview)
        vertical.grid(row=0, column=1, sticky="ns")
        horizontal = ttk.Scrollbar(panel, orient="horizontal", command=self.canvas.xview)
        horizontal.grid(row=1, column=0, sticky="ew")
        self.canvas.configure(xscrollcommand=horizontal.set, yscrollcommand=vertical.set)
        self.image_item = self.canvas.create_image(0, 0, anchor="nw")
        self.photo = None
        self.canvas.bind("<ButtonPress-1>", lambda event: self.pointer(event, "down"))
        self.canvas.bind("<ButtonRelease-1>", lambda event: self.pointer(event, "up"))
        self.canvas.bind("<B1-Motion>", lambda event: self.pointer(event, "move"))
        self.canvas.bind("<ButtonPress-3>", lambda event: self.pointer(event, "right"))
        self.canvas.bind("<KeyPress>", self.key)
        self.status = tk.StringVar(value="正在连接任务窗口…")
        ttk.Label(shell, textvariable=self.status, wraplength=910).pack(anchor="w", pady=8)
        ttk.Label(shell, text="关闭画面只断开查看。保存并排队后，模型会在本机校验，编辑会话结束。", wraplength=910).pack(anchor="w")
        self.update_windows(descriptor)
        self.top.protocol("WM_DELETE_WINDOW", self.close)
        self.thread = threading.Thread(target=self.network, daemon=True)
        self.thread.start()
        self.top.after(50, self.pump)

    def update_windows(self, descriptor):
        self.descriptor = descriptor
        self.can_control = descriptor["can_control"]
        windows = descriptor["windows"]
        self.window_choice["values"] = ["窗口 " + str(i+1) for i in range(len(windows))]
        if self.window_id not in [item["window"] for item in windows]:
            self.window_id = max(windows, key=lambda item: item["width"] * item["height"])["window"]
        index = next(i for i, item in enumerate(windows) if item["window"] == self.window_id)
        self.window_choice.current(index)

    def select_window(self, _=None):
        self.window_id = self.descriptor["windows"][self.window_choice.current()]["window"]

    def send(self, body):
        if self.busy or not self.can_control or self.stop.is_set():
            self.status.set("当前只读或正在保存，请确认控制权。")
            return
        self.saved_note = ""
        self.events.put({"window": self.window_id, **body})

    def pointer(self, event, action):
        self.canvas.focus_set()
        if not self.photo:
            return
        x, y = int(self.canvas.canvasx(event.x)), int(self.canvas.canvasy(event.y))
        if not 0 <= x < self.photo.width() or not 0 <= y < self.photo.height():
            return
        if action == "move":
            now = time.monotonic()
            if now - self.last_motion < 0.05:
                return
            self.last_motion = now
        self.send({"kind": "pointer", "action": action, "x": x, "y": y, "drag": action == "move"})

    def key(self, event):
        if self.descriptor.get("select_all") and event.keysym.lower() == "a" and getattr(event, "state", 0) & 4:
            self.send({"kind": "key", "key": "SelectAll"})
            return "break"
        navigation = {"BackSpace", "Tab", "Return", "Escape", "Delete", "Home", "End", "Left", "Up", "Right", "Down"}
        if event.keysym in navigation:
            self.send({"kind": "key", "key": event.keysym})
        elif event.char and ord(event.char[0]) >= 32:
            self.send({"kind": "text", "text": event.char})
        else:
            self.status.set("当前支持鼠标、文本和方向键。暂不支持组合快捷键和输入法。")
        return "break"

    def take_control(self):
        def run():
            try:
                self.messages.put(("descriptor", self.job.open_ui(take_control=True)))
            except Exception as error:
                self.messages.put(("status", getattr(error, "code", type(error).__name__)))
        threading.Thread(target=run, daemon=True).start()

    def save(self, solve):
        if self.busy or not self.can_control:
            return
        manual = self.descriptor["save_mode"] == "manual"
        if manual and not messagebox.askyesno("确认已保存", "请先在应用内保存。所有修改都已写入当前任务的模型文件吗？", parent=self.top):
            return
        self.busy = True
        self.save_button.state(["disabled"])
        self.solve_button.state(["disabled"])
        self.status.set("正在保存模型版本并核验本地副本…")
        def run():
            try:
                deadline = time.monotonic() + 5
                while self.events.unfinished_tasks and time.monotonic() < deadline:
                    time.sleep(0.02)
                if self.events.unfinished_tasks or self.last_input_error:
                    from .sdk import ApiError
                    raise ApiError("pending_or_failed_input_verify_window_before_saving", 409)
                revision = self.job.save_model(self.model_dir, confirm_saved_on_disk=manual, local_quota_mb=self.quota)
                if solve:
                    child = self.job.solve_revision(revision["id"])
                    text = "模型已保存，求解任务已排队 · " + child.id[:8]
                    self.stop.set()
                    if self.queued:
                        self.queued(child.id)
                else:
                    text = "本地版本已核验 · " + revision["id"][:8] + "。可继续编辑。"
                self.messages.put(("queued" if solve else "saved", text))
                self.notify(text)
            except Exception as error:
                text = error_text(error)
                self.messages.put(("saved", text))
                self.notify(text)
        threading.Thread(target=run, daemon=True).start()

    def network(self):
        last_descriptor = 0
        while not self.stop.is_set():
            try:
                while not self.events.empty():
                    event = self.events.get_nowait()
                    try:
                        self.job.ui_input(event)
                        self.last_input_error = None
                    except Exception as error:
                        self.last_input_error = getattr(error, "code", type(error).__name__)
                        raise
                    finally:
                        self.events.task_done()
                if time.monotonic() - last_descriptor > 2:
                    descriptor = self.job.open_ui()
                    self.messages.put(("descriptor", descriptor))
                    last_descriptor = time.monotonic()
                frame = self.job.ui_frame(self.window_id)
                self.messages.put(("frame", frame))
            except Exception as error:
                code = getattr(error, "code", type(error).__name__)
                self.messages.put(("status", explain(code) + " · 实时画面不可用"))
                if code in {"interactive_session_not_running", "job_not_found"}:
                    self.stop.set()
                    return
            self.stop.wait(0.35)

    def pump(self):
        try:
            while True:
                kind, data = self.messages.get_nowait()
                if self.finished:
                    continue
                if kind == "frame":
                    self.photo = tk.PhotoImage(data=base64.b64encode(data).decode("ascii"))
                    self.canvas.itemconfigure(self.image_item, image=self.photo)
                    self.canvas.configure(scrollregion=(0, 0, self.photo.width(), self.photo.height()))
                    if not self.busy:
                        self.status.set(self.saved_note or ("实时画面 · 可以编辑" if self.can_control else "只读 · 控制权在另一台设备"))
                elif kind == "descriptor":
                    self.update_windows(data)
                elif kind == "queued":
                    self.finished = True
                    self.status.set(data)
                    if self.queued:
                        self.close()
                        return
                elif kind == "saved":
                    self.saved_note = data
                    self.busy = False
                    self.save_button.state(["!disabled"])
                    self.solve_button.state(["!disabled"])
                    self.status.set(data)
                else:
                    self.status.set(data)
        except queue.Empty:
            pass
        if self.top.winfo_exists():
            self.top.after(50, self.pump)

    def close(self):
        self.stop.set()
        if self.top.winfo_exists():
            self.top.destroy()
