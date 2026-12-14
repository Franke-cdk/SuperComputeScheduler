"""Shared native desktop styling, navigation, project stages and live resource displays."""
from __future__ import annotations

import tkinter as tk
from collections import deque
from tkinter import ttk

from . import __version__
from .common import ROOT

NAV, SELECT = "#102039", "#234271"
BG, CARD, INK, SOFT = "#f1f5fa", "#ffffff", "#142d4d", "#58708a"
BLUE, TEAL, VIOLET = "#205fd2", "#047c70", "#7151c5"
AQUA = "#4bdfc5"
FONT = "Microsoft YaHei UI"


def icon(root):
    target = ROOT / "app.ico"
    if target.is_file():
        try:
            root.iconbitmap(str(target))
        except tk.TclError:
            pass


def mark(c, x, y, w=19):
    for i, tint in enumerate(("#f2f7ff", "#8fbcff", AQUA)):
        top = y + (i-1)*w*.55
        c.create_polygon(x, top-w*.46, x+w, top, x, top+w*.46, x-w, top,
                         fill=tint, outline=c["bg"], width=2)


def glyph(c, name, x, y, tint):
    def line(*points):
        c.create_line(*[p+(x if i%2==0 else y) for i,p in enumerate(points)],
                      width=2, fill=tint, capstyle="round", joinstyle="round")
    if name == "folder":
        line(-9,6,-9,-7,-2,-7,0,-4,9,-4,9,6,-9,6)
        line(-9,-1,9,-1)
    elif name == "plus":
        c.create_oval(x-8,y-8,x+8,y+8,outline=tint,width=2)
        line(-4,0,4,0)
        line(0,-4,0,4)
    elif name == "tasks":
        for n in (-6,0,6):
            line(-3,n,8,n)
            line(-8,n,-7,n)
    elif name == "retry":
        c.create_arc(x-8,y-8,x+8,y+8, start=135,extent=275,style=tk.ARC,outline=tint,width=2)
        line(-6,-9,-6,-4,-1,-4)
    elif name == "download":
        line(-8,3,-8,8,8,8,8,3)
        line(0,-9,0,3)
        line(-4,-1,0,3,4,-1)
    elif name == "team":
        c.create_oval(x-4,y-8,x+4,y,outline=tint,width=2)
        line(-8,8,-6,4,-3,3,3,3,6,4,8,8)
    elif name == "rules":
        for n, offset in ((-6,3),(0,-4),(6,1)):
            line(-8,n,8,n)
            c.create_oval(x+offset-2,y+n-2,x+offset+2,y+n+2,fill=c["bg"],outline=tint,width=1.5)
    elif name == "box":
        line(0,-9,9,-4,9,5,0,9,-9,5,-9,-4,0,-9)
        line(-9,-4,0,1,9,-4)
        line(0,1,0,9)
    else:
        line(-9,0,-5,0,-2,-7,2,7,5,0,9,0)


def pill(canvas, x, y, w, h, color, radius=10):
    r = min(radius,h/2,w/2)
    canvas.create_polygon(x+r,y,x+w-r,y,x+w,y,x+w,y+r,x+w,y+h-r,x+w,y+h,
                          x+w-r,y+h,x+r,y+h,x,y+h,x,y+h-r,x,y+r,x,y,
                          smooth=True,splinesteps=20,fill=color,outline="")


class Rail:
    """The notebook remains the selection model, including dynamic counts and keyboard actions."""
    def __init__(self, root, admin=False):
        self.admin = admin
        self.root = root
        self.width = 184
        self.panel = tk.Frame(root, bg=NAV, width=self.width)
        self.panel.pack(side="left", fill="y")
        self.panel.pack_propagate(False)
        self.body = tk.Frame(root, bg=BG)
        self.body.pack(side="left", fill="both", expand=True)
        self.brand = tk.Canvas(self.panel, bg=NAV, height=88, highlightthickness=0)
        self.brand.pack(fill="x")
        self.area = tk.Frame(self.panel, bg=NAV)
        self.area.pack(fill="x", padx=10)
        self.tags = []
        self.title = tk.StringVar(root)
        self.version = tk.Label(self.panel, bg=NAV, fg="#98b0cc", font=("Segoe UI",9))
        self.version.pack(side="bottom", anchor="w", padx=18, pady=18)
        self.signature = None

    def attach(self, tabs):
        self.tabs = tabs
        self.tabs.bind("<<NotebookTabChanged>>", self.sync, add="+")
        self.root.bind("<Configure>", self.resize, add="+")
        self.resize()

    def resize(self, event=None):
        if event and event.widget is not self.root:
            return
        width = self.root.winfo_width()
        new = 184 if width >= 1130 or width < 10 else 86
        if new != self.width or not self.tags:
            self.width = new
            self.panel.configure(width=new)
            self.signature = None
            self.sync()

    def sync(self, event=None):
        labels = [(key,self.tabs.tab(key,"text")) for key in self.tabs.tabs()
                  if self.tabs.tab(key,"state")!="hidden"]
        selected = self.tabs.select()
        signature = labels, selected
        if self.signature == signature:
            return
        self.signature = signature
        compact = self.width < 100
        c = self.brand
        c.delete("all")
        mark(c, 43 if compact else 33, 36, 18)
        if not compact:
            c.create_text(60,27,text="SCS",font=("Segoe UI",17,"bold"),fill="white",anchor="w")
            c.create_text(60,52,text="管理控制台" if self.admin else "计算工作台",
                          font=(FONT,10),fill="#c2d2eb",anchor="w")
        self.version.configure(text=("v" if compact else "SCS     /     v")+__version__)
        for w in self.tags:
            w.destroy()
        self.tags = []
        icons = {"链接文件夹":"folder","任务中心":"tasks","新建任务":"plus","断线恢复":"retry",
                 "本地结果库":"box","待取回":"download","算力互助":"team","全局任务队列":"tasks","用户配额":"team",
                 "资源与保留规则":"rules","软件能力":"box","变更预览":"retry"}
        short = {"链接文件夹":"项目","任务中心":"任务","新建任务":"新建","断线恢复":"恢复",
                 "本地结果库":"结果","待取回":"取回","算力互助":"互助","全局任务队列":"队列","用户配额":"用户",
                 "资源与保留规则":"规则","软件能力":"软件","变更预览":"预览","本机验收":"验收"}
        for key, label in labels:
            active = key == selected
            base = label.split(" ")[0]
            if active:
                self.title.set(base)
            tile = tk.Canvas(self.area, bg=NAV, height=55 if compact else 46,
                             highlightthickness=0, takefocus=True, cursor="hand2")
            self.tags.append(tile)
            tile.pack(fill="x", pady=2)
            if active:
                pill(tile,0,0,self.width-20,55 if compact else 46,SELECT)
                if not compact:
                    pill(tile,0,13,3,20,AQUA,2)
            fg = "#ffffff" if active else "#c2d1e6"
            glyph(tile,icons.get(base),33 if compact else 24,17 if compact else 23,AQUA if active else "#96aed0")
            text = short.get(base,base[:3]) if compact else label
            tile.create_text(33 if compact else 46,39 if compact else 23,
                             text=text,anchor="center" if compact else "w",fill=fg,
                             font=(FONT,9 if compact or len(text)>8 else 10,"bold" if active else "normal"),tags="caption")
            for trigger in ("<Button-1>", "<Return>", "<space>"):
                tile.bind(trigger,lambda e,tab=key:self.tabs.select(tab))
            for trigger in ("<Enter>", "<FocusIn>"):
                tile.bind(trigger,lambda e:e.widget.itemconfigure("caption",fill=AQUA))
            for trigger in ("<Leave>", "<FocusOut>"):
                tile.bind(trigger,lambda e,color=fg:e.widget.itemconfigure("caption",fill=color))


def capacity(value):
    if value >= 1024:
        return f"{value/1024:.1f} GB"
    return f"{value:.0f} MB"


class ResourceStrip:
    """Separate real host observations from reserved capacity. No synthetic chart history."""
    def __init__(self, parent, admin=False):
        self.admin = admin
        box = tk.Frame(parent,bg=BG)
        box.pack(fill="x",padx=16,pady=(0,5))
        self.bars = {}
        self.samples = deque(maxlen=36)
        self.last = None
        self.host = tk.Canvas(box,bg=CARD,height=84,width=1,highlightthickness=0)
        self.host.grid(row=0,column=0,sticky="nsew",padx=(0,5))
        self.host.bind("<Configure>",self.plot)
        for i in range(5):
            box.columnconfigure(i, weight=1,uniform="measure")
        entries = [("cpu","CPU 份额",BLUE),("ram_mb","内存",VIOLET),("scratch_mb","暂存",TEAL)]
        if admin:
            entries.append(("sessions","交互会话","#c67518"))
        else:
            entries.extend([("gpu","GPU",SOFT),("vram_mb","显存",SOFT)])
        for i,(key,title,color) in enumerate(entries,1):
            card = tk.Frame(box,bg=CARD,padx=13,pady=9)
            if key not in {"gpu","vram_mb"}:
                card.grid(row=0,column=i,sticky="nsew",padx=(5,5 if i<4 else 0))
            tk.Label(card,text=title+"  /  预留",bg=CARD,fg=SOFT,font=(FONT,9)).pack(anchor="w")
            value = tk.Label(card,text="—",bg=CARD,fg=INK,font=("Segoe UI",12,"bold"))
            value.pack(anchor="w",pady=(0,4))
            style = ttk.Style(parent)
            name = key+".Horizontal.TProgressbar"
            style.configure(name,background=color,lightcolor=color,darkcolor=color,bordercolor="#e4ecf5",
                            troughcolor="#e4ecf5",borderwidth=0,thickness=5)
            meter=tk.Frame(card,height=7,bg="#e4ecf5")
            meter.pack(fill="x",pady=(4,0))
            bar = ttk.Progressbar(meter,style=name,maximum=100)
            bar.place(x=0,y=-2,relwidth=1,height=11)
            self.bars[key] = title,value,bar
        if not admin:
            self.counts = tk.Canvas(box,bg=CARD,width=1,height=84,highlightthickness=0)
            self.counts.grid(row=0,column=4,sticky="nsew",padx=(5,0))
            self.counts.bind("<Configure>",self.draw_counts)
        self.total = None

    def clear(self):
        self.samples.clear()
        self.total = self.last = None
        for _,label,bar in self.bars.values():
            label.configure(text="—")
            bar["value"]=0
        self.plot()
        if not self.admin:
            self.draw_counts()

    def plot(self, event=None):
        c = self.host
        c.delete("all")
        w = c.winfo_width()
        c.create_text(13,17,text="主机 CPU  /  实测",font=(FONT,9),fill=SOFT,anchor="w")
        value = self.samples[-1] if self.samples else None
        c.create_text(13,42,text="—" if value is None else f"{value:g}%",font=("Segoe UI",13,"bold"),fill=INK,anchor="w")
        c.create_line(13,72,w-13,72,fill="#dfe9f3")
        if w < 50 or not self.samples:
            return
        dx = (w-26)/(self.samples.maxlen-1)
        points = [(w-13-(len(self.samples)-1-i)*dx,72-min(100,max(0,p))*.21)
                  for i,p in enumerate(self.samples)]
        x,y=points[-1]
        if len(points)>1:
            c.create_polygon([(points[0][0],72),*points,(x,72)],fill="#dcefeb",outline="")
            c.create_line(points,fill=TEAL,width=2,joinstyle="round")
        c.create_oval(x-2,y-2,x+2,y+2,fill=TEAL,outline="")

    def draw_counts(self, event=None):
        c = self.counts
        c.delete("all")
        mid = c.winfo_width()/2
        c.create_line(mid,14,mid,69,fill="#e7edf6")
        for i,(title,fg) in enumerate((("运行中",TEAL),("排队中","#b4650e"))):
            c.create_text(mid*(i+.5),23,text=title,font=(FONT,9),fill=SOFT)
            c.create_text(mid*(i+.5),53,text=str(self.total[i]) if self.total else "—",
                          font=("Segoe UI",16,"bold"),fill=fg)

    def render(self, resources, jobs):
        for key,(_,value,bar) in self.bars.items():
            if key in {"gpu","vram_mb"}:
                value.configure(text="未接入")
                continue
            if key == "sessions":
                session = resources.get("interactive_sessions",{})
                used, cap = session.get("reserved",0),session.get("capacity",0)
            else:
                used, cap = resources["reserved"][key],resources["capacity"][key]
            if key.endswith("_mb"):
                text = capacity(used)+" / "+capacity(cap)
            else:
                text = f"{used} / {cap}"
            value.configure(text=text,font=("Segoe UI",10 if len(text)>14 else 12,"bold"))
            bar["value"] = min(100,100*used/cap) if cap else 0
        if not self.admin:
            self.total = tuple(sum(j["state"]==s for j in jobs) for s in ("running","queued"))
            self.draw_counts()
        obs = resources.get("observed",{})
        stamp = resources.get("updated")
        if stamp is None or self.last != stamp:
            self.last = stamp
            if obs.get("cpu_percent") is not None:
                self.samples.append(obs["cpu_percent"])
            else:
                self.samples.clear()
            self.plot()


class Stages(tk.Canvas):
    def __init__(self, parent):
        super().__init__(parent,bg=CARD,highlightthickness=0,height=50,width=1)
        self.active = (0,False)
        self.bind("<Configure>", self.redraw)

    def set(self, step, failed=False):
        if (step,failed) != self.active:
            self.active = (step,failed)
            self.redraw()

    def redraw(self, event=None):
        step,failed = self.active
        self.delete("all")
        w = self.winfo_width()
        if w < 100:
            return
        names = ("本地检查","上传输入","资源排队","服务器运行","回传与核验")
        for i,name in enumerate(names):
            x = (i+.5)*w/5
            color = TEAL if i<step else ("#b52d31" if failed else BLUE) if i==step else "#dbe5f0"
            if i<4:
                self.create_line(x+58,24,x+w/5-61,24,fill=TEAL if i<step else "#dde6f0",width=2)
            self.create_oval(x-51,12,x-27,36,fill=color,outline="")
            if i<step:
                self.create_line(x-45,24,x-40,29,x-33,20,width=2,fill="white")
            else:
                self.create_text(x-39,24,text=str(i+1),fill="white" if i==step else SOFT,font=("Segoe UI",10,"bold"))
            self.create_text(x-19,24,text=name,anchor="w",font=(FONT,10,"bold" if i==step else "normal"),
                             fill=INK if i<=step else SOFT)
