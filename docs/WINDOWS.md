# Windows 从零运行

**推荐入口**　Windows 10/11 x64、已登录的桌面和 .NET Framework 4.x。管理员与客户使用同一份安装包。安装版和便携版自带 Python 3.13、Tcl/Tk 和 SQLite。无需安装系统 Python 或下载第三方模块。商业软件与许可需自备。

1. 从可信渠道获取安装 EXE 和对应的 `.sha256` 文件。在下载目录打开 PowerShell，用 `Get-FileHash .\SuperComputeScheduler-0.8.0-win-x64-Setup.exe -Algorithm SHA256` 核对摘要。安装程序尚未代码签名。校验和能发现文件变化，来源仍需独立确认。请遵循单位的软件安装规定。
2. 双击安装 EXE，完成后选 **打开启动中心**。默认安装到 `%LOCALAPPDATA%/Programs/SuperComputeScheduler`。当前用户可从桌面及开始菜单启动。试用时也可完整解压 `SuperComputeScheduler-0.8.0-win-x64-Portable.zip` 到新目录，双击其中的 `SuperComputeScheduler.exe`。
3. 点 **本机双角色示例 → 开始体验**。客户窗口中点 **试用本地模型**，修改并保存模型，点 **检查并提交…**。管理员窗口可看队列和占用。客户窗口点 **结果与报错**。参见[实际界面](local-lab.html#desktop)与[已有项目操作](LINKED-FOLDER.md)。
4. 要使用管理员提供的服务，在启动中心选 **普通客户端 → 连接服务**。只使用自己的连接文件。要在同一台电脑管理专属服务，选 **管理端和服务 → 打开普通客户端**。两者均与双角色示例隔离。

**新增入口**　在启动中心点 [互助体验](SHARING.md)，无需外网即可体验两个窗口分别申请与批准资源。点 [软件更新](UPDATES.md) 可导入同一个 GitHub 仓库和发布证书指纹。当前试用包未签名，未绑定真实仓库。

**升级或卸载**　先结束活动任务、取回结果并备份私有目录。退出工作台、管理端和启动中心。安装版双击新版 EXE 覆盖更新，便携版解压到新目录。卸载安装版可在 Windows 的“已安装的应用”中选择 SuperComputeScheduler，或双击程序目录中的 `Uninstall.exe`。默认私有目录 `%LOCALAPPDATA%/SuperComputeScheduler`、外部项目和结果保留。请不要将工作文件放进程序目录。详见[升级与切回](LINKED-FOLDER.md#升级与切回)。

**如果启动中心打不开**　先检查是否完整解压。在程序目录运行以下命令，第一条校验随包文件清单，第二条检查桌面环境。退出码 0 表示校验通过。失败时保留私有数据，重新安装或解压可信的完整包。

```powershell
(Start-Process .\SuperComputeScheduler.exe -ArgumentList '--verify' -Wait -PassThru).ExitCode
.\runtime\python.exe -B -E -s -m scs.doctor --json
```

本机一键体验见[新版中文操作卡](local-lab.html)。早期界面说明可看 [8 步图解上手](VISUAL-GUIDE.md) 或直接打开 [离线逐页教程](visual-guide.html)，再按本文部署。图文版区分本机自测与已有管理员连接文件的客户操作。

## 启动检查

安装版或便携版点 **启动中心 → 启动检查**，可以只检查或继续启动两个角色。以下 `.cmd` 和系统 Python 的步骤面向源码包。安装版与便携版运行命令行时，在程序目录将 `python` 替换为 `.\runtime\python.exe -B -E -s`。

1. 将源码压缩包**完整解压**到一个新文件夹。打开能同时看到 `scs`、`docs` 和 `Check-Setup.cmd` 的那一层。不要只复制启动脚本。
2. 双击 **Check-Setup.cmd**。已有带 Tcl/Tk 的 Python 3.11+ 时，会出现中文检查窗口。它核对 Python、程序文件、桌面组件、SQLite、实验室目录、临时读写和离线图解。看到「需处理」时按行内提示修复，再点 **重新检查**。「提醒」表示该项需要注意，但仍可尝试启动。
3. 只想查看教程可点 **打开离线图解**。准备运行时点 **启动管理员和客户端**。如果管理员窗口已打开，请从那里点 **打开普通客户端**。离线查看已有结果时用 `Start-Local-Results.cmd`。

| 看到的情况 | 优先处理 |
|---|---|
| 没有检查窗口，命令行提示 Python | 安装带 Tcl/Tk 的 64 位 Python 3.11 或更高版本，再打开新终端确认 `python --version` 或 `py -3 --version`。启动脚本不会为你安装软件。 |
| 桌面组件缺失或无法初始化 | 在 Python 安装程序中补选 Tcl/Tk，在已登录的 Windows 桌面重试。没有可用的 Tk 时会改用文字提示。 |
| 程序文件缺失或无法解析 | 确认解压完整，使用新目录，避免旧版和新版文件混用。 |
| 目标目录已有其他内容，或实验室标记异常 | 保留原文件，切勿清空目录。使用新的专用空目录测试。有需保留的实验室时先备份并核对原文件。 |
| 临时读写失败 | 检查当前账户对目标目录和上级目录的权限以及剩余空间。可在 PowerShell 中为 `$env:SCS_PRIVATE_DIR` 指定仓库外的本地专用位置。 |
| 检查通过但启动提示已运行或端口占用 | 先找已打开的管理员窗口。端口被其他应用占用时，可改用独立测试目录。不要删除锁文件、结束其他应用或覆盖已有实验室。 |

**命令行检查**可从解压目录的 PowerShell 运行。需要协助时可点 **复制脱敏摘要**，或使用第二条命令。仅分享核对过的状态代码。

```powershell
python -m scs doctor
python -m scs doctor --json
```

指定自定义实验室时，先将 `$env:SCS_LAB_DIR` 设为仓库外的专用目录，再执行下面两条命令。第二条命令会真正启动实验室。双击入口使用默认实验室。

```powershell
python -m scs doctor --state $env:SCS_LAB_DIR
python -m scs local-lab --state $env:SCS_LAB_DIR
```

检查本身不会启动服务或计算任务。读写测试在最近可用的上级目录中创建、改名并清理独立临时文件。它不初始化目标目录，不验证已有数据库内容、控制器锁、端口能否绑定、求解器或商业许可。命令行退出码 0 表示通过或有提醒，1 表示有失败项。已能启动后，需要实际验证求解与传输时，按[本机验收教程](LOCAL-LAB.md#自动跑一遍验收)继续。

## 1. 环境和私有目录

源码版需要用户自备 64 位 CPython 3.11+，勾选 Tcl/Tk。确认 `python --version` 与 `python -m tkinter` 可用。桌面安装无需管理员权限。控制器随前台管理窗口运行，当前版本没有注册 Windows 后台服务。

在解压后的代码根目录打开 PowerShell。所有真实项目、连接文件、目录映射和结果放在仓库外；不要把实际路径写进 README、脚本或工单。默认使用当前账户应用数据下的 SuperComputeScheduler 私有目录。也可先给 `$env:SCS_PRIVATE_DIR` 赋一个你选择的**仓库外**目录；这里不提供真实机器路径。

```powershell
python -m scs demo
python -m scs init
```

`init` 打印私有目录，创建 `config.json`、用户 `client.json` 和管理员 `admin.json`。只把各用户自己的连接文件给对应用户；两份示例凭据各自随机生成，不在源码里。确认私有目录 ACL 只有账户和必要管理员可访问。重复 init 会拒绝覆盖，保留原 token/队列。

## 2. 启动和连接

```powershell
python -m scs serve
```

该终端显示 loopback API ready；不要关闭。另一个终端在代码根目录执行：

```powershell
python -m scs gui
```

点击 **连接服务** 选择私有 `client.json`。连接状态变为 Connected；CPU/RAM/GPU/VRAM/scratch 显示预约条，下面显示真实 CPU/RAM 观测和许可预约/预算。GPU 实测 collector 尚未提供，会显示未接入。

## 3. 本地项目和第一次提交

1. 在仓库外建立一个项目文件夹，其中建 `input` 和 `result`。把 `examples/python/input/numbers.json` 复制到自己的 input；不要把真实结果写回仓库。
2. GUI 选择 **新建任务 → 项目目录**；默认填入其 input/result，也可独立选择三个目录。项目名和客户名仅保存在私有运行状态。
3. 软件选 `python-demo`，版本 `demo-1`，CPU=1、RAM=256 MB、scratch=64 MB、预计运行=10 s，params 为 `{}`。
4. 点 **提交前检查**。先看文件数和总量，再比较本次申请和当前可用预算。显示「当前无法提交」时，按提示调整后再查。显示「可以提交，当前需要排队」时可以先入队。确认目录无误后点 **提交任务**。列表会依次出现 uploading/queued/running/returning。选择任务查看申请资源、复制完整 ID、等待原因和 ETA 来源/区间/更新时间。[检查结果和修正示例](LOCAL-LAB.md#提交前检查)
5. 未启用自动取回时点「取回结果」。客户端保存至 `result/<任务UUID>/`，检查每个文件 SHA-256 后才确认 completed。打开 `result.json`，预期 count=4、sum=10、sum_squares=30；stdout 含 demo_started/demo_completed。
6. 切换到 **本地结果库**，搜索 `python-demo`，选中刚才的记录。点 **核验全部文件** 检查本机副本，双击查看合计与平方和。独立客户端关闭后，使用原连接文件运行 `python -m scs results --credentials $env:SCS_CONNECTION_FILE`，即可在服务离线时重看结果。默认实验室可直接双击 `Start-Local-Results.cmd`。[其他启动方式](LOCAL-LAB.md#离线查看本地结果)

可用 `params={"sleep_seconds":20}` 提交几个任务观察资源与许可等待，不要用估计时长控制真实运行时长。要停止任务用 取消任务；关闭 GUI 只断开连接。

多项任务可打开 **待取回** 标签，按预计清理时间处理。点 **全选可取回 → 取回所选…**，核对各自的目录和限额，再确认。临期项会高亮。已登记或有断点的任务请先核查原记录。[操作与示例](LOCAL-LAB.md#批量取回与临期提醒)

若要重复运行，选中刚才的 Python 任务，点 **复用设置**，修改名称、资源或输入，在 **核对并提交…** 中检查文件变化后确认。需要修改保存过的模型时请用 **继续编辑…**。[复用、续训和断线恢复的区别](LOCAL-LAB.md#复用设置发起新任务)

## 4. 无 GUI 的统一 API

```powershell
python -m examples.python.submit
```

该脚本把虚构输入复制到私有教程项目，通过同一 API 提交、等待、取回并断言结果。远程客户端把 `$env:SCS_CONNECTION_FILE` 指向管理员提供的私有连接文件；源码无需任何服务器地址。完整接口见 [API](API.md)。

## 5. 断线与恢复

GUI 自动重连同一 endpoint，重新显示服务器快照。部分上传任务选择 继续上传，输入必须保持不变；SDK 也可 `c.resume(id)`。已完成但未下载的任务选 取回结果，已有部分分块继续取回。创建请求丢失时 ID 已在私有 `client-state/jobs/` 保存，用原 ID 恢复，不要重新提交另一任务。详见 [恢复教程](RECOVERY.md)。

在「新建任务」中可选择 model-editor / interactive，点击 打开实时界面 打开真实原生编辑器的实时画面，修改参数并 保存并排队求解。模型存入项目 models，结果仍用 取回结果。商业 GUI 待用户环境验收，batch 仍不可用，见 [交互教程](INTERACTIVE.md)。
