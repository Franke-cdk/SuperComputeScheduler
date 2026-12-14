"""Private permission lists and live resource offers on each ordinary client."""
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk

from .common import Problem, atomic_json, private_root, read_json
from .contributor import capacity
from .desktop import clock, error_text, peer_offer_text
from .metrics import Metrics
from .surface import BLUE, FONT, INK, SOFT, TEAL, VIOLET

KINDS = {"算力":"compute","任务暂存":"storage","SSH 意向":"ssh"}
STATES = {"approved":"已授权","pending":"待审批","revoked":"已撤销","expired":"已到期","denied":"已拒绝"}
STATUS = {"online":"接单中","starting":"连接中","pressure":"本机资源不足，暂停接单",
          "draining":"完成当前任务后停止","stopped":"已停止","disconnected":"已停止，请检查连接或权限"}


class SharingPanel(ttk.Frame):
    def __init__(self, window):
        super().__init__(window.tabs, style="Card.TFrame", padding=(14,8))
        window.tabs.add(self,text="算力互助")
        self.window = window
        self.reader = Metrics()
        self.device = tk.StringVar(self)
        self.target = tk.StringVar(self)
        self.note = tk.StringVar(self)
        self.status = tk.StringVar(self)
        self.service = None
        self.rows = {}
        self.code = ""
        self.available = False
        self.last = 0
        self.option = tk.StringVar(self,value="算力")
        self.values = {k:tk.StringVar(self,value=v) for k,v in
                       (("cpu","1"),("ram_mb","256"),("scratch_mb","64"),("minutes","30"))}
        self.columnconfigure(0,weight=1)
        self.rowconfigure(4,weight=1)
        bar = ttk.Frame(self,style="Card.TFrame")
        bar.grid(row=0,column=0,sticky="ew")
        ttk.Label(bar,textvariable=self.device,style="Card.TLabel",foreground=INK).pack(side="left")
        self.join = ttk.Button(bar,text="登记本机",command=lambda:self.call("join"))
        self.join.pack(side="right")
        ttk.Button(bar,text="复制配对码",command=self.copy_code).pack(side="right",padx=4)
        ttk.Button(bar,text="刷新清单",command=lambda:self.call("list")).pack(side="right",padx=5)
        self.chart = tk.Canvas(self,bg="#f2f7fd",height=84,highlightthickness=0)
        self.chart.grid(row=1,column=0,sticky="ew",pady=6)
        self.chart.bind("<Configure>",lambda e:self.draw())
        controls = ttk.Frame(self,style="Card.TFrame")
        controls.grid(row=2,column=0,sticky="ew")
        self.entries = []
        for key,title in (("cpu","CPU 份"),("ram_mb","内存 MB"),("scratch_mb","暂存 MB"),("minutes","分钟")):
            ttk.Label(controls,text=title,style="Card.TLabel").pack(side="left")
            entry = ttk.Entry(controls,width=5,textvariable=self.values[key])
            entry.pack(side="left",padx=(3,8))
            self.entries.append(entry)
        self.start = ttk.Button(controls,text="开始贡献",style="Action.TButton",command=self.toggle)
        self.start.pack(side="right")
        ttk.Label(self,textvariable=self.status,style="Card.TLabel",foreground=TEAL).grid(row=3,column=0,sticky="w",pady=5)
        area = ttk.Frame(self,style="Card.TFrame")
        area.grid(row=4,column=0,sticky="nsew")
        self.tabs = ttk.Notebook(area)
        self.tabs.pack(fill="both",expand=True)
        self.tables = {}
        for direction,title in (("out","我能调用的设备"),("in","谁能使用本机")):
            panel = ttk.Frame(self.tabs)
            self.tabs.add(panel,text=title)
            table = ttk.Treeview(panel,columns=("peer","kind","state","expiry","offer"),show="headings",
                                 height=3,selectmode="browse")
            capacity_title = "对方可用 / 贡献上限" if direction == "out" else "用途"
            for name,label,width in zip(table["columns"],("配对码","权限","审批","到期时间",capacity_title),
                                        (170,90,90,117,250)):
                table.heading(name,text=label,anchor="w")
                table.column(name,width=width,minwidth=55)
            for tag,color in (("approved",TEAL),("pending",BLUE),("expired",SOFT)):
                table.tag_configure(tag,foreground=color)
            scroll = ttk.Scrollbar(panel,command=table.yview)
            table.configure(yscrollcommand=scroll.set)
            scroll.pack(side="right",fill="y")
            table.pack(fill="both",expand=True)
            self.tables[direction] = table
        actions = ttk.Frame(self,style="Card.TFrame")
        actions.grid(row=5,column=0,sticky="ew",pady=5)
        self.out = ttk.Frame(actions,style="Card.TFrame")
        self.incoming = ttk.Frame(actions,style="Card.TFrame")
        self.out.pack(fill="x")
        ttk.Label(self.out,text="对方配对码",style="Card.TLabel").pack(side="left")
        ttk.Entry(self.out,textvariable=self.target,width=18).pack(side="left",padx=4)
        ttk.Combobox(self.out,textvariable=self.option,values=list(KINDS),width=8,state="readonly").pack(side="left")
        self.request = ttk.Button(self.out,text="申请",command=self.ask)
        self.request.pack(side="left",padx=5)
        self.use = ttk.Button(self.out,text="选为目标",command=self.choose)
        self.use.pack(side="left")
        ttk.Button(self.out,text="试算模型",command=self.sample).pack(side="right")
        self.decisions = {}
        for action,label in (("approve","批准所选"),("deny","拒绝所选"),("revoke","撤销授权")):
            button = ttk.Button(self.incoming,text=label,command=lambda a=action:self.decide(a))
            button.pack(side="left",padx=(0,5))
            self.decisions[action] = button
        ttk.Label(self.incoming,text="批准时长使用上方分钟数。SSH 仅记录意向，不开放登录。",
                  style="Card.TLabel",foreground=SOFT).pack(side="left")
        self.tabs.bind("<<NotebookTabChanged>>", self.select_tab)
        ttk.Label(self,textvariable=self.note,style="Card.TLabel",foreground=SOFT,
                  wraplength=760).grid(row=6,column=0,sticky="w")
        self.reset()

    def copy_code(self):
        if self.code:
            self.clipboard_clear()
            self.clipboard_append(self.code)
            self.note.set("已复制本机配对码。只发给可信联系人，勿分享连接文件。")
        else:
            self.note.set("请先登记本机。")

    def select_tab(self,*_):
        self.out.pack_forget()
        self.incoming.pack_forget()
        (self.out if self.tabs.index("current")==0 else self.incoming).pack(fill="x")

    def reset(self):
        self.stop()
        self.service = None
        self.available = False
        self.code = ""
        self.rows = {}
        self.target.set("")
        for table in self.tables.values():
            table.delete(*table.get_children())
        self.device.set("尚未登记   /   默认不共享")
        self.status.set("贡献关闭。只对逐项批准的设备开放内置数值任务。")
        self.note.set("连接专用互助协调服务，或从启动中心选择「互助体验」。")
        self.chart.delete("all")

    def draw(self):
        if not self.window.client or self.window.tabs.select() != str(self):
            return
        data = capacity(self.window.client.state,self.reader)
        c = self.chart
        c.delete("all")
        width = c.winfo_width()/3
        cpu = data["cpu_percent"]
        for i,(name,value,text,color) in enumerate((
                ("CPU",cpu, f"{data['cores']} 逻辑处理器",BLUE),
                ("内存",100*data["ram_used_mb"]/max(1,data["ram_total_mb"]),
                 f"{data['ram_used_mb']//1024} / {data['ram_total_mb']//1024} GB",VIOLET),
                ("暂存盘",100*data["disk_free_mb"]/max(1,data["disk_total_mb"]),
                 f"空闲 {data['disk_free_mb']//1024} GB",TEAL))):
            x = i*width+13
            c.create_text(x,16,anchor="w",text="本机 "+name+("  /  可用" if i==2 else "  /  使用率"),
                          fill=SOFT,font=(FONT,9))
            c.create_text(x,41,anchor="w",text=("—" if value is None else f"{value:.0f}%")+"    "+text,
                          fill=INK,font=(FONT,10,"bold"))
            c.create_rectangle(x,63,x+width-26,69,fill="#d9e6f6",outline="")
            if value:
                c.create_rectangle(x,63,x+(width-26)*value/100,69,fill=color,outline="")

    def refresh(self):
        if self.window.tabs.select()!=str(self) or self.window.closed:
            return
        self.draw()
        if self.code and time.monotonic()-self.last>3 and "peers" not in self.window.busy:
            self.call("list")

    def render(self, resources):
        self.available = "pool" in resources
        self.refresh()
        if self.available:
            if not self.code:
                self.note.set("已连接互助服务。请登记本机并与可信联系人交换配对码。")
            p = resources["pool"]
            self.device.set(f"本机  {self.code or '未登记'}     ·     在线 {p['online']} 台    正在计算 {p['running']} 项")
        running = self.service and self.service.thread.is_alive()
        if self.service:
            s = self.service
            self.status.set(f"{STATUS[s.status]}    ·    执行 {s.active} 项    完成 {s.finished} 项    "
                            f"目标 {self.window.client.selected_peer or '尚未选择'}")
        self.start.configure(text="暂停接单" if running else "开始贡献")
        for entry in self.entries:
            entry.state(["disabled" if running else "!disabled"])

    def show(self, response):
        self.code = response["code"]
        if not self.device.get().startswith("本机  "+self.code):
            self.device.set("本机配对码   " + self.code)
        self.rows = {r["ticket"]:r for r in response["grants"]}
        for direction,table in self.tables.items():
            for item in table.get_children():
                if item not in self.rows:
                    table.delete(item)
            for key,row in self.rows.items():
                if row["direction"]!=direction:
                    continue
                desc = "—"
                if row["kind"]=="ssh":
                    desc = "仅意向"
                elif direction == "in":
                    desc = "内置数值计算" if row["kind"]=="compute" else "任务私有暂存"
                elif row["state"]=="approved":
                    desc = peer_offer_text(row["kind"], row.get("offered"), row.get("available"))
                label = next(k for k,v in KINDS.items() if v==row["kind"])
                state = "意向已确认" if row["kind"]=="ssh" and row["state"]=="approved" else STATES[row["state"]]
                values = (row["peer"],label,state,clock(row["expires"]),desc)
                if not table.exists(key):
                    table.insert("","end",iid=key)
                table.item(key,values=values,tags=(row["state"],))
        if self.window.client.selected_peer:
            peer = self.window.client.selected_peer
            allowed = {r["kind"] for r in self.rows.values() if r["direction"]=="out" and r["peer"]==peer
                       and r["state"]=="approved"}
            if not {"compute","storage"} <= allowed:
                self.window.client.selected_peer = None
                self.note.set("目标授权已失效，请重新申请并选择设备。")

    def call(self, action, **body):
        client = self.window.client
        if "peers" in self.window.busy:
            self.note.set("正在同步设备清单，请稍后重试。")
            return
        if not client or not self.available:
            self.note.set("需要连接互助服务。普通单机服务不会开放共享。")
            return
        self.last = time.monotonic()
        def done(data):
            self.show(data)
            if action!="list":
                self.note.set("已更新。执行共享仿真须分别批准算力和任务暂存，并由提供方开启贡献。")
        self.window.background("peers",lambda:client.peers(action,**body),done,self.note.set)

    def ask(self):
        self.call("request",peer=self.target.get().strip(),kind=KINDS[self.option.get()])

    def choose(self):
        client = self.window.client
        if "peers" in self.window.busy:
            self.note.set("正在同步清单，请稍后再选。")
            return
        selected = self.tables["out"].selection()
        if not selected:
            self.note.set("请先选择清单中获准的设备。")
            return
        peer = self.rows[selected[0]]["peer"]
        self.window.background("peers",lambda:client.select_peer(peer),
            lambda _ :self.note.set("已选择 "+peer+"。点「试算模型」或在链接文件夹中选择 model.json。"),self.note.set)

    def decide(self,action):
        selected = self.tables["in"].selection()
        if not selected:
            self.note.set("请先选中一行。")
            return
        ticket = selected[0]
        row = self.rows[ticket]
        body = dict(ticket=ticket)
        if action=="approve":
            try:
                minutes = int(self.values["minutes"].get())
                if not 1<=minutes<=480:
                    raise ValueError()
            except ValueError:
                self.note.set("有效期须为 1 至 480 分钟。")
                return
            kind = next(k for k,v in KINDS.items() if v==row["kind"])
            if not messagebox.askyesno("限时授权",f"向 {row['peer']} 授予「{kind}」{minutes} 分钟？\n"
                    "只批准可信设备。SSH 仅记录意向，不会开启系统服务或修改账户。",parent=self,default="no"):
                return
            body["minutes"] = minutes
        self.call(action,**body)

    def toggle(self):
        if self.service and self.service.thread.is_alive():
            self.stop()
            return
        if not self.code or not self.available:
            self.note.set("请先连接互助服务并登记本机。")
            return
        try:
            values = {key:int(var.get()) for key,var in self.values.items()}
            if not messagebox.askyesno("允许贡献本机资源", "仅接收已授权的内置模型数值任务。仅共享设置的额度，"
                                       "不开放本地文件夹、桌面或远程命令。暂停后完成当前计算。确认开启？",
                                       parent=self,default="no"):
                return
            self.service = self.window.client.contribute(**values)
            self.start.configure(text="暂停接单")
            self.status.set("正在连接互助服务…")
        except (OSError,ValueError,Problem) as exc:
            self.note.set("请核对整数额度，CPU 1–4、内存 128–4096 MB、暂存 4–1024 MB、时长 1–480 分钟。"
                          if isinstance(exc,ValueError) else error_text(exc))

    def stop(self):
        if self.service:
            self.service.stop(wait=False)
            self.status.set("停止接收新任务，已接任务将收尾。")

    def sample(self):
        client = self.window.client
        if not client or not client.selected_peer:
            self.note.set("先申请算力和任务暂存，两项获准后选中对方并点「选为目标」。")
            return
        def create():
            import uuid
            root = client.state/"pool-projects"/uuid.uuid4().hex
            atomic_json(root/"model.json",dict(length=2,source=1,points=51))
            link = client.link(root)
            link.initialize("model.json",name="互助仿真",resources=dict(cpu=1,ram_mb=256,scratch_mb=16))
            return link
        def ready(link):
            self.window.linked.populate(link)
            self.window.tabs.select(self.window.linked)
        self.window.background("submit",create,ready)


def lab():
    """Two isolated credentials in separate windows using a local-only disposable room."""
    import tempfile
    from pathlib import Path
    from .pool import initialize
    from .gui import Window
    from .sdk import Client
    from .core import Core
    from .server import Server
    with tempfile.TemporaryDirectory(prefix="scs-room-") as temp:
        folder = initialize(Path(temp)/"room")
        core = Core(folder)
        server = Server(("localhost",0),core)
        threading.Thread(target=server.serve_forever,daemon=True).start()
        windows = []
        try:
            root = tk.Tk()
            for label,profile in (("A","client.json"),("B","connections/peer.json")):
                state = private_root()/"pool-lab"/label
                client = Client(f"http://localhost:{server.server_port}",read_json(folder/profile)["token"],state)
                top = root if not windows else tk.Toplevel(root)
                ui = Window(top,client=client,settings=state/"desktop.json")
                windows.append(ui)
                top.title("SuperComputeScheduler  ·  互助设备 "+label+"  ·  关闭 A 结束本次体验")
                top.geometry("+20+20" if label=="A" else "+82+72")
                ui.tabs.select(ui.sharing)
                ui.sharing.show(client.peers("join"))
            for i,ui in enumerate(windows):
                ui.sharing.target.set(windows[1-i].sharing.code)
                ui.sharing.note.set("配对码已预填。分别申请「算力」与「任务暂存」，切换到另一窗口审批并开始贡献。")
            root.mainloop()
        finally:
            for ui in reversed(windows):
                if ui.sharing.service:
                    ui.sharing.service.stop()
                if not ui.closed:
                    try:
                        ui.close()
                    except tk.TclError:
                        if ui.connector:
                            ui.connector.close()
            server.shutdown()
            server.server_close()
            core.close()
