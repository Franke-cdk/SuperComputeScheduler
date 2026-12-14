"""Local-only view of status reported by independently scheduled projects."""
import time
import tkinter as tk
from tkinter import filedialog, ttk

from .common import Problem
from .observations import ObservationBoard
from .surface import BG, BLUE, CARD, FONT, INK, NAV, SOFT, TEAL, VIOLET

STATE = dict(running="运行中",queued="排队中",paused="已暂停",idle="空闲",complete="已完成",failed="失败",unknown="未确认")
FRESH = dict(fresh="有效",missing="未收到",invalid="格式异常",stale="已过期")
FEEDBACK = dict(progress="批次进度",recovery="断点续接",quota="配额",priority="优先级",storage="存储",
                license="许可",gpu="GPU",compatibility="兼容性",visibility="状态可见性",other="其他")
SCOPE = dict(sample="抽样",partial="部分",full="全部",unknown="未说明")
REASON = dict(cpu="CPU",ram="内存",storage="暂存",license="许可",gpu="GPU",policy="调度规则",unknown="未说明")


class ObservationPanel:
    def __init__(self, root, board):
        self.root, self.board = root, board
        root.title("SuperComputeScheduler  ·  已有任务")
        root.geometry("1020x550")
        root.minsize(860,470)
        root.configure(bg=BG)
        header = tk.Frame(root,bg=NAV,padx=22,pady=16)
        header.pack(fill="x")
        ttk.Button(header,text="切换收件目录",command=self.choose).pack(side="right")
        ttk.Button(header,text="刷新",command=self.refresh).pack(side="right",padx=8)
        tk.Label(header,text="已有任务    /    外部调度",bg=NAV,fg=CARD,font=(FONT,15,"bold")).pack(anchor="w")
        tk.Label(header,text="仅查看项目上报的状态。任务仍由原系统调度，空闲记录不授予计算权限。",
                 bg=NAV,fg="#c6defa",font=(FONT,10)).pack(anchor="w")
        cards = tk.Frame(root,bg=BG)
        cards.pack(fill="x",padx=16,pady=12)
        self.counts = []
        for i,(label,color) in enumerate((("接入来源",INK),("运行中",TEAL),("正在排队",BLUE),("待核实",VIOLET))):
            cards.columnconfigure(i,weight=1,uniform="card")
            box = tk.Frame(cards,bg=CARD,padx=15,pady=9)
            box.grid(row=0,column=i,sticky="nsew",padx=5)
            tk.Label(box,text=label,bg=CARD,fg=SOFT,font=(FONT,10)).pack(side="left")
            count = tk.Label(box,bg=CARD,fg=color,font=("Segoe UI",18,"bold"))
            count.pack(side="right")
            self.counts.append(count)
        area = ttk.Frame(root)
        area.pack(fill="both",expand=True,padx=21)
        columns = ("source","state","policy","progress","time","fresh","feedback")
        table = self.table = ttk.Treeview(area,columns=columns,selectmode="browse",show="headings",height=6)
        for name,label,width in zip(columns,("来源","当前状态","上报要求","已完成 / 总批次","上报时间（本地）","时效","反馈"),
                                    (146,91,94,138,164,83,104)):
            table.heading(name,text=label,anchor="w")
            table.column(name,width=width,minwidth=70)
        for tag,color in (("running",TEAL),("queued",BLUE),("attention","#a75024")):
            table.tag_configure(tag,foreground=color)
        scroll = ttk.Scrollbar(area,command=table.yview)
        table.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right",fill="y")
        table.pack(fill="both",expand=True)
        table.bind("<<TreeviewSelect>>",lambda _:self.detail())
        self.info = tk.StringVar(root)
        self.note = tk.StringVar(root)
        self.progress = ttk.Progressbar(root,maximum=100)
        self.progress.pack(fill="x",padx=21,pady=(12,5))
        ttk.Label(root,textvariable=self.info,wraplength=800,foreground=INK).pack(anchor="w",padx=21)
        ttk.Label(root,textvariable=self.note,foreground=SOFT,wraplength=800).pack(anchor="w",padx=21,pady=(4,12))
        self.rows = {}
        self.poll()
        root.protocol("WM_DELETE_WINDOW",self.close)

    def close(self):
        self.root.after_cancel(self.timer)
        self.root.destroy()

    def choose(self):
        folder = filedialog.askdirectory(parent=self.root,mustexist=True,title="选择含 sources.json 的私有上报目录")
        if folder:
            try:
                board = ObservationBoard(folder)
            except (OSError,Problem):
                self.note.set("无法读取所选目录，继续使用原目录。")
                return
            self.board = board
            self.table.delete(*self.table.get_children())
            self.refresh()

    def poll(self):
        self.refresh()
        self.timer = self.root.after(3000,self.poll)

    def refresh(self):
        self.rows = self.board.snapshot()
        states = [v["state"] for v in self.rows.values()]
        for card,num in zip(self.counts,(len(states),states.count("running"),states.count("queued"),states.count("unknown"))):
            card.configure(text=str(num))
        for key,row in self.rows.items():
            stamp = time.strftime("%m-%d %H:%M:%S",time.localtime(row["updated"])) if "updated" in row else "—"
            batch = f"{row['done']} / {row['total']}" if "done" in row else "—"
            active = row["state"]
            tag = "attention" if active in ("unknown","failed") else active
            policy = "要求暂停" if row.get("policy") == "hold" else "—"
            values = (self.board.sources[key],STATE[active],policy,batch,stamp,FRESH[row["freshness"]],FEEDBACK.get(row.get("feedback"),"—"))
            if not self.table.exists(key):
                self.table.insert("","end",iid=key)
            self.table.item(key,values=values,tags=(tag,))
        if not self.table.selection():
            self.table.selection_set(next(iter(self.rows)))
        self.detail()
        self.note.set("每 3 秒读取本地快照   ·   超过 15 分钟未更新按未确认处理   ·   最近检查 "+time.strftime("%H:%M:%S"))

    def detail(self):
        selected = self.table.selection()
        if not selected or selected[0] not in self.rows:
            return
        row = self.rows[selected[0]]
        self.progress["value"] = 100*row["done"]/row["total"] if "done" in row and row["freshness"]=="fresh" else 0
        parts = [self.board.sources[selected[0]]]
        if "reported_state" in row:
            parts.append("上次上报 "+STATE[row["reported_state"]])
            parts.append(f"{row['age_seconds']} 秒前")
        else:
            parts.append(FRESH[row["freshness"]])
        if "revision" in row:
            parts.append("版本 "+row["revision"])
        if "scope" in row:
            parts.append("验证范围 "+SCOPE[row["scope"]])
        if "reason" in row:
            parts.append("等待原因 "+REASON[row["reason"]])
        if row.get("policy") == "hold":
            parts.append("暂停要求与实际执行状态分列")
        if "done" not in row:
            parts.append("未提供批次数")
        self.info.set("   ·   ".join(parts))


def show(root, folder=None):
    if folder is None:
        folder = filedialog.askdirectory(parent=root,mustexist=True,title="选择含 sources.json 的私有上报目录")
    if folder:
        board = ObservationBoard(folder)
        return ObservationPanel(tk.Toplevel(root),board)


def main(folder):
    from .gui import theme
    board = ObservationBoard(folder)
    root = tk.Tk()
    theme(root)
    ObservationPanel(root,board)
    root.mainloop()
