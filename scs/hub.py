"""One desktop entry for client, controller, lab and offline review."""
import os
import subprocess
import sys
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

from . import __version__
from .common import ROOT, private_location
from .desktop import error_text
from .gui import theme
from .surface import BG, CARD, INK, SOFT, BLUE, TEAL, VIOLET, NAV, FONT, AQUA, glyph, mark, pill

ROLES = {
    "--client": ("普通客户端", "连接服务，选择本地项目。\n在原目录取回计算结果和报错。", "folder", BLUE, "#e6efff", "打开客户端"),
    "--server": ("管理端和服务", "启动本机服务，管理队列、用户配额和软件许可预算。", "rules", TEAL, "#e0f5f1", "启动管理端"),
    "--lab": ("本机双角色示例", "同时打开管理端与客户端。用内置模型试跑，无需连接文件。", "pulse", VIOLET, "#f0eaff", "开始体验"),
}


def launch(role):
    if role not in (*ROLES, "--results", "--pool"):
        raise ValueError("invalid_role")
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    exe = str(pythonw) if pythonw.is_file() else sys.executable
    subprocess.Popen([exe, "-B", "-E", "-s", "-m", "scs.launcher", "--windowed", role], cwd=ROOT,
                     creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))


def network(c):
    for x in range(556,922,18):
        for y in range(8,154,18):
            c.create_oval(x,y,x+2,y+2,fill="#274466",outline="")
    for x,y,ex,ey in ((570,94,706,112),(829,130,876,48),(624,35,800,82)):
        c.create_line(x,y,ex,y,ex,ey,fill="#48749e",width=1.5,dash=(3,4))
        c.create_oval(x-3,y-3,x+3,y+3,fill=AQUA,outline="")
    for x,y,s in ((654,86,.72),(830,57,.78),(742,76,1.13)):
        for layer in range(3):
            cy=y+(1-layer)*22*s
            def plane(*pts,fill):
                c.create_polygon(*[(x+px*s,cy+py*s) for px,py in pts],fill=fill,outline="#86b9eb",width=1)
            plane((-42,0),(0,20),(0,32),(-42,12),fill="#245c9f")
            plane((42,0),(0,20),(0,32),(42,12),fill="#164485")
            plane((-42,0),(0,-20),(42,0),(0,20),fill="#367be2" if layer!=2 else "#408bf4")
            for i in range(3):
                dx=9+i*5
                px,py=x+dx*s,cy+(26-dx*.47)*s
                c.create_oval(px-1.2,py-1.2,px+1.2,py+1.2,fill=AQUA,outline="")
        c.create_line(x-25*s,y-22*s,x,y-34*s,x+24*s,y-22*s,x,y-10*s,x-25*s,y-22*s,
                      fill="#98fff0",width=2)


class Home:
    def __init__(self, root):
        self.root = root
        theme(root)
        root.title("SuperComputeScheduler  ·  启动中心")
        root.configure(bg=BG)
        root.geometry("930x544")
        root.minsize(865,520)
        root.maxsize(1120,740)
        bar = tk.Canvas(root,bg=NAV,height=150,highlightthickness=0)
        bar.pack(fill="x")
        mark(bar,44,37,17)
        bar.create_text(73,38,text="SuperComputeScheduler",font=("Segoe UI",16,"bold"),fill=CARD,anchor="w")
        bar.create_text(29,86,text="选择工作方式",font=(FONT,20,"bold"),fill=CARD,anchor="w")
        bar.create_text(30,124,text="本地管理项目文件，服务器按资源与许可排队计算。",font=(FONT,10),fill="#b7cde6",anchor="w")
        network(bar)
        self.buttons = {}
        area = tk.Frame(root,bg=BG)
        area.pack(fill="both",expand=True,padx=18,pady=(19,12))
        self.note = tk.StringVar(root,value="首次使用可选「本机双角色示例」，管理员和普通客户端使用不同凭据。")
        from .update_ui import UpdateCenter
        self.updates = UpdateCenter(self)
        for i,(role,definition) in enumerate(ROLES.items()):
            title,description,symbol,color,tint,cta = definition
            area.columnconfigure(i,weight=1,uniform="role")
            area.rowconfigure(0,weight=1)
            card = tk.Frame(area,bg=CARD,padx=18,pady=17)
            card.grid(row=0,column=i,sticky="nsew",padx=6)
            badge = tk.Canvas(card,bg=CARD,height=46,width=46,highlightthickness=0)
            badge.pack(anchor="w")
            pill(badge,0,0,44,44,tint,12)
            glyph(badge,symbol,22,22,color)
            tk.Label(card,text=title,font=(FONT,14,"bold"),fg=INK,bg=CARD).pack(anchor="w",pady=(9,6))
            button = tk.Button(card,text=cta+"    →",font=(FONT,10,"bold"),fg="white",bg=color,activebackground=NAV,
                               activeforeground="white",bd=0,highlightthickness=0,pady=8,relief="flat",cursor="hand2",
                               command=lambda key=role:self.start(key))
            button.pack(side="bottom",fill="x",pady=(8,0))
            button.bind("<Return>",lambda e:e.widget.invoke())
            button.bind("<Enter>",lambda e:e.widget.configure(bg=NAV))
            button.bind("<Leave>",lambda e,bg=color:e.widget.configure(bg=bg))
            self.buttons[role] = button
            tk.Label(card,text=description,font=(FONT,10),fg=SOFT,bg=CARD,wraplength=222,justify="left").pack(anchor="w")
        row = tk.Frame(root,bg=BG)
        row.pack(fill="x",padx=24)
        for title,action in (("启动检查",self.checks),
                             ("已有任务",self.observe),
                             ("互助体验",lambda:self.start("--pool")),
                             ("软件更新",self.updates.show),
                             ("离线图解",lambda:self.show("docs/local-lab.html")),
                             ("示例项目",lambda:self.show("examples")),
                             ("示例结果库",lambda:self.start("--results")),
                             ("可信 Python 设置",self.python_settings)):
            ttk.Button(row,text=title,style="Compact.TButton",command=action).pack(side="left",padx=(0,5))
        ttk.Label(row,text="Windows   /   v"+__version__,foreground=SOFT,font=("Segoe UI",10)).pack(side="right")
        ttk.Label(root,textvariable=self.note,foreground=SOFT,font=(FONT,9),wraplength=810).pack(anchor="w",padx=25,pady=(10,15))

    def observe(self):
        from .observation_ui import show
        from .common import Problem
        try:
            show(self.root)
        except (Problem, OSError):
            self.note.set("请选取仓库外、包含有效 sources.json 的上报目录。参见离线图解的「已有任务」。")

    def start(self, role):
        try:
            launch(role)
            self.note.set("已请求打开新窗口。管理端运行时，请用「打开普通客户端」连接同机服务。")
        except OSError as error:
            self.note.set(error_text(error))

    def show(self,name):
        try:
            if os.name != "nt":
                raise OSError()
            os.startfile(ROOT/name)
        except OSError:
            self.note.set("无法打开文件，请确认已完整安装或解压。")

    def checks(self):
        from .doctor import diagnose
        from .setup_ui import SetupWindow
        from .surface import icon
        report = diagnose()
        dialog = tk.Toplevel(self.root)
        icon(dialog)
        window = SetupWindow(dialog,report)
        dialog.transient(self.root)
        self.root.wait_window(dialog)
        if window.requested:
            self.start("--lab")

    def python_settings(self):
        from .host import prepare_server
        from .common import read_json
        try:
            directory = private_location() / "server"
            file = directory / "config.json"
            current = file.is_file() and read_json(file)["adapters"]["python-trusted"]["enabled"]
            verb = "停用" if current else "启用"
            if messagebox.askyesno("可信 Python · 专属管理端",
                    "需要先关闭专属管理端。仅影响「管理端和服务」，不更改示例环境。\n"
                    "启用后，持有服务普通凭据的用户可用服务账户运行任意代码，仅用于隔离可信项目。\n\n"
                    + "确认"+verb+"可信 Python？",default="no",parent=self.root):
                prepare_server(directory,trusted=not current)
                self.note.set("可信 Python 已"+verb+"。请重新启动「管理端和服务」，核对项目中选定的解释器版本。")
        except Exception as error:
            self.note.set(error_text(error))


def main():
    root = tk.Tk()
    Home(root)
    root.mainloop()
