# 已有任务 · 保留原调度，在本机集中查看

适合已有执行程序或已有排队系统的项目。启动中心的 **已有任务** 读取本机专用目录中的最新状态。每个项目有独立代号和显示名。项目仍由原系统运行、停止和恢复。没有设备授权、算力预留、脚本执行、服务登录或自动迁移。此看板与主动提交到 SCS 的任务队列分开。

## 五分钟体验

在源码目录打开 PowerShell。Windows 安装版和便携版可在程序目录用 `.\runtime\python.exe -B -E -s` 代替 `python`。先设一个尚不存在的私有目录。避免放在仓库、程序目录、客户项目或共享网盘中。

```powershell
$env:SCS_BOARD = Join-Path $env:LOCALAPPDATA "SuperComputeScheduler\observations-demo"
python -B -c "import os; from scs.sdk import ObservationBoard; ObservationBoard.create(os.environ['SCS_BOARD'],{'alpha':'Demo A','beta':'Demo B'})"
python -B -m scs observe --folder $env:SCS_BOARD --report alpha --state running --feedback progress --cycle 1 --done 12 --total 30
python -B -m scs observe --folder $env:SCS_BOARD --report beta --state unknown --feedback visibility --policy hold --revision 1.2.0 --scope sample
python -B -m scs observe --folder $env:SCS_BOARD --gui
```

建目录命令只执行一次，重复执行会拒绝覆盖。也可从 **启动中心 → 已有任务** 选择上面的目录。A 显示 12 / 30，选中后进度条为 40%。B 收到“要求暂停”，实际状态未确认，详情显示验证范围为抽样。超过 15 分钟没有收到新的报告，运行中计数自动减少，旧批次数仅供参考。读取刷新周期为 3 秒。去掉 `--gui` 可查看 JSON。

## 接入自己的程序

1. 在专用目录中使用 `sources.json` 管理代号和本地显示名，例如 `{"alpha":"Demo A","beta":"Demo B"}`。只接受小写字母开头的代号，后面可用小写字母、数字、下划线和短横线，总长最多 32。每个目录最多 100 个来源。调整映射后重新选择目录。
2. 在已有程序完成一批并确认进度后，上报一次。已有执行逻辑不变。上报失败应单独处理，避免触发计算程序的重试逻辑。将下面的示例放在能导入 SDK 的环境中。每个代号仅指定一个写入方。
3. 操作方和监控程序都应使用同一轮次及同一统计口径。断线恢复后传入最新已确认的累计值，原控制器自行决定如何恢复计算。同轮次禁止批次数倒退、总量改变或重开已结束的任务。新一轮显式增加 `cycle`，不会重新启动此前的任何任务。

```python
import os
from scs.sdk import ObservationBoard
from scs.common import Problem

board = ObservationBoard(os.environ["SCS_BOARD"])
try:
    board.report("alpha", "running", "progress", cycle=1, done=18, total=30)
except (OSError, Problem):
    print("Status update skipped. Check the local board.")
row = board.snapshot()["alpha"]
print(row["state"], row["freshness"], row.get("done"), row.get("total"))
```

| 参数 | 含义 |
|---|---|
| `state` | `running`、`queued`、`paused`、`idle`、`complete`、`failed` 或 `unknown`。只根据可核实的运行信息填报 |
| `feedback` | `progress`、`recovery`、`quota`、`priority`、`storage`、`license`、`gpu`、`compatibility`、`visibility` 或 `other` |
| `cycle`、`done`、`total` | 非负轮次，默认 0。累计完成和总数成对提供，总数须大于 0。完成时两者应相等 |
| `policy` | `hold` 代表原系统有暂停要求，`unknown` 表示无法确认。此字段不会发送控制指令 |
| `reason` | 可选的排队原因 `cpu`、`ram`、`storage`、`license`、`gpu`、`policy`、`unknown` |
| `revision`、`scope` | 可选三段数字版本号以及 `sample`、`partial`、`full`、`unknown`。仅代表来源方声明 |

## 不使用 Python 的来源

写入对应代号的 UTF-8 文件，例如 `alpha.json`。最小内容为 `state`、`updated`（观测时 Unix 整秒）和 `feedback`。用临时文件和原子替换，大小不超过 4096 字节。直接写文件时请由来源方自行保证轮次和顺序。SDK 的顺序检查只约束使用 `report` 的写入方。含额外字段、未来超过 60 秒、重复键或格式异常的记录会单独标红。来源未报告时显示“未收到”。禁止用当前时间重复刷新过期记录。

## 数据与权限边界

显示名与文件留在私有目录。不要上报用户名、主机名、地址、代码、凭据、模型、原始日志或结果内容。`snapshot` 不返回本地显示名和路径，来源代号、时间与进度仍属于私有数据。目录读写权限由系统管理，快照未加密，也不证明来源身份。只接收可信写入方的上报。远程桌面可登录、状态为 `idle` 或有暂停要求均不提供新的可调度额度。要主动提供算力，请在独立获准的设备上按[算力互助](SHARING.md)完成登记、逐项审批和限时贡献。
