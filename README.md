# SuperComputeScheduler

SuperComputeScheduler 是 Windows 优先的计算调度测试版，支持专属服务与独立的双向互助实验。输入、模型版本和结果持久保存在本地磁盘，服务器提供任务私有暂存。人和 agent 共用 API。项目源码采用 MIT 许可，商业软件、许可和客户模型由用户自备。

**v0.8.0 · 已有任务**　已有程序可通过 [Python SDK 或命令行](docs/OBSERVE.md) 上报批次进度、状态、反馈和版本。启动中心点 **已有任务**，选择本机私有收件目录。原调度继续管理执行和恢复。[离线图解](docs/local-lab.html#observe)

**互助任务**　在互助清单看对方可用余量和贡献上限。链接项目提交前、队列中都能查看等待原因。[排队判断练习](docs/local-lab.html#peer-wait) · [查看示例](docs/SHARING.md#互助任务为什么要等)。在源码目录运行 `python -B -m scs pool-lab` 试用。

**两个新入口**　点 **互助体验** 用 A、B 两个窗口练习授权和内置模型试算。点 **软件更新** 导入团队共用的公开 GitHub Releases 更新源，选择订阅后可自动下载，确认后安装。[分步图解](docs/local-lab.html#sharing) · [互助与权限](docs/SHARING.md) · [签名更新](docs/UPDATES.md)。默认不共享、不连接更新源。SSH 只记录意向，任务暂存不开放通用网盘。当前无托管公网协调服务、正式签名或预设发布仓库。

**链接文件夹**　在 **项目设置 → 暂存估算** 填写预计结果总量，查看工作副本、回传文件和日志的空间建议。[暂存练习](docs/local-lab.html#scratch-plan) · [回传进度与断点说明](docs/local-lab.html#transfer)。在源码目录可用 `python -m scs home` 体验。

**Windows 10/11 x64**　核对 SHA-256 后双击 `SuperComputeScheduler-0.8.0-win-x64-Setup.exe`。也可以完整解压便携 ZIP，双击 `SuperComputeScheduler.exe`。两种发行包均内含运行环境，可离线使用。安装程序尚未代码签名。[安装和卸载](docs/WINDOWS.md) · [新版界面图解](docs/local-lab.html#desktop) · [SDK / 命令行](docs/API.md)

**首次体验**　在启动中心选 **本机双角色示例 → 开始体验**。点 **链接文件夹 → 试用本地模型**，改参数并保存，再点 **检查并提交…**。已有连接文件选 **普通客户端**。自有 Python 项目需要在隔离的可信环境启用专属服务。详见[首个项目](docs/LINKED-FOLDER.md)。

1. 选择已有文件夹及入口。Python 自动生成可编辑的 `scs_adapter.py`。在 **项目设置** 多选依赖、填写参数与回传规则。
2. 仿真可先点 **本机检查模型**，用本机兼容软件编辑、保存并关闭。点 **检查并提交…** 后只上传核对的输入，按资源、许可和队列统一运行。
3. **结果与报错** 打开项目内 `SCS-Results/<任务编号>/`。仿真原生主文件可用 **复查副本…** 在本机改参再提交。商业后端需实机验收。

**项目入口改名或依赖移走了？** 重新选择原文件夹，点 **修复清单…**。可逐项指向新位置，或从清单移除已不用的缺失依赖。保留原任务与结果。参见[修复步骤](docs/LINKED-FOLDER.md#修复缺失的输入)和[离线练习](docs/local-lab.html#repair)。

**用当前电脑同时测试管理员和客户端：**运行 `python -m scs local-lab`，或双击 `Start-Local-Lab.cmd`。自动建立独立持久环境并打开两个已连接的窗口；管理员可调配额和许可，客户端内置交互模型/Python/神经网络三套预设。见 [本机操作卡](docs/local-lab.html)、[详细教程](docs/LOCAL-LAB.md) 与 [功能清单/完整产品路线](docs/PRODUCT-STATUS.md)。管理员窗口可一键执行真实验收，关闭后项目与结果保留。

**启动排错**　启动中心点 **启动检查**。检查通过后点 **启动管理员和客户端**。只想确认环境时，直接关闭检查窗口即可。无法打开窗口时，请看[启动排错](docs/WINDOWS.md#启动检查)或打开[离线操作图解](docs/local-lab.html)。

双角色示例的任务中心可点「运行 Python」「训练 XOR」「远程编辑」。本机优先的流程请点「本地建模」，保存并确认后再提交。客户端自动取回并校验结果。点「查看结果」看训练损失或仿真曲线。自定义独立输入、资源与取回方式请选「新建任务」。

**先看能不能提交。** 在「新建任务」填好表单，点 **提交前检查**。可以看到输入量、最低暂存、本人配额、当前空闲资源和许可预算。需要等待时会说明原因。检查不上传文件、不入队。先试试[用 3 份 CPU 检查本机预算](docs/LOCAL-LAB.md#提交前检查)。

**想知道还要等多久？** 在「任务中心」的状态筛选中选择 **排队中**。查看全局顺位、预计等待和当前缺少的资源。点选一行可看预计开始与完成区间。试试[排在第二，为什么还能先开始](docs/local-lab.html#dispatch)。

**想换一组参数再跑一次？** 选中本机提交的原任务，点 **复用设置**。修改草稿后点 **核对并提交…**，检查输入目录的新增、修改和移除项。只有确认后才会创建新任务。点 **撤销复用** 可恢复之前的表单。[用 XOR 做两次独立训练](docs/LOCAL-LAB.md#复用设置发起新任务)

**服务已关闭也能看结果。** 双击 `Start-Local-Results.cmd` 或运行 `python -m scs results`，打开默认本机实验室普通用户的[本地结果库](docs/LOCAL-LAB.md#离线查看本地结果)。可按任务、项目或软件查找，重看曲线，核验文件。客户端已打开时，直接点「本地结果库」。

**有好几份结果还在服务器上？** 打开客户端的「待取回」。列表按预计清理时间排序，15 分钟内可能清理的任务会标出。点 **只选临期** 或 **全选可取回**，再点 **取回所选…** 核对保存位置。详见[两项任务一起取回](docs/LOCAL-LAB.md#批量取回与临期提醒)。

想在上次结果的基础上再改一次参数？选中求解任务，点 **继续编辑… → 新建编辑任务**。客户端核验并上传当时求解用的本机模型副本，重新申请资源和许可。选中原编辑任务还可按保存时间挑选其他版本。详见[第二轮操作](docs/LOCAL-LAB.md#从结果继续编辑)。

想给 XOR 再加 1000 轮？选中已取回的训练任务，点 **继续训练…**，确认目标从 2000 轮变成 3000 轮后点 **提交续训**。系统用本机检查点创建新任务，保留原结果。详见[训练和续训](docs/TRAINING.md#在任务中心继续训练)。

断网后不确定是否提交成功？先打开 **断线恢复**，按时间和任务核对，选择一条记录点 **恢复所选**。即使创建响应丢失、任务中心还没有对应行，也能用原编号继续。[四种恢复场景](docs/RECOVERY.md#客户端断线恢复)

管理员调配额时，点 **预览规则变更** 或 **预览用户配额**，先看具体改动、最低可设值和可能受影响的任务数。核对后再点 **确认应用**。参见[规则预览与冲突处理](docs/ADMIN.md#先预览再应用)。

早期的[离线逐页教程](docs/visual-guide.html) 包含 8 个步骤、编号操作位置、真实示例截图前后对照、三个保存按钮的区别、结果取回与排错；打开文件即可浏览，不连接服务器。

**当前可运行：**零第三方依赖的本地控制器、SQLite 队列、Windows Tk 客户端、后台连接组件、Python SDK、mock/纯 Python 示例、真实 CPU 神经网络训练及 checkpoint 续训、断点传输/全文件校验、配额/许可预算、公平排序、实时事件及恢复。Windows Job Object 约束本项目进程树的生命周期和总内存。

**v0.2 新增并已验证：**真实原生模型编辑窗口的授权画面传输、应用内输入、单设备控制、保存 revision、本地 SHA 核验、释放编辑租约后重新排队求解。原创 model-editor/model-solve 实际修改参数后求解，不冒充商业软件；会话统一预留资源与许可，Windows 进程树具有 CPU 周期份额硬上限和 RAM 上限。

**需用户环境验收**　可信 Python 已用临时项目测试成功与失败回传。MATLAB batch/Engine Desktop、COMSOL batch/Desktop 磁盘快照、FDTD/MODE 可见会话与模型保存重排、PyTorch/TensorFlow 默认关闭。商业软件和框架未在本开发环境实测。

**尚未实现：**Windows 服务跨会话/RDS broker、完整 RDP/RemoteApp、原生 COMSOL mphserver、分布式 agent、GPU 分配/实测、硬磁盘配额、安全沙箱和签名安装器。交互控制器须运行于专属已登录 Windows 桌面；不兼容后端和 batch.open_ui() 仍拒绝。商业控件输入/GPU 视口待实测。

## 从源码运行（Windows PowerShell）

仅源码 ZIP 需要另装 Python。双击 `Install-or-Upgrade.cmd` 可安装源码版，或运行 `python -m scs home`。从源码生成 EXE 的步骤见源码包内的 `packaging/windows/README.md`。

安装 64 位 Python 3.11+，包含 Tcl/Tk；在本目录打开 PowerShell：

```powershell
python --version
python -m scs demo
python -m scs demo --neural
python -m scs interactive-demo
python -m unittest discover -s tests -v
python -m scs scan
```

`demo` 启动临时隔离 API、提交纯 Python 计算、取回并验证结果，随后停止并清理。无需安装依赖、账户、商业软件或网络下载。预期 JSON 包含 `state: completed`、`sum: 10`、`sum_squares: 30`。

`demo --neural` 真实训练 2-4-1 网络学习 XOR；预期 labels=[0,1,1,0]、accuracy=1、loss<0.05，并验证模型/checkpoint/训练指标回传。它不是假训练或预置输出。

`interactive-demo` 打开真实编辑窗口与客户端实时画面。将 Length 改成 2.0，点 保存并排队求解 后通过同一队列求解，中点解应为 0.5。临时 demo 退出会清理数据；持久使用见 [交互教程](docs/INTERACTIVE.md)。旧配置先停服运行 `python -m scs upgrade-config`，保留原 token 和预算，仅增补定义。

持久体验（默认私有数据在当前账户应用数据目录，**仓库外**）：

```powershell
python -m scs init
python -m scs serve
```

另开终端在同一代码目录运行：

```powershell
python -m scs gui
# 或运行 Start-Client.ps1
# 也可不用 GUI：
python -m examples.python.submit
```

GUI 点击 **连接服务**，选择 `init` 打印的私有目录中的 `client.json`；管理员专用 `admin.json` 不分发。在「新建任务」中选择仓库外的项目、输入及结果目录，input 中放示例 `numbers.json`，选择 `python-demo / demo-1`，提交并取回结果。

## 从这里继续

| 内容 | 入口 |
|---|---|
| 图解上手、逐页教程与截图前后对照 | [图解入口](docs/VISUAL-GUIDE.md) / [离线图文版](docs/visual-guide.html) |
| 本机管理员+客户端、可视化规则、持久测试 | [本机实验室](docs/LOCAL-LAB.md) / [操作卡](docs/local-lab.html) |
| 当前实现、待验收项目和完整产品路线 | [功能清单](docs/PRODUCT-STATUS.md) |
| 具体需求和禁止接管现有系统的边界 | [REQUIREMENTS.md](REQUIREMENTS.md) |
| Windows 从零安装、连接、提交、观察、取回 | [Windows 教程](docs/WINDOWS.md) |
| 管理员部署、用户、版本、配额、许可、清理 | [管理员教程](docs/ADMIN.md) |
| SDK 与 HTTP 约定 | [统一 API](docs/API.md) |
| 真实 GUI 会话及 RDP/RemoteApp | [真实界面设计](docs/INTERACTIVE.md) |
| 本地操作仿真界面、改参数、保存再求解 | [GUI 操作流程](docs/GUI-WORKFLOW.md) |
| MATLAB / FDTD / MODE / COMSOL 配置和验证 | [求解器教程](docs/SOLVERS.md) |
| 神经网络训练、PyTorch/TensorFlow 与 checkpoint | [训练教程](docs/TRAINING.md) |
| 断线、重启、失败和结果恢复 | [故障恢复](docs/RECOVERY.md) |
| 架构、状态机、调度与实现路线 | [架构](docs/ARCHITECTURE.md) |
| 开源脱敏、运行态隔离和发布检查 | [隐私边界](docs/PRIVACY.md) |
| 官方依据及核对日期 | [官方资料](docs/OFFICIAL-FACTS.md) |
| 本次实际验证范围 | [验证记录](docs/VALIDATION.md) |

源码直接运行即可。可选 `python -m pip install -e .` 安装 `scs` 命令；该命令可能下载 setuptools，离线使用不需要安装。默认控制器只绑定 loopback；生产连接须通过经过配置的 HTTPS 入口，SDK 拒绝向非本地 HTTP 发送凭据。当前版本用于隔离评审和可信任务试运行，不宣称已经通过多客户生产部署验收。
