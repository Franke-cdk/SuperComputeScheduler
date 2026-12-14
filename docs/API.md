# 统一 Python SDK 与 HTTP API v1（v0.8.0）

已有调度程序可以用 `from scs.sdk import ObservationBoard` 接入私有状态目录。`report()` 单向写入限定字段，`snapshot()` 不连接控制器，也不会提交任务。[上报参数、轮次与示例](OBSERVE.md)

## 自愿贡献与调用设备

专用房间使用 `client.peers("join")` 登记，`client.peers()` 获取双向授权清单。`request` 接收 `peer` 和 `kind`，`approve` 接收 `ticket` 与 `minutes`，`deny` 和 `revoke` 仅需 `ticket`。对应 `POST /v1/pool/{action}`，无参数查看用 `list`。服务按成员凭据与设备编号检查权限。

`client.select_peer(code)` 选择算力与暂存均获准的设备，随后仍用 `client.link(folder)` 提交。`client.contribute(cpu=1, ram_mb=256, scratch_mb=64, minutes=30)` 返回后台贡献对象，`stop()` 停止领取并等待收尾。内部 `pull`、`finish`、`stop` 由贡献组件调用。`resources()["pool"]` 提供在线数量、执行数和贡献上限总计。详细限制及可运行片段见[互助使用说明](SHARING.md)。

### 互助预检与排队原因

自 v0.7.1 源码版起，`client.peers()["grants"]` 的对外申请行只在授权有效且对方接单时返回 `offered` 与 `available`。算力授权仅含 `cpu`、`ram_mb`，暂存授权仅含 `scratch_mb`。SSH 意向不含余量。服务端扣除已领取且仍在执行的任务。旧协调端只有上限时，客户端不推断空闲量。

完成[双向授权并选好目标](SHARING.md#python-调用)后可在提交前检查。预检只读取基础摘要和成员权限清单，不上传模型。原始 `POST /v1/preflight` 保持原有字段，SDK 另外读取 `POST /v1/pool/list` 并在本机合并。`Client.preflight` 对直接提交的 `model-solve`、`pool-1` 任务使用 `params["peer"]`，链接项目则使用已选择的目标。

```python
report = link.inspect()["report"]
room = report.get("peer_capacity")
if room:
    print(room["offered"], room["available"], room["reason"], room["checked_at"])
print(report["state"], report["reason"])
```

`blocked` 不能提交，`waiting` 可排队，`ready` 仅表示当前检查通过。协调端有全局限制时优先显示该限制，`peer_capacity.reason` 单独说明目标设备的情况。授权不足时不返回设备余量。预计开始、等待秒数与完成时间区间在互助排队时均为空。任务所有者用 `job.status()["reason"]` 或 `client.queue()` 查看变化，`eta.constraint` 同步更新。

| 代码 | 含义 |
|---|---|
| `pool_not_offering` | 目标当前无有效贡献 |
| `pool_ram_limit` / `pool_scratch_limit` | 超出对方当前声明的内存或暂存上限 |
| `pool_busy` | 对方上限足够，已领取的任务还占用部分额度 |
| `pool_awaiting_pull` | 正在排队等领取，预检时可用则设备原因是空值 |
| `pool_waiting` | 通用等待提示，其他账号的队列视图和余量未知的旧协调端使用 |

## 开始使用

在安装版或便携版程序目录打开 PowerShell，运行 `.\runtime\python.exe -B -E -s -m scs --help` 查看命令。以下命令的 `python` 均可在该目录替换为 `.\runtime\python.exe -B -E -s`。内置环境供工作台使用。需要第三方依赖的项目请让管理员配置独立解释器，不要修改程序目录。

SDK 只需标准库。人、脚本和模型 agent 使用各自用户 token，权限完全一致；不共享管理员凭据。

## 现有项目用链接文件夹

在解压包根目录运行。将 [示例项目](../examples/linked/README.md) 复制到源码树外，`SCS_PROJECT_DIR` 指向副本，`SCS_CONNECTION_FILE` 指向自己的私有连接文件。管理员应先在隔离环境启用对应的可信 Python 版本。[安装与项目设置](LINKED-FOLDER.md)

```python
import os
from pathlib import Path
from scs.sdk import Client

c = Client.from_file(Path(os.environ["SCS_CONNECTION_FILE"]))
link = c.link(Path(os.environ["SCS_PROJECT_DIR"]))
if not link.config.exists():
    link.initialize("main.py", files=[], return_files=["results/**/*"],
                    client="Example A", project="Example project", name="Run 1",
                    resources={"cpu": 1, "ram_mb": 256, "scratch_mb": 64},
                    estimated_seconds=30, local_quota_mb=4096)
review = link.inspect()
print(review["report"])
if review["report"]["state"] != "blocked":
    # 在此确认可信脚本和输入清单。已审核的自动化流程可直接继续。
    job = link.submit(reviewed=review)
    print(job.id, job.status()["state"])
    state = job.wait(timeout=600)
    if state["outputs"] and state["state"] != "expired":
        folder = link.collect(job.id)
        print(folder.name, job.verify_results()["ok"])
    print(job.status()["state"], state.get("reason"))
```

| 接口 | 约定 |
|---|---|
| `link.initialize(entry, ...)` | 首次在本地创建配置。`files` 只列额外依赖。自动加入入口和 Python 适配脚本。同名脚本保留。`software`、`version` 可指定已登记的软件与版本 |
| `link.settings()`、`link.inspect()` | 前者读取并校验本地配置，后者读取目录服务、请求 `POST /v1/preflight` 并计算本地 SHA-256。仅向预检提交资源、版本、工具箱、时长、总大小和数量等摘要。完整 `spec` 属于私有数据 |
| `link.submit(reviewed=review, job_id=...)` | 与普通任务共用上传、提交、事件、队列、取消及配额接口。确认后再次读取，输入变化即拒绝。可预先传入 UUID，断线时用 `c.resume(job_id)`，勿用新编号重试 |
| `link.collect(job.id)` | 在原连接、原设备与链接目录下取回结果及可用失败日志，文件写入 `SCS-Results/<任务编号>/`。可用 `job.status()` 判断成功与失败 |
| `link.run(timeout=600)` | 新提交、等待并取回，返回任务目录 Path。失败也可能返回目录，检查 `c.job(folder.name).status()["state"]`。无可取文件时报告 `outputs_unavailable`。超时不取消服务端任务 |
| `c.resources()`、`c.queue()`、`job.cancel()` | 查询服务器与队列、取消当前任务。计算和查看任务均受原用户权限约束 |
| `c.prepare_model(file, project_dir)`、`c.open_local_model(path)` | 先制备本地单文件副本，需要时显式调用 Windows 默认程序打开可信原生工程。保存关闭后再以副本目录建链接 |
| `job.copy_local_model(project_dir)`、`job.open_local_model(project_dir)` | 用本地回执与 SHA-256 校验已交付工程。前者仅复制，后者复制后打开原生工程。批处理 `job.open_ui()` 仍返回 409 |
| `link.use_model_copy(path, expected=old_settings)` | `old_settings = link.settings()` 后以 `job.copy_local_model(link.root)` 创建副本，编辑保存后传入其路径，更新本项目下次求解入口。保留其他依赖与资源，复核引用后另行提交 |

Python 入口的 `arguments` 为逐项传递的字符串列表，`return_files` 为工作副本内相对 glob 列表。自动适配脚本可直接在客户项目内修改。高级配置中的 `params` 传给对应适配器，Python 的 `entry`、`project_entry`、`arguments`、`return_files` 由链接层填写。用户项目无需导入 SDK。训练项目可选管理员启用的 `pytorch-train` 或 `tensorflow-train`，服务器须预配运行环境。MATLAB 脚本选 `.m`，函数示例为 `link.initialize("example.m", params={"call": "function", "args": [2]}, toolboxes=[])`，函数名取入口文件主名。商业适配器按各自输出合同交付，Python 的路径匹配规则只供自动 Python 脚本使用。

### 离线估算服务器暂存

v0.6.2 源码版可以对已有链接配置直接运行。`output_mb` 为预计回传结果总量，默认 0。`extra_mb` 为日志、中间文件及其他余量，默认 8。两项均按非负整数 MB 填写，1 MB 按 1,048,576 字节计算。`direct_output=True` 表示项目将全部产物直接写入 `SCS_OUTPUT_DIR`，仅影响估算。

```python
import os
from scs.linked import LinkedFolder

offline = LinkedFolder(None, os.environ["SCS_PROJECT_DIR"])
plan = offline.scratch_plan(output_mb=32, extra_mb=8)
print(plan["minimum_scratch_mb"], plan["suggested_mb"], plan["shortfall_mb"])
```

也可用已连接的 `link.scratch_plan(...)`，该方法不会发网络请求。`link.inspect(output_mb=32, extra_mb=8)` 同时返回 `scratch_plan` 和原有的 `report`。`report` 反映当前申请的预检结果，`scratch_plan` 是独立的本地建议。估算参数不会写入 `spec`、上传给服务器或自动更改申请。即使预检允许提交，估算仍可能提示空间不足。

`kind` 的值为 `template_python`、`custom_python` 或 `solver`。只对当前版本生成的原样模板核算输入工作副本，允许 LF 和 CRLF 两种换行。其他情况的 `working_copy_bytes` 为 `None`。`output_copies` 在模板按规则复制输出时取 2，其他情况取 1。`suggested_mb` 是输入下限加预计结果份数乘结果量，再加余量。`shortfall_mb` 是相对当前申请的不足量，最小为 0。详见[估算算例与适用范围](LINKED-FOLDER.md#提交前估算服务器暂存)。

### 观察回传和续传进度

v0.6.1 源码版支持可选关键字 `progress=回调函数`，适用于 `link.collect`、`link.run`、`job.results`、`job.collect` 和 `c.recover("download", ...)`。仅报告当前客户端的结果取回流程。不改变 HTTP 协议，也不向服务器发送本地目录。请在上面的提交示例中替换原来的取回语句。

```python
def display(event):
    print(event["phase"], event["ready_bytes"], "/", event["total_bytes"],
          "本次接收", event["transferred_bytes"],
          "已核验", event["verified_files"], "/", event["total_files"])

folder = link.collect(job.id, progress=display)
# 仅当网络异常并存在原操作提醒时，用下面一行恢复，无需再提交
# folder = c.recover("download", job.id, progress=display)
```

每次回调收到独立字典，含 `job_id` 和上面六个字段。`ready_bytes` 是按清单顺序已处理的字节，包括复用的本地文件和当前文件的断点。`transferred_bytes` 仅累计这次调用新写入并刷盘的内容。总字节可能为 0，此时按文件数和阶段判断进度。

`checking` 检查本地文件，`receiving` 接收数据，`retrying` 等待重试，`verifying` 核验整文件，`verified` 已确认一个文件。完成本地登记才进入 `confirming`。仅收到服务确认后报告 `complete`。数据到齐仍可能校验失败。回调不含路径、文件名或连接凭据。回调同步执行，建议只更新计数或投递到队列。普通回调异常会停止该次调用的后续通知，实际传输、核验和异常处理照常执行。

### 命令行

也可以在 PowerShell 运行以下命令。首次初始化与 GUI 二选一。`--file`、`--output` 可以重复，`--software` 指定已登记的后端标识。

```powershell
python -B -m scs link init $env:SCS_PROJECT_DIR --credentials $env:SCS_CONNECTION_FILE --entry main.py --output "results/**/*"
python -B -m scs link estimate $env:SCS_PROJECT_DIR --output-mb 32 --extra-mb 8
python -B -m scs link check $env:SCS_PROJECT_DIR --credentials $env:SCS_CONNECTION_FILE --output-mb 32 --extra-mb 8
python -B -m scs link run $env:SCS_PROJECT_DIR --credentials $env:SCS_CONNECTION_FILE --timeout 600
```

`link estimate` 离线输出建议，不要求连接文件。`link check` 额外检查当前服务，原预检字段保持在顶层，并增加 `scratch_plan`。只有这两个命令接受 `--output-mb`、`--extra-mb` 和 `--direct-output`。若需调整实际申请，请在「项目设置」保存或核对并修改项目文件的 `resources.scratch_mb`，再检查和提交。

分开操作时用 `link submit` 替换 `link run`，记录打印的 UUID，任务结束后执行 `python -B -m scs link collect $env:SCS_PROJECT_DIR --credentials $env:SCS_CONNECTION_FILE --job $env:SCS_JOB_ID`。`check` 预检被阻止返回 2，`run` 或 `collect` 已取回但任务未成功返回 3，等待超时返回 4。GUI 客户端在线时会自动取回它确认的链接任务。独立 SDK 和 CLI 不会创建常驻同步进程。

## 离线诊断与修复

`link.diagnose()` 只读取本地配置并逐项检查清单内的文件是否存在。`ready` 仅表示清单中的输入可找到。正式提交仍需校验内容、版本、许可与预算。诊断返回 `file_count`、`revision` 及含相对路径 `path` 和角色 `role` 的 `missing` 列表。诊断结果属于客户私有资料。

```python
report = link.diagnose()
# 本例已确认 main.py 改名为 run.py，且只有这一项缺失。
if report["missing"] == [{"path": "main.py", "role": "entry"}]:
    updated = link.repair({"main.py": "run.py"}, revision=report["revision"])
    assert updated["ready"]
```

`replacements` 将缺失的旧相对路径映射到新的项目内路径。用 `remove=["old.csv"]` 表示只移除已不再使用的缺失依赖。所有缺失项必须一次处理，不能移除入口。适配脚本缺失时只能恢复原脚本后重新诊断。`revision` 绑定读取时的配置字节与缺失项，变化时返回 `link_repair_stale`。修复不会扫描其他目录、上传、改写程序引用或创建任务。旧任务断点仍绑定原输入。文件内容摘要由提交前核对负责。

命令行这两项不需要凭据。`diagnose` 发现缺失时输出 JSON 并返回 2，齐全时返回 0。以下示例用于仅有一个入口改名的情况。

```powershell
$report = python -B -m scs link diagnose $env:SCS_PROJECT_DIR | ConvertFrom-Json
$report.missing
# 确认旧入口和新路径后再运行下一行
python -B -m scs link repair $env:SCS_PROJECT_DIR --revision $report.revision --replace main.py run.py
```

`--replace` 和 `--remove` 可重复。修复操作没有服务端 HTTP 端点。参考[带示例的修复说明](LINKED-FOLDER.md#修复缺失的输入)。

## 普通输入目录提交

适用于独立输入目录。已有 `scs-link.json` 的项目请用上面的链接接口，以免将无关文件和旧结果一并上传。

```python
from pathlib import Path
from scs.sdk import Client

# 私有连接文件来自管理员；位置用环境变量或 private_root() 选择。
import os
c = Client.from_file(Path(os.environ['SCS_CONNECTION_FILE']))
j = c.submit(
    Path('input'), client='Example Client', project='Waveguide', name='Sweep 01',
    software='mock', version='demo-1', estimated_seconds=30,
    resources={'cpu': 1, 'ram_mb': 512, 'scratch_mb': 128},
    params={'sleep_seconds': 1},
)
print(j.id)                       # 在私有客户端恢复记录中也已先行保存
print(j.status())
print(c.resources())
print(c.queue())
status = j.wait(timeout=600)
if status['state'] in {'returning', 'completed'}:
    path = j.results(Path('result'), local_quota_mb=2048)
else:
    print(status['state'], status['reason'])
    path = j.results(Path('result'))  # 失败后的日志，尚未过期时可取
# j.cancel()
# c.resume(j.id)                  # 原输入保持不变，继续同 ID 上传/commit
# j.open_ui()                     # 本版 batch 明确返回 409，不启动假界面
```

所有恢复记录和设备 UUID 默认在仓库外私有目录；`Client(..., state_dir=...)` 可指定另一个仓库外目录。不得把 token 写入代码。SDK 拒绝远程明文 HTTP 和带凭据/路径的 origin，验证 HTTPS 默认 CA，禁用自动 redirect，防止 token 转发。HTTP localhost 连接统一到 IPv4 loopback。

## 提交前检查

使用现有连接 `c`，传入与普通 `submit` 相同的参数，省略 `job_id`。示例在包含 `input` 的本地项目目录运行，只检查，不会自动提交。

```python
options = dict(input_dir=Path("input"), software="python-demo", version="demo-1",
               resources={"cpu": 1, "ram_mb": 256, "scratch_mb": 16},
               estimated_seconds=10)
report = c.preflight(**options)
print(report["state"], report["reason"], report["checked_at"])
print(report["input_bytes"], report["minimum_scratch_mb"])
print(report["user_scratch_free_mb"], report["free"]["scratch_mb"])
if report["estimated_seconds"] > report["max_job_seconds"]:
    print("申报估时超过运行时限")
# 核对输入和报告后，如需运行，另行调用 c.submit(**options)
```

| `state` | 如何处理 |
|---|---|
| `blocked` | 当前规则不允许创建任务。按 `reason` 修正，例如 `inputs_exceed_half_scratch_budget` 表示申请应至少增加到 `minimum_scratch_mb`，还需预留运行空间 |
| `waiting` | 允许入队但当前有资源等待，例如 `waiting_license_demo` 或 `user_concurrency_limit` |
| `ready` | 当前检查未发现资源阻碍，`reason` 为 `None`。已有排队任务与后续预算变化都可能影响启动时间 |

`POST /v1/preflight` 请求正文只含 `software`、`version`、`mode`、`resources`、`toolboxes`、`estimated_seconds`、`file_count`、`input_bytes`。每项必填，SDK 会补默认值并在本地统计文件。响应还包含 `max_files`、`requested`、`free`、`free_slots` 和 `licenses`。其中并发余量只针对本账户，相关许可池按管理员配置和当前预留数计算。申请或软件检查提前失败时，许可明细可能为空。时间戳单位为 Unix 秒。

SDK 在本地检查名称、参数、路径和清单传输大小。默认不读取文件内容，传入 `expected_inputs`（如 `c.preflight(**j.draft())`）时会在本机比对 SHA-256。文件系统异常、无效表单、身份验证或网络错误会抛异常。旧服务端缺少此接口时返回 `preflight_server_unsupported`。桌面表单另查结果目录和本地限额。检查不建任务、不锁定预算，不执行模型、训练脚本或商业许可签出。实际提交始终重新核对输入与规则。

## 复用普通任务设置

在已有客户端 `c` 和原任务 `j` 上调用 `j.draft()`，会得到可传给 `c.submit` 的私有参数字典。此操作只核对原记录，不申请资源或上传文件。字典里包含本机输入路径、参数、原输入清单和资源配置，请勿整份打印或写入共享日志。

```python
# 先用上面的 mock 示例完成第一次提交
draft = j.draft()
draft["name"] = "Sweep 02"
draft["params"]["sleep_seconds"] = 2
draft["estimated_seconds"] = 12
next_job = c.submit(**draft)
assert next_job.id != j.id
if next_job.wait(timeout=600)["state"] == "returning":
    second_folder = next_job.results(Path("result"))
```

默认的 `expected_inputs` 是原清单。提交前会比较文件相对路径、大小与 SHA-256，变化时返回 `draft_inputs_changed`。如确需更换输入，建议用桌面端「核对并提交…」。脚本也可先用 `scs.common.manifest(Path(draft["input_dir"]))` 生成清单，确认内容和差异后再把这份清单赋给 `draft["expected_inputs"]`。不要在审核完成后另生成一份替换它。

需要同一服务、凭据与设备下的已登记任务，本机保留原提交记录，服务端保留原任务元数据。原始版本或模式已不可用时会拒绝复用。上传未完成请用 `c.resume`，续训请用 `j.continue_training`，已保存的模型版本请用 `j.reopen_model`。本方法不带出原任务 ID。每次调用 `c.submit(**draft)` 都会创建新编号，断线请先查恢复记录。

## 按预计清理时间取回

`c.waiting_results()` 从当前队列中选出本账户、有输出、处于 `returning` 的批处理任务，按 `expires_at` 从早到晚排列，缺少期限的排在最后。服务端只知道交付是否已确认，响应丢失时，本机可能已有副本。下面的例子按明确选定的任务编号逐项尝试首次取回。

```python
from pathlib import Path
from scs.common import Problem

def collect_selected(c, selected_ids, result_dir):
    selected = set(selected_ids)
    for entry in c.waiting_results():
        if entry["id"] not in selected:
            continue
        job = c.job(entry["id"])
        try:
            job.collect(Path(result_dir), local_quota_mb=4096)
        except Problem as exc:
            yield job.id, exc.code
        except OSError:
            yield job.id, "local_io_error"
        else:
            yield job.id, "verified"
```

在私有客户端内调用，传入选定的 ID 列表和仓库外结果目录。遍历返回的生成器才开始下载。桌面端复用相同的 `job.collect()`，并按提交记录为不同任务选择目录与限额。该方法会重新查询状态，检查本机登记、下载提醒、目标目录、断点、目录配额与磁盘空间，成功后返回本机任务目录。已有任务子目录或部分下载文件时会拒绝此次首次取回。旧服务端缺少明确的 `mine` 字段时，请升级服务后使用。

需要继续下载请用 `c.pending_operations()` 核对后单条恢复。需要明确重新下载、修复本机文件或取回失败日志时用 `job.results()`。修复可能改写同名文件，请先备份本地改动。过期时间来自服务端当前的保留规则，不能保证下载期间仍有剩余时间。

## 本地结果库

在同一客户端状态目录、原服务地址与凭据下，用以下方法离线查询已取回的任务。它们不发送 HTTP 请求，也不启动任务。

```python
from pathlib import Path
import os
from scs.sdk import Client

c = Client.from_file(Path(os.environ["SCS_CONNECTION_FILE"]))
rows = c.local_results("neural-demo")  # 省略关键词可列出全部
print(len(rows))
if rows:
    job = c.job(rows[0]["id"])
    folder = job.local_result_dir()
    report = job.verify_results()
    print(report["ok"], report["total"])
    for key in ("missing", "changed", "unreadable"):
        print(key, len(report[key]))
```

`local_results(query)` 按登记时间倒序返回任务摘要，支持客户、项目、任务名、软件、版本和 ID 子串搜索，跳过损坏的记录。`state` 为登记时的状态，可能仍为 `returning`。查询最新服务端状态需联网调用 `job.status()`。每次 `job.results(...)` 在文件校验完成后、发送交付确认前更新本机记录。如果确认失败，文件仍可离线核验，请联网处理未完成的下载确认。

`local_result_dir()` 给出最近一次取回的任务目录。`verify_results()` 不修改文件，返回清单内文件总数、是否全部通过和三组异常文件相对路径。记录不存在、损坏或整个目录不可用时抛出 `scs.common.Problem`。请保护好本地目录、业务标签和文件名，避免直接输出到共享日志。

## HTTP 约定

每个请求含 `Authorization: Bearer <private-token>`；客户端还发送随机 `X-SCS-Device` UUID，用于私有登记。设备 UUID 是审计标识，不能代替 token。无浏览器 CORS；原生 UI 通过 SDK 通信。错误体为 `{"error":"stable_code"}`，不返回基础设施异常中的路径或凭据。普通 JSON body 上限 128 KiB，二进制块上限 1 MiB。

| 方法 | 路径 | 行为 |
|---|---|---|
| GET | `/v1/catalog` | 软件 ID、版本、启用状态、toolbox、独立许可需求 |
| POST | `/v1/preflight` | [按当前服务端规则检查申请](#提交前检查)，不传文件或创建任务 |
| POST | `/v1/jobs` | 创建客户端 UUID 任务和输入清单；相同 ID/相同正文幂等，不同正文 409 |
| GET | `/v1/jobs/{id}` | 自己或管理员任务的状态、资源、输入偏移、输出清单、ETA、UI 能力 |
| POST | `/v1/jobs/{id}/verify-submission` | 仅原任务所有者可用。请求只含 `sha256`，匹配原始提交正文后返回 `verified` 及实际资源请求，不返回参数，不入队 |
| PUT | `/v1/jobs/{id}/inputs/{index}?offset=N` | 顺序追加 0–1 MiB；只接受服务器当前偏移；冲突 409 后重新查状态 |
| POST | `/v1/jobs/{id}/commit` | 全部输入 whole-SHA256 通过才入队；坏文件重置为偏移 0 |
| POST | `/v1/jobs/{id}/cancel` | 幂等取消待上传/待排/运行任务，停止本任务进程树 |
| GET | `/v1/jobs/{id}/outputs/{index}?offset=N` | 206 分块回传，最多 1 MiB，非空响应含 Content-Range |
| POST | `/v1/jobs/{id}/ack` | 客户端所有文件全 SHA 核验后确认 delivered，returning → completed |
| POST | `/v1/jobs/{id}/ui` | interactive 绑定真实窗口/控制设备；take_control=true 转移；batch 返回 409 |
| GET | `/v1/jobs/{id}/ui/frame?window=N` | 本会话自有应用客户区 PNG，无桌面回退 |
| POST | `/v1/jobs/{id}/ui/input` | pointer/text/key；校验 owner、窗口、控制设备和保存锁 |
| POST | `/v1/jobs/{id}/revisions` | request_id UUID；应用保存并生成校验快照，同请求幂等 |
| GET | `/v1/jobs/{id}/revisions/{revision}` | 模型清单/哈希/保存来源/本地同步状态 |
| GET | `/v1/jobs/{id}/revisions/{revision}/files/{index}?offset=N` | 模型分块回传 |
| POST | `/v1/jobs/{id}/revisions/{revision}/ack` | 客户端完整核验后确认 local_synced |
| POST | `/v1/jobs/{id}/solve-revision` | 新 job UUID+revision_id，可选资源/估时；接纳并暂存成功，关闭编辑租约后入队 |
| GET | `/v1/resources` | 管理预算、已预留、Windows CPU/RAM 实测、scratch 实测、GPU 数据缺失来源 |
| GET | `/v1/queue` | 排队/运行/回传等任务快照；非本用户任务隐藏客户/项目/任务名和文件清单 |
| GET | `/v1/events?after=N` | SSE，`id` 与 `data` JSON；也接受 Last-Event-ID，心跳/短连接后重连重放 |
| POST | `/v1/admin/policy` | 仅管理员；局部更新 capacity/licenses/policy/users 的允许字段 |
| GET | `/v1/admin/policy` | 仅管理员；读取规则/用户配额允许字段，不含 token 哈希、适配器路径或环境配置 |
| POST | `/v1/admin/policy/preview` | 仅管理员，预览 patch，可附 expected_revision 检测过期表单 |
| POST | `/v1/admin/policy/apply` | 仅管理员，使用原 patch 和 preview_id 核对后应用 |
| GET | `/v1/admin/support-export` | 仅管理员；公开可分享的 allowlist 状态计数 |

创建任务示例（全部虚构）：

```json
{
  "id": "34e7af90-b28b-4399-a9b3-48b8a30e2ab4",
  "client": "Example Client", "project": "Tutorial", "name": "Demo task",
  "software": "python-demo", "version": "demo-1", "mode": "batch",
  "estimated_seconds": 10,
  "resources": {"cpu": 1, "ram_mb": 256, "gpu": 0, "vram_mb": 0, "scratch_mb": 64},
  "params": {}, "toolboxes": [], "inputs": []
}
```

有文件时 `inputs` 为 `[{"path":"numbers.json","size":字节数,"sha256":"64位小写十六进制"}]`。不接受绝对路径、上级目录、Windows 特殊设备名、链接、大小写重复或文件/目录交叉冲突。默认最多 256 个文件，总输入不大于申请 scratch 的一半。未知资源、版本不匹配、未声明 toolbox、禁用后端、GPU 分配未实现或请求超过容量都会明确拒绝。

MATLAB batch 用 `params={"call":"script","entry":"demo.m"}` 或 `{"call":"function","entry":"scs_add","args":[2,3]}`；函数参数经 JSON 解码，函数名验证为单个标识符；返回单一 value 的 MAT/JSON。复杂对象、多返回值、长参数属后续接口。v0.2 Engine Desktop 桥接已编写但未商业验收。

interactive 使用已声明后端和专属 Windows 已登录桌面，默认验证例子为 model-editor / demo-1。用 `editor.wait_ui()` 等待窗口，`editor.save_model(outside_checkout_dir)` 返回 revision/local_dir，`editor.solve_revision(revision_id)` 返回新的 Job。失去响应时 `c.resume_save(request_id)` / `c.resume_solve(job_id)` 幂等恢复，详见 [GUI 教程](GUI-WORKFLOW.md)。

ui/input 示例：`{"kind":"pointer","action":"click","x":180,"y":121}`、`{"kind":"text","text":"2.0"}`、`{"kind":"key","key":"Home"}`；可附窗口描述符中的 window ID，坐标为原始客户区 PNG 像素。只读设备不能输入/保存/新建求解。accepted 只表示请求已传递，未验收的商业控件可能不响应，须检查真实画面和保存后的模型。

COMSOL manual 保存要求 confirm_saved_on_disk=true，标明 user_confirmed_disk_snapshot；不是自动保存 RPC。MATLAB Engine 保存工作区与已存文件，不捕获未保存 Editor 文本。普通 batch 的 open_ui 仍不可用。

训练使用相同 submit/wait/cancel/results，例如 `software='neural-demo', version='demo-1', params={'epochs':2000}`。任务状态额外含数值白名单 `progress`（epoch/epochs/step/steps/loss/accuracy/learning_rate），训练进度变化也触发 SSE；其他用户不可见 progress。自备训练脚本用原子写入 output/progress.json 上报，完整 params 从 worker 提供的 `SCS_PARAMS_FILE` 读取。训练 checkpoint 与普通结果同样校验/回传；恢复计算采用新任务 ID 并显式携带 checkpoint，与同 ID 网络续传不同。见 [训练教程](TRAINING.md)。

## v0.4 管理员规则预览

读取 `base = c.admin_policy()`，用 `c.preview_policy(patch, expected_revision=base["revision"])` 进行只读检查。版本号由允许查看的规则字段生成，日常用量变化不会改变它。返回 changes 列出实际变化的字段及 before、after。blockers 列出当前无法满足的限制和 minimum。只有存在改动且没有阻碍时，applicable 才为真并返回可用的 preview_id。

impact 只提供数量。retention_shortened、upload_shortened 和 runtime_shortened 是缩短期限影响的已结束、上传中和运行中任务数量。相应的 retention_due、upload_due 和 runtime_due 是已超过新期限的数量。unclaimed_due 是符合新清理条件且仍待取回的成功任务数。over_concurrency 是降低用户并发上限后超出上限的运行任务数。

使用 `c.apply_policy(patch, preview_id)` 提交原改动。服务端持锁重新校验并原子写入。普通用户返回 403，旧表单返回 409 policy_changed_reload，预览后规则、改动内容或相关任务发生变化可能返回 409 policy_preview_stale 或相应的配额错误。重新读取并预览后再决定是否提交。预览编号不能用作授权凭据。示例见[管理员教程](ADMIN.md#先预览再应用)。

## v0.4 显式恢复一个未确认操作

`c.pending_operations()` 仅列出当前连接和设备在本机登记的未完成操作，不发起网络请求。每项有 kind、id、job_id 和 started。上传记录还有任务名，求解记录有 revision_id。保存时 id 是保存请求编号，求解时 id 是新求解任务编号，这两类的 job_id 均指原编辑会话。

```python
import os

# 由本地界面或操作者核对后指定一条，不自动重放整份列表
kind = os.environ["SCS_RECOVERY_KIND"]
request_id = os.environ["SCS_RECOVERY_ID"]
if any(item["kind"] == kind and item["id"] == request_id for item in c.pending_operations()):
    recovered = c.recover(kind, request_id)
```

| kind | `recover` 返回 | 影响 |
|---|---|---|
| upload | Job | 同 ID 核对、创建或继续上传 |
| download | Path | 续传到原结果目录，沿用原限额并确认下载 |
| save | 版本字典 | 只恢复保存及本机核验，未到达过服务的请求可能保存当前内容 |
| solve | Job | 按原模型版本恢复求解请求，接纳后结束编辑会话 |

`c.dismiss_operation(kind, request_id)` 仅移除所选本机提醒，不取消服务器任务。旧版未绑定凭据的记录不自动列出。按原 ID 显式恢复旧记录时，须能在同一服务确认原任务归属。详见[风险与恢复条件](RECOVERY.md#客户端断线恢复)。

## v0.4 从本机检查点继续训练

使用 `job.continue_training(result_folder, *, additional_epochs, dataset_dir=None, job_id=None, resources=None, estimated_seconds=None)`。传入 `job.results(...)` 返回的目录和要增加的正整数轮次。返回新 Job，可用 `c.resume(job_id)` 恢复其上传。默认沿用原任务资源和估时，仍按新任务排队。详见[训练教程](TRAINING.md#从已取回的检查点新建训练任务)。

已结束的 neural-demo 任务若有可用检查点，其 `training_checkpoint` 含实际保存轮次 `epoch` 及文件清单项 `file`。新建同账户同版本的批处理时，传 `"continued_from":{"job_id":"原任务 UUID","additional_epochs":1000}`，省略 params。inputs 依次为原检查点文件清单项和原 dataset.json 输入清单项，内置数据只需前者。新任务视图的 `continued_from` 记录原任务 ID、起始轮次 epoch 与累计目标 target_epoch。最多 100000 轮。

## v0.4 从本机模型版本新建编辑任务

- `editor.reopen_model(revision_id=None, *, job_id=None, resources=None, estimated_seconds=None)` 返回新的交互 Job。省略版本号时取该会话最新的已同步版本。默认沿用原编辑任务的资源与估时。
- `solve.reopen_model()` 只使用该求解任务绑定的版本。批处理自身没有可操作窗口。使用 `new_editor.wait_ui()` 等待新任务的窗口，具体见 [GUI 教程](GUI-WORKFLOW.md#从上一次求解回到编辑器)。
- 原编辑任务的 `ui.reopen_from_local` 表示服务具备此能力。SDK 从本机私有保存记录定位模型，校验所有文件及 SHA-256，再以常规上传流程发送。上传中断用 `c.resume(job_id)` 恢复。旧任务暂存可已清理，服务端须保留版本元数据。
- HTTP 创建任务时可附加 `"reopened_from":{"session_id":"原编辑任务 UUID","revision_id":"已同步版本 UUID"}`。模式为 interactive，软件与版本、输入文件清单必须一致，省略 params，由服务从原任务恢复。只允许本人提交。新任务的 `reopened_from` 还包含 `manifest_sha256`。

## v0.4 任务归属和个人配额

队列和单任务视图的 `mine` 表示任务是否属于当前账户。已结束且仍保留的任务带有服务端预计清理时间 `expires_at`，单位为 Unix 秒。实际清理受当前策略和调度间隔影响。资源的 `my_quota` 和管理员规则中按用户列出的只读 `usage` 分别给出 running / max_running 和 scratch_reserved_mb / scratch_mb。写规则时只提交要改的字段。

自动取回是桌面客户端偏好，SDK 仍显式调用 `job.results(...)`。此方法和保存模型都要求目标在源码目录外。示例编辑窗口在 `open_ui()` 中声明 `select_all` 后才支持 `{"kind":"key","key":"SelectAll"}`。

## 事件和估时

```python
import threading
stop = threading.Event()
for event in c.events(after=0, stop=stop):
    print(event['id'], event['job'], event['state'])
    # 持久化 event['id']，下次从此 ID 恢复；按 job.status/queue 获取完整快照。
    stop.set()
```

SSE 事件按权限过滤，不带客户名、输入内容或路径。Connector 同时每两秒获取快照，断线后退避重连。GUI 断线不取消服务器任务；关闭客户端也不停止计算。事件是 at-least-once 刷新提示，消费者按事件 ID 去重。数据库历史仍在时可重放；新客户端始终先获取快照。

### v0.4.1 全局顺位与资源估时

`c.queue()` 仍按提交时间倒序返回。筛选前先看 `state`，只有 `queued` 行才有全局顺位。下面的例子只打印本人排队情况，保留全局顺位，兼容旧服务端缺少新字段的情况。

```python
mine = [j for j in c.queue() if j.get("mine") and j["state"] == "queued"]
for job in sorted(mine, key=lambda j: j["eta"].get("queue_position", float("inf"))):
    eta = job["eta"]
    print(eta.get("queue_position"), eta.get("queue_size"), eta.get("constraint"))
    print(eta.get("wait_seconds"), eta.get("start_range"), eta["completion_range"])
    print(eta["confidence"], eta["updated"])
```

| 字段 | 含义 |
|---|---|
| `queue_position`、`queue_size` | 本次全局排队顺位（从 1 开始）和排队总数。未传完、已运行或已结束的任务不计入 |
| `constraint` | 按这次快照试排时最先遇到的限制。可用时为 `null`。顶层 `reason` 来自上一次实际调度，两者可能因资源变化而不同 |
| `wait_seconds` | 预计还需等待的整秒数，向上取整。0 表示当前预算可能容纳。未知时为 `null` |
| `estimated_start`、`start_range` | 预计开始时刻与粗略区间。运行中任务返回实际开始时刻，开始区间为 `null` |
| `runtime_seconds`、`completion_range` | 申报时长、预计完成区间。已超估时或开始未知时，不给出完成范围 |
| `source`、`updated` | 估算依据和快照时间。同一次队列请求的更新时间一致。时刻使用 Unix 秒，前端按本地时区展示 |
| `confidence` | `low` 为粗估，`unknown_overdue` 表示超估时，`unknown_capacity` 表示预算不足，`unknown_horizon` 表示达到估算工作量上限，上传期间和任务结束后为 `unknown` |

估算只按当前优先顺位做资源推算，不写事件、不预留资源。结果随新任务、实际耗时和规则变化。[计算方法与限制](ARCHITECTURE.md#调度估时与配额)中说明了各区间的含义。`resources.reserved` 为预留量，`observed` 为实测值。未知硬件指标为 `null`。
