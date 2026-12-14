# 架构与实现路线

## 链接项目的文件流

Windows 界面 `LinkPanel`、命令行 `link` 和 SDK 共用 `LinkedFolder`。本地清单决定选中的输入，客户端从服务目录匹配后端和版本，提交前核对摘要。上传时沿用普通作业的 UUID、授权、分块传输和 SHA-256。仅客户侧记住绝对路径。服务端的 Python 适配脚本在独立工作副本中执行入口，并把选中生成物复制到输出目录。原生批处理由专用后端输出主工程。返回时校验每个文件并保存本地回执。完整流程和例外见 [链接文件夹](LINKED-FOLDER.md)。

## 当前纵向结构

```mermaid
flowchart LR
  U[Windows Tk 客户端] --> C[后台 Connector]
  P[Python SDK / agent] --> A[同一 HTTP API + Bearer 权限]
  C --> A
  L[本地 input / result 持久磁盘] <--> P
  U <--> L
  A --> D[仓库外 SQLite / 事件 / 设备登记]
  A --> S[单节点调度器]
  S --> B[CPU RAM scratch 许可预算]
  S --> W[Windows Job Object 内 worker]
  W --> T[任务 UUID 私有 input/run/output]
  W --> V[mock / Python / MATLAB / COMSOL / FDTD / MODE / Neural training]
  A --> I[Sessions: 窗口归属与单设备控制]
  I --> G[同一 Job Object 内真实 GUI]
  G --> R[保存 revision + 文件清单哈希]
  R --> L
  R --> S
```

客户端选择本地目录，SDK 发送相对路径清单和内容，不发送本地绝对路径。服务器需要真实存放运行输入、求解中间数据和结果；大型模型会消耗网络带宽和 scratch。结果文件完成后按清单拉取、全 SHA-256 校验，再确认交付。此流程不实现网络盘挂载，也不把客户端硬盘伪装为服务器无成本直连存储。

## 状态机

```mermaid
stateDiagram-v2
  [*] --> uploading
  uploading --> queued: 全部输入 SHA256 通过 / commit
  queued --> running: 配额并发 CPU RAM 许可均可用
  running --> returning: 进程退出成功 / 冻结结果清单
  returning --> completed: 客户端校验全部文件 / ack
  uploading --> canceled
  queued --> canceled
  running --> canceled
  running --> failed
  running --> interrupted: 控制器停止或恢复发现未完成执行
  running --> completed: interactive 保存并同步后释放编辑租约
  uploading --> expired: 上传超时
  returning --> expired: 保留期限到期
  completed --> expired
  failed --> expired
  canceled --> expired
  interrupted --> expired
```

`returning` 表示计算结束、结果待取回，可在此状态停留至断线客户端重连。传输进行中由客户端记录偏移，服务端不把一个下载连接当作所有客户端的全局状态。`wait()` 在执行终态返回状态，调用者必须检查成功或失败。失败和取消也能取回已经冻结的日志/结果。重启不自动重跑已开始任务，避免重复费用和副作用；没有求解器 checkpoint 时不能承诺从求解中断处继续。

交互会话使用 wait_ui 等待真实窗口，完整资源和许可在编辑期间预留。保存经应用确认、快照复核和本地 SHA 校验后，solve_revision 先通过新任务接纳检查并复制输入，再结束编辑进程树释放租约，最后 commit 新 batch job。新任务携带 source_revision，不能把编辑会话自身标成又一次独立求解。完整 RDS/跨账户会话 broker 尚未实现，当前仅专属已登录 Windows 桌面。

神经网络是同级 training 类别：默认纯 Python MLP 真实训练；PyTorch/TensorFlow 使用管理员专属解释器的受控 Python adapter。进度数值通过原子 progress.json 进入相同事件流和状态接口。训练脚本决定 checkpoint 的完整性/频率，调度器只传输校验，不声称通用框架自动续训。GPU 资源目前不接受申请，也未实现 DDP/多节点训练或 TensorBoard 反向代理。

## 调度、估时与配额

- 接纳时预留整个任务 scratch 预算，包含 input/run/output/控制文件；输入最多占一半，为计算与结果留空间。所有未 expired 任务都占暂存配额，包括 queued 和已完成未清理的任务。用户本地目录不受服务器直接控制，SDK 检查所选 result 目录预算和剩余磁盘。
- 运行时按 CPU、RAM、GPU/VRAM（首版固定不支持分配）、独立许可池和用户并发判定。许可数是管理员配置的**预算**，不是厂商许可服务器实时 checkout。外部人工进程可使真实许可不足；需生产探测适配。
- 队列排序使用管理员优先级、每分钟 aging、最近 24 小时 CPU 秒 / 用户 weight、提交先后；可回填当前能运行的小任务。公平值由已落盘任务时间计算，重启保留。此启发式不是完整 DRF 或不可超越的预约保证。
- 每次队列快照只排序一次。`forecast.py` 与实际调度共用用户并发、会话、CPU、内存和许可预算判断。模拟时固定当前优先顺序，先尝试容纳能运行的任务，在预计释放时刻同时归还到期资源，再扫描被阻塞的任务。不会启动进程或更改真实预留。已超出申报时长的任务保留占用，依赖这些资源且无法推算开始时间的任务标为待定，其他任务仍可获得估计。
- 等待点估计为模拟开始与快照的差值。开始区间按等待时间的 0.5 至 2 倍估计，上界增加 5 秒。完成区间在开始区间两端分别加上申报时长的 0.5 和 2 倍。运行中的任务按剩余申报时间估算，上界增加 5 秒。这些是启发式范围，未按统计数据校准。未来新任务、优先级变化、超时终止和实际许可签出不在推算内。
- 单次推算最多检查 `max(20000, 4 × 排队数)` 次资源条件，防止长队列持续占用调度锁。达到上限的任务仍有顺位，但不显示未经推算的时间。这个限制只影响估算，实际调度继续检查全部待排任务。
- Windows Job Object 开启进程树关闭即终止、总提交内存上限和 CPU rate hard cap。CPU 按请求核数/OS 报告的逻辑核数换算周期份额，不是独占物理核；嵌套父 Job 可能进一步收紧。仍设置 OMP/MKL/求解器线程提示。若 OS/RDS DFSS 不支持设限则任务启动失败，不静默退为无限制。scratch 定期及退出后检查，仍有短时超额窗口。

## 模块边界

`core.py` 是调度/状态的单一写入者；`server.py` 只做有界请求、认证和路由；`sdk.py` 管传输及本地恢复；`connector.py` 做事件重连和快照；`gui.py` 只通过 SDK；`worker.py` 无 shell 构造允许的命令；`solver_bridge.py` 用管理员选择的兼容解释器加载 lumapi。运行配置与模型不属于源码。

v0.2 增加 sessions.py 管交互租约/控制权/模型版本/重排，window_stream.py 仅抓取自有应用客户区，viewer.py 显示真实 PNG 并传递输入，interactive_worker.py 运行原生示例或厂商桥接，vendor_gui_bridge.py 使用管理员选择的兼容 Python。原生输入是操作原始控件的协作适配；商业窗口消息输入不等于已通过兼容性验收。

控制器持有私有目录独占锁，同一状态不能有第二个控制器。这里没有任何旧调度器/科研任务/collector 接线。未来生产 agent 只能经明确 adapter 协议与唯一生产 authority 协作，不能自行扫描机器和抢已有队列。

## 后续阶段与验收门槛

1. 本地 MVP（本版）：真实进程、私有状态、API/SDK/Windows GUI、传输和故障测试、教程。
2. 用户自备环境验收：逐个核验商业版本/解释器/工具箱/许可，运行原始微型模型并比较结果；补充厂商许可探测及错误分类。未经实测的后端保持标记。
3. v0.2 已验证专属桌面的真实窗口绑定、编辑/保存/同步/重排；后续补 per-user Windows broker、RDP/RemoteApp 与商业控件/3D 兼容性验收。
4. 生产隔离：独立低权限工作账户或 VM、硬磁盘配额、GPU 设备分配与监测、HTTPS/身份提供者、审计/备份、安装器签名、集群节点 agent。完成后再评估多客户生产。
