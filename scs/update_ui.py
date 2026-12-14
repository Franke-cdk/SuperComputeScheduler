"""Subscription UI. Downloads never launch by themselves."""
import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from . import __version__
from .surface import BLUE, FONT, INK, SOFT
from .updates import Channel, UpdateError, busy, latest


class UpdateCenter:
    def __init__(self, home):
        self.home = home
        self.root = home.root
        self.panel = None
        self.running = False
        self.ready = None
        self.status = tk.StringVar(self.root,value="未订阅。只向公开仓库请求版本和安装包。")
        self.repo = tk.StringVar(self.root)
        self.pin = tk.StringVar(self.root)
        self.auto = tk.BooleanVar(self.root)
        self.root.after(1600,self.scheduled)

    def scheduled(self):
        self.root.after(6*60*60*1000,self.scheduled)
        try:
            channel = Channel.load()
            if channel and channel.auto and not self.running:
                self.check(channel)
        except Exception:
            self.home.note.set("更新配置无法读取。请打开「软件更新」核对订阅。")

    def fill(self, channel):
        self.repo.set(channel.repo)
        self.pin.set(channel.signer.upper())
        self.auto.set(channel.auto)

    def show(self):
        if self.panel and self.panel.winfo_exists():
            self.panel.lift()
            return
        top = self.panel = tk.Toplevel(self.root)
        top.title("软件更新  ·  GitHub Releases")
        top.transient(self.root)
        top.resizable(False,False)
        body = ttk.Frame(top,padding=(24,18))
        body.pack(fill="both",expand=True)
        ttk.Label(body,text="共享更新源     /     v"+__version__,font=(FONT,15,"bold"),foreground=INK).pack(anchor="w")
        ttk.Label(body,text="导入管理员提供的公开配置，或手动填写。请通过可信渠道核对指纹。",foreground=SOFT).pack(anchor="w",pady=(5,12))
        for title,var in (("GitHub 公开仓库   ·   组织名/仓库名",self.repo),("发布证书指纹   ·   SHA-256",self.pin)):
            ttk.Label(body,text=title,foreground=INK).pack(anchor="w")
            ttk.Entry(body,textvariable=var,width=72).pack(fill="x",pady=(3,10))
        ttk.Checkbutton(body,text="启动中心打开时及每 6 小时自动检查并下载，安装前由我确认",
                        variable=self.auto).pack(anchor="w")
        line = ttk.Frame(body)
        line.pack(fill="x",pady=(15,8))
        for title,action in (("导入配置",self.load),("导出配置",self.export),("保存并检查",self.save),("取消订阅",self.clear),("安装更新",self.install)):
            ttk.Button(line,text=title,command=action,style="Compact.TButton").pack(side="left",padx=(0,7))
        ttk.Label(body,textvariable=self.status,wraplength=550,foreground=BLUE).pack(anchor="w",pady=5)
        ttk.Label(body,text="适用于 Windows 安装版。便携版请单独解压到新目录。",foreground=SOFT).pack(anchor="w")
        try:
            current = Channel.load()
            if current:
                self.fill(current)
                if not self.ready and not self.running:
                    self.status.set("已保存更新源。点「保存并检查」可以手动检查新版。")
        except Exception:
            self.status.set("本机配置损坏，请重新导入并核对。")

    def load(self):
        path = filedialog.askopenfilename(parent=self.panel,title="导入公开更新源",filetypes=[("JSON","*.json")])
        if path:
            try:
                channel = Channel.load(Path(path))
                self.fill(channel)
                self.auto.set(False)
                self.status.set("只预填了仓库与指纹。请核对后自行选择是否自动下载，再点「保存并检查」。")
            except Exception:
                self.status.set("无法导入。只接受含 repo 和 signer 的更新源 JSON。")

    def export(self):
        import json
        try:
            channel = self.fields()
            path = filedialog.asksaveasfilename(parent=self.panel,title="导出公开更新源到新文件",
                initialfile="update-channel.json",defaultextension=".json",filetypes=[("JSON","*.json")])
            if path:
                with Path(path).open("x",encoding="utf-8") as output:
                    json.dump(dict(repo=channel.repo,signer=channel.signer),output,indent=2)
                self.status.set("已导出仓库名与证书指纹。每台设备自行选择是否开启自动下载。")
        except UpdateError as exc:
            self.status.set(str(exc))
        except OSError:
            self.status.set("请选择可写位置的新文件，已有文件不会覆盖。")

    def clear(self):
        if self.running:
            self.status.set("请等本次检查结束。")
            return
        from .common import private_root
        try:
            (private_root()/"updates"/"channel.json").unlink(missing_ok=True)
        except OSError:
            self.status.set("无法删除订阅，请检查本机写入权限。")
            return
        self.repo.set("")
        self.pin.set("")
        self.auto.set(False)
        self.ready = None
        self.home.note.set("已取消订阅，不再检查更新。")
        self.status.set("未订阅。已缓存文件不会自动运行。")

    def fields(self):
        return Channel(self.repo.get().strip(),self.pin.get().strip().upper(),self.auto.get())

    def save(self):
        if self.running:
            return
        try:
            channel = self.fields()
            channel.save()
        except UpdateError as exc:
            self.status.set(str(exc))
        except Exception:
            self.status.set("无法保存本机更新设置。")
        else:
            self.check(channel)

    def check(self,channel):
        self.ready = None
        self.status.set("正在检查稳定版本，发现新版后将下载并验证签名…")
        messages = queue.Queue()
        self.running = True

        def work():
            try:
                item = latest(channel)
                if item:
                    item.stage()
                messages.put((item, None))
            except UpdateError as exc:
                messages.put((None,str(exc)))
            except Exception:
                messages.put((None,"暂时无法完成更新检查，请核对仓库、网络和本机验证环境。原版本仍可使用。"))

        def finish():
            try:
                item, reason = messages.get_nowait()
            except queue.Empty:
                self.root.after(200,finish)
                return
            self.running = False
            self.ready = item
            if item:
                self.announce(item)
            else:
                self.status.set(reason or "当前已是此更新源的最新版本或更高版本。")
                if reason:
                    self.home.note.set("软件更新未完成。可在「软件更新」中查看原因。")
        threading.Thread(target=work,daemon=True).start()
        self.root.after(200,finish)

    def announce(self,item):
        if self.ready != item:
            return
        try:
            if busy():
                self.status.set(f"v{item.release} 已验证。请等当前任务完成并关闭工作窗口。")
                self.root.after(5000,lambda:self.announce(item))
                return
        except OSError:
            self.status.set("无法确认工作窗口状态，请检查本机目录。")
            return
        text = f"v{item.release} 安装包已验证。任务完成后可从「软件更新」确认安装。"
        self.home.note.set(text)
        self.status.set(text)

    def install(self):
        if not self.ready or self.running:
            self.status.set("请先完成更新检查和下载。")
            return
        try:
            if self.fields()!=self.ready.channel:
                raise UpdateError("请先保存变更并重新检查。")
            if busy():
                raise UpdateError("请在任务结束后退出其他工作窗口。")
            if not messagebox.askyesno("确认安装",f"复验并启动 v{self.ready.release} 安装程序？\n"
                    "请确认所有任务、命令行服务、其他启动中心和脚本都已退出，已备份重要配置。",
                    parent=self.panel,default="no"):
                return
            self.ready.install()
            self.root.destroy()
        except UpdateError as exc:
            self.status.set(str(exc))
        except Exception:
            self.status.set("无法复验或启动安装，请重新检查。")
