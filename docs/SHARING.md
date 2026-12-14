# 算力互助 · 先在一台 Windows 电脑上试用

[离线分步图](local-lab.html#sharing)　·　[配置软件更新](UPDATES.md)　·　[统一接口](API.md)

一台电脑可以管理自己的贡献，也可以申请其他设备的资源。普通成员只管理自己的授权。协调端管理员负责全局资源预算与排队，凭据单独保存。默认不开启贡献。v0.7.0 是小规模、可信成员的实验版。

## 一台电脑，两个方向

在启动中心点 **互助体验**，或在源码目录运行 `python -B -m scs pool-lab`。两个窗口各自使用临时房间内的独立凭据。用标题栏的 A、B 或 Alt+Tab 切换。配对码已预填。两端的本机读数来自同一台机器。

| 步骤 | 设备 A 发起 | 设备 B 提供 |
|---|---|---|
| 1 | 打开 **我能调用的设备**。选 **算力 → 申请**，等同步完成。再选 **任务暂存 → 申请** | 在 **谁能使用本机** 看两行待审批。未出现时点 **刷新清单** |
| 2 | 等两项均显示已授权 | 核对配对码，设定分钟数，依次选中两行，分别点 **批准所选**。不认识的设备点 **拒绝所选** |
| 3 | 看对方提供的额度 | 保留初始 1 份 CPU、256 MB 内存、64 MB 暂存和 30 分钟，点 **开始贡献** 并确认 |
| 4 | 刷新，选中 B 的已授权行，点 **选为目标 → 试算模型**。进入链接文件夹后点 **检查并提交…**，核对目标配对码 | 可以看到接单状态与完成数。小算例可能瞬间完成 |
| 5 | 等 **回传完成**。点 **结果与报错** 打开本地任务目录 | 点 **暂停接单** 等已接任务收尾。需要终止授权时在列表中逐项撤销 |

默认算例求解一维泊松方程。`model.json` 输入为 `{"length":2,"source":1,"points":51}`。`result.json` 的 `execution` 应为 `peer`，中心值约为 0.5，`solution.csv` 有一行表头和 51 行数值。服务端将每个结果与解析解逐点比对，客户端按清单验证完整文件。交换 A、B 再试一次，原方向的授权不会反向生效。

**使用自己的文件夹**　先选目标，再进入链接文件夹，选择一个新项目中的 `model.json`，只保留上面的三个字段。修改并保存后重新提交。模型限 4096 字节，长度范围为 0.000001 至 1000000，源强绝对值不超过 1000000，网格为 3 至 2001 的整数。每项只申请 1 份 CPU，确认内存及暂存不超过对方提供的额度。结果在 `SCS-Results/<任务编号>/`。体验中的试算项目位于私有数据目录的 `pool-lab/A/pool-projects` 或 B 对应目录。

关闭 A 会结束临时房间。请先取回结果。重开体验会生成新房间，原任务不能跨房间续传。已取回的项目文件保留在硬盘上。持久使用请建立独立房间。

## 互助任务为什么要等

以下功能使用 v0.7.1 源码的工作台和协调端。打开[互动练习](local-lab.html#peer-wait)或用上面的体验命令启动。Windows v0.7.0 仍显示原有上限和通用等待提示。

在 **我能调用的设备** 看最后一列。`CPU 0/1 · 内存 256/512 MB` 表示对方共贡献 1 份 CPU 和 512 MB 内存。现在 CPU 已被其他互助任务占用，内存还可分配 256 MB。这里仅扣除本房间内尚在执行的任务，设备自身的实时压力也可能使对方暂停接单。点击 **刷新清单** 取得新快照。

| 看到的情况 | 如何处理 |
|---|---|
| 当前未接单 | 核对是否开启贡献、连接是否正常、时长是否用完。超过约 12 秒没有新的领取轮询也会出现此状态 |
| 申请超过内存或暂存上限 | 空闲后仍无法按原额度接单。提交前可点取消，回到 **项目设置** 调整申请。也可以由对方在安全范围内自愿提高额度 |
| 目标设备有其他任务占用额度 | 上限能容纳这次申请。保持排队，等待释放 |
| 等待目标设备领取 | 额度暂时够用，等对方下一次领取。检查本身不会锁定资源 |
| 账户并发或全局预算不足 | 先满足协调端规则。提交确认框也会提示目标设备端的限制 |

**可复现实验**　B 先把内存改成 128 MB 并开启贡献。A 选择 B，点 **试算模型 → 检查并提交…**，保持 256 MB 的申请。确认框应提示超过内存上限。A 仍可确认排队。在授权有效且 B 本机余量足够时，B 暂停接单，等窗口显示已停止，再以 256 MB 重新开启。A 的原任务可以被领取，任务编号保持不变。查看 **结果与报错** 验证中心值约为 0.5。若原任务已经因授权到期中断，重新批准后需重新提交。

互助单项申请限制为 1 份 CPU、128 至 4096 MB 内存、4 至 1024 MB 暂存。超出这些硬限制或授权失效时无法提交。已提交任务的额度固定。若要修改已排队任务，先取消原任务，再按新额度提交，避免重复计算。

## 资源和权限如何生效

- 本机条形图表示本机 CPU 和内存实测使用率、暂存盘空闲比例。工作台上方读数来自协调端，预留量是调度预算。房间汇总为所有在线贡献者声明的总额，可能已被占用。对方仅在授权后看到对应项的可提供上限。
- 贡献上限是该设备所有接单的总额。1 至 4 份 CPU，128 至 4096 MB 内存，4 至 1024 MB 任务暂存。能留出时保留一个逻辑处理器，并保留 512 MB 内存及磁盘余量。已用资源变化会触发暂停。Windows [Job Objects](https://learn.microsoft.com/en-us/windows/win32/procthread/job-objects)约束子进程 CPU 和内存。固定求解器只写有界数值结果，暂存额度不等同于操作系统磁盘配额。
- 申请待处理期 24 小时。每项批准有效期和单次贡献时间分别计算，各为 1 至 480 分钟。暂停接单允许正在计算的任务收尾。撤销或到期会中断尚未交付的相关任务，已开始的短计算可能继续到本地结束，协调端拒收迟到结果。此前已交付的文件仍可取回。工作端约 12 秒没有领取轮询后从在线表移除，单次任务领取有效 35 秒。过期任务不会自动重算。
- **存储** 仅用于任务私有暂存。未开放任意文件读写、长期网盘或目录浏览。**SSH 意向** 仅记录申请和审批，不能登录。实际 [Windows OpenSSH](https://learn.microsoft.com/en-us/windows-server/administration/openssh/openssh_install_firstuse) 服务、账户和[密钥管理](https://learn.microsoft.com/en-us/windows-server/administration/openssh/openssh_keymanagement)属于系统所有者。撤销意向也不会撤销系统外单独授予的权限。
- 互助房间只接收固定内置求解器的数值数据。任意脚本、神经网络训练、GPU 与商业软件均未开放跨成员执行。它们仍需使用专属可信服务与相应安装和许可。审批不能替代系统级隔离。

## 两台电脑接入同一个私有协调端

管理员需要先准备由自己控制的测试环境。安装版可用程序目录内的 `.\runtime\python.exe -B -E -s` 代替以下命令的 `python`。由管理员在仓库外设置三个环境变量，分别为全新的空状态目录、可信 HTTPS 入口（不带路径、凭据或参数）和空闲的回环端口。

```powershell
python -B -m scs pool-init --state $env:SCS_ROOM_DIR --origin $env:SCS_ROOM_ORIGIN
python -B -m scs serve --state $env:SCS_ROOM_DIR --port $env:SCS_ROOM_PORT
```

`pool-init` 仅初始化一次。重启只运行第二条命令。使用独立空目录，禁止复用现有调度服务状态。协调端只绑定回环。跨机需管理员另行提供可信 [HTTPS](https://cheatsheetseries.owasp.org/cheatsheets/REST_Security_Cheat_Sheet.html) 网关，将同源 API 与事件流转发至回环服务，保留认证和设备头，禁止重定向，关闭事件缓冲，限制访问范围、速率和请求大小，避免记录认证头与内容。成员电脑只发起出站连接，无需各自开放入站端口。内置 [Python HTTP 服务](https://docs.python.org/3/library/http.server.html)适合受控测试。公网生产部署还需要服务加固、限流、强设备认证、隔离和独立验收，本项目未提供托管公网服务。

管理员保管 `admin.json`，用可信私密方式把 `client.json` 和 `connections/peer.json` 分别交给两个成员。每台电脑选择 **普通客户端 → 连接服务 → 算力互助 → 登记本机**，交换配对码，按上表操作。重新连接后可再点登记取得原码。凭据与设备 UUID 均须保密，UUID 只约束登记关系，不能防止凭据和设备状态同时被复制。协调端可见所提交的模型和明文任务内容，只使用可信协调端。不要把连接文件放入 GitHub、更新源或链接目录。

## Python 调用

两台设备分别运行对应片段。`device` 是本机私有连接。通过可信渠道交换 `code`。以下示例中 `other_code` 表示 B 发给 A 的配对码，`expected_code` 表示 B 已核对的 A 配对码。

```python
import os
from scs.sdk import Client

device = Client.from_file(os.environ["SCS_CONNECTION"])
code = device.peers("join")["code"]
```

A 申请两项权限。

```python
other_code = os.environ["SCS_PEER_CODE"]
for kind in ("compute", "storage"):
    device.peers("request", peer=other_code, kind=kind)
```

B 先核对请求再批准。贡献期间保持进程运行，回车停止接单。

```python
expected_code = os.environ["SCS_PEER_CODE"]
for row in device.peers()["grants"]:
    if (row["direction"] == "in" and row["peer"] == expected_code
            and row["state"] == "pending" and row["kind"] in {"compute", "storage"}):
        if input(f"Allow {row['kind']} for 30 minutes? [y/N] ") == "y":
            device.peers("approve", ticket=row["ticket"], minutes=30)
service = device.contribute(cpu=1, ram_mb=256, scratch_mb=64, minutes=30)
try:
    input("Press Enter to stop accepting work.")
finally:
    service.stop()
```

A 在新目录中准备上面的 `model.json`，两项均获准后执行。对已初始化的项目，跳过 `initialize`。

```python
device.select_peer(other_code)
link = device.link(os.environ["SCS_PROJECT"])
link.initialize("model.json", resources={"cpu": 1, "ram_mb": 256, "scratch_mb": 16})
result = link.run(timeout=90)
assert device.job(result.name).verify_results()["ok"]
```

若出现等待，确认目标在线、授权与贡献仍有效、全局并发及资源有空余。超时后先查 `device.queue()`，避免重复提交。重新连接时使用原凭据、原设备状态目录和同一个房间。
