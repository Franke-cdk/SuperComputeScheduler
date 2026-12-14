# 管理员部署与规则

**Windows 本机单节点**　在启动中心点 **管理端和服务 → 启动管理端**。也可从源码目录运行 `python -m scs station`。此服务单独使用私有根目录下的 `server/`，默认端口 8765，仅监听本机。管理员点 **打开普通客户端** 即可用独立凭据试运行。关闭管理窗口也会关闭此服务。顶部 CPU 折线是主机采样，预留量和许可预算按调度规则计算。默认停用任意 Python 脚本，仅在隔离的可信环境且服务停止时通过 **可信 Python 设置** 显式启用。详见[链接文件夹与升级](LINKED-FOLDER.md)。

下文的 `init`、`serve` 操作用于独立部署。维护 `station` 数据时，为 `provision-user` 等命令明确指定 `--state` 指向该私有 `server/` 目录。避免启动两个占用同一端口的实例。管理窗口打开的普通客户端使用该目录下的 `client-state/`，命令行若要恢复相同设备的任务，应将 `SCS_CLIENT_STATE_DIR` 与它保持一致。切勿发送管理员连接文件。

v0.4 提供原生管理员窗口：`python -m scs admin --credentials $env:SCS_ADMIN_CONNECTION_FILE`。在同一台电脑测试服务端/管理员/普通客户端，可直接运行 `python -m scs local-lab`；见 [本机教程](LOCAL-LAB.md)。读取和修改规则均经权限校验的统一 API；面板不接收/显示 token 哈希。

## 在全局任务队列解释等待

v0.4.1 的 **全局任务队列** 优先列出正在运行的任务，随后按当前全局顺位列出待排任务。管理员可查看运行与排队数量、快照更新时间、实际或预计开始时刻和等待原因。切换客户端过滤条件不影响服务端顺位。切勿只凭时间待定就增加许可预算，先确认是账户并发、交互会话、内存还是许可不足。资源变化后刷新估计，无需取消重提。[三种排队情景](local-lab.html#dispatch)

## 隔离试运行

先在专属账户/目录部署本项目，使用独立私有 state。不要把旧队列、锁、数据库或配置复制进来，也不要接管已有生产求解器。默认只绑定 loopback，默认 mock/python-demo；这是可审阅 MVP，不附带 Windows 服务注册、生产 HTTPS 网关或商业软件安装。

```powershell
python -m scs init
python -m scs serve
```

私有状态含随机用户/管理员凭据、token 哈希配置、SQLite、设备登记、日志、任务目录与客户端恢复记录。源代码外的目录不等于已加密：Windows 下通过目录属性 → 安全，将访问限制为运行账户及必要管理员；部署账号的用户配置缓存也应视为私有。备份私有状态须独立加密存放，禁止加入开源附件。

远程试用需管理员单独配置有效证书的 HTTPS 反向代理，转发到 loopback API，并允许 Authorization/X-SCS-Device、SSE、1 MiB 请求块，关闭 SSE 缓冲，设置合理连接和请求限制。连接文件只包含客户端访问 origin 和该用户 token。SDK 验证证书；不提供关闭验证开关。身份提供者、TLS 自动化和公网生产加固不是此版交付，不应直接暴露标准库 HTTP server。

## 用户、设备与权限

默认 `demo` 是虚构演示用户，`admin` 是管理员。真实部署在停服后运行 `provision-user` 创建独立用户凭据；使用仓库外的客户名映射把内部 alias 对应到真实客户。每位用户/agent 用独立 token，不共用 admin。设备 UUID 由客户端随机生成，在服务器 devices 表记录最近访问，不采集硬件序列号/主机名。

```powershell
# 先 Ctrl+C 停止本项目控制器；alias 使用内部不含姓名的标识。
python -m scs provision-user --alias customer-a
# 重启后生效；新凭据保存在 init 打印的私有目录 connections 下。
python -m scs serve
```

新增 alias 时默认复制演示用户的配额；`--rotate` 为已有普通用户轮换凭据。轮换需要把新的私有连接文件交给该用户；不要在聊天/提交记录中打印 token。角色和已有管理员凭据不通过此命令升级。私有 config 保存 token 的 SHA-256；原始 token 只在私有连接文件。认证不使用模型共享管理员密钥。

## 先预览再应用

在「资源与保留规则」修改全局设置后点 **预览规则变更**。在「用户配额」选中某一用户，修改后点 **预览用户配额**。预览只检查本页或所选用户的改动，不会写入规则、停止计算或清理文件。

| 预览提示 | 建议操作 |
|---|---|
| 至少需要某个数值 | 预算要覆盖当前预留，以及已接纳的每个上传中或排队中的任务。按提示调高，或等相应资源释放再预览。 |
| 任务保留期缩短 | 检查已到新清理时间的数量，其中包括仍处于「待取回」的成功任务。用户应先取回重要文件。 |
| 上传有效期缩短 | 按最近一次上传活动时间计算。超过新期限的未完成上传可能在下一次检查时被清理。 |
| 运行时限缩短 | 超过新时限的运行任务可能在下一次调度检查时被停止，包括正在编辑的交互会话。 |
| 并发上限低于正在运行的数量 | 允许调整。当前任务继续，后续任务要等空位。降低 CPU、内存、交互会话数或许可预算仍需满足预留。 |
| 规则或影响发生变化 | 点「重新读取规则」后再预览。保留本机已编辑的数值，未编辑的字段使用服务器最新值。同一字段被别人改动时，尤其要核对最新值和草稿。 |

点 **返回修改** 可以继续编辑，点 **撤销本页修改** 或 **撤销此用户修改** 恢复到上次读取或应用的数值。草稿只在该窗口存续期间保留。确认应用前仍可取消。已应用的规则如需调回，请重新编辑并预览，已清理的文件不会随规则恢复。

**确认应用** 会再次校验规则、实时预留及受影响的任务。如果申请已经不满足最低要求，服务器拒绝写入。如果预览后有新的任务达到缩短后的清理或超时时间，需要重新预览。预览不锁定队列，实际执行仍以服务端检查时的状态为准。若应用时断网，请先重新读取并核对当前生效值。

## 配额、资源、优先级

停服后可以调整私有 `config.json`。在线修改可通过 SDK 先预览。下面使用虚构用户，先运行第一段查看结果。

```python
from scs.sdk import Client
import os
a = Client.from_file(os.environ['SCS_ADMIN_CONNECTION_FILE'])
base = a.admin_policy()
patch = {'users': {'demo': {'max_running': 2, 'weight': 2}}}
review = a.preview_policy(patch, expected_revision=base['revision'])
print(review['changes'], review['blockers'], review['impact'])
```

只在私有控制台核对这些信息。确认拟修改的各项值及影响后，再执行下面的调用。

```python
if review['applicable']:
    a.apply_policy(patch, review['preview_id'])
```

普通用户无法调用这些管理接口。旧的 `update_policy(patch)` 仍支持已授权脚本直接更新，执行时会检查合法性、预留和任务需求，不提供预览版本冲突检查。面向管理员的工具应使用上述两步接口。

CPU 单位为逻辑核申请数，RAM/scratch/VRAM 为 MiB（界面简写 MB）。容量是管理员划给本调度器的预算，应扣除系统和其他服务的需要，不会自动接管整机算力。`max_running` 限用户并发；`scratch_mb` 限该用户所有未清理任务的申请总量；weight 调整近期 CPU 秒的公平份额，priority 加 aging 决定优先级。降低容量不允许小于已有预留或把现存待执行任务变成永不可运行；修改后以当前任务快照复查。

默认保留完成/失败/取消/中断任务 scratch 24 小时，上传停滞 1 小时过期，按 tick 自动清理；不会清理 queued/running 的输入。回传确认不代表立即删除，仍按计算完成时的保留期限。终端元数据目前持续留在私有 SQLite；长期运行需规划外部私有归档/数据库保留功能，不能把文件 TTL 误认为数据库 TTL。用户本地 result 为持久存储，服务器不会代替用户备份。

## 软件、版本、解释器、toolbox 和许可

v0.2 增加 policy.max_interactive_sessions（默认 2），交互会话也占 max_running 与完整资源/许可预算。adapter.interactive_licenses 可声明 CAD+引擎合计池，交互自动预留全部已声明 toolbox；预算不等于实时厂商 checkout。保存并排队求解 先核验本地模型，再关闭编辑进程树释放原租约并入队。

旧配置在本项目停服后运行 `python -m scs upgrade-config`，只增补缺失定义/GUI 字段/会话限额，保留 token、路径、容量和已填字段，不启用商业 interactive。必须在专属已登录桌面启动，尚无 Session-0/跨账户 launcher；见 [交互边界](INTERACTIVE.md)。

在私有 `adapters` 中复制条目形成不同 ID，例如 `matlab-release-a`、`matlab-release-b`；每项配置精确 `version`、管理员控制的 `executable_env`、`licenses`、能力列表和所需环境变量名。值通过服务启动时的私有环境传入，不写进仓库。请求必须匹配该 ID 的 version；当前版本来源是管理员声明，不是自动检测。

启用前在隔离账户核查 `python --version`、MATLAB `version/ver`、COMSOL `-version`、lumapi 对应安装目录/解释器和各软件的许可类型；记录在私有配置维护记录中。改变软件/解释器路径或升级后重新验收。启用可信用户代码将获得该运行账户权限，应使用专属低权限账户/VM；Job Object 不能替代安全沙箱。

许可池必须独立填写：`licenses.matlab=1` 并不由安装了几个 MATLAB 版本推导；不同版本可共用同一个池。MATLAB toolbox 先在 adapter 的 `toolboxes` 列表声明，再在 `toolbox_licenses` 将每个能力映射到独立池，例如 `Optimization_Toolbox -> matlab_optimization`；请求该 toolbox 时额外预留一个池 token。COMSOL 模块/FDTD 引擎/HPC 授权也可用独立池和 adapter 配置表示。不要默认 `-usebatchlic`：COMSOL 是否有对应 batch 授权需管理员核实。

默认无 GPU 分配支持，GPU/VRAM 请求会明确拒绝，即使管理员修改预算。不要通过增加一个数把未实现的设备隔离当成已交付能力。看板的 license 是预约/预算，GPU 实测显示不可用，CPU/RAM 主机实测也包含其他进程。

## 诊断导出

```powershell
python -m scs support-export --credentials $env:SCS_ADMIN_CONNECTION_FILE --output support-summary.json
python -m scs scan
```

support-summary 仅包含产品版本和任务状态计数，可在审阅后分享。**不要分享原始 SQLite、config、连接文件、求解器 stdout/stderr、模型、绝对路径或硬件截图**；这些是私有运行材料。源码扫描只能发现一部分泄漏，发布前还需人工和独立 secret scanner 检查。详见 [隐私设计](PRIVACY.md)。
