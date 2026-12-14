# GUI 操作、模型版本和商业适配教程

从 v0.5.0 起，优先用[链接文件夹执行本机检查、批量求解与完整主工程复查](LINKED-FOLDER.md)。客户需自备兼容软件与本机许可。下文介绍可选的服务器真实交互窗口，适合项目必须在服务端打开的情况。本地文件关联操作无法控制服务器窗口。

若需要照图操作，请先打开 [新版操作卡](local-lab.html)；本文继续说明 SDK 与商业适配。

v0.2 已验证原创原生窗口的完整链路；商业桥接默认关闭，需实际环境验收。[实现范围](INTERACTIVE.md)

## 同一 SDK

```python
from pathlib import Path
from scs.sdk import Client
import os

c = Client.from_file(os.environ['SCS_CONNECTION_FILE'])
editor = c.submit(Path('input'), software='model-editor', version='demo-1',
    mode='interactive', name='Model editing',
    resources={'cpu':1, 'ram_mb':256, 'scratch_mb':64})
descriptor = editor.wait_ui(timeout=60)
# 桌面客户端据此打开 SessionViewer，显示真实窗口画面。
# editor.ui_frame(window) 获取 PNG；editor.ui_input(...) 发送受控输入。

# 完成界面编辑后，以下目录须位于源码树外：
revision = editor.save_model(Path('models'))
solve = editor.solve_revision(revision['id'])
status = solve.wait()
assert status['state'] == 'returning', status
result_dir = solve.results(Path('result'))
```

也可 `python -m examples.interactive.submit` 在私有示例项目中打开 viewer。已有配置缺少后端时先停服运行 `python -m scs upgrade-config`。

## 模型版本与求解任务

每次保存生成 revision，含文件清单、文件 SHA-256 和 manifest_sha256。客户端核验所有文件后才 ack local_synced；未同步时拒绝关闭编辑器并重排。模型快照保存在本地所选目录，服务端只保留有界暂存。

重排是新 batch job，记录 source_revision。原模型后来改变不会影响已入队输入。服务端原任务的修订快照消耗其 scratch，复制给新任务另占新任务预算；必须预留复制余量，不声称存储或传输没有成本。

GUI 内直接 Run 无法仅靠屏幕通道可靠拦截，本阶段为整个会话预留完整资源。保存并排队求解 会结束编辑进程树；如果正在直接求解，应先停止并保存。默认不保证运行中参数热修改，按停止 → 编辑 → 保存新版本 → 重新入队处理。

## 从上一次求解回到编辑器

在任务中心选中求解结果，点「继续编辑…」可直接确认该次使用的模型。选原编辑任务可挑选多个版本中的一个。确认后会新建编辑任务并在获得资源后连接窗口。已有会话不受影响。对应的 SDK 操作接在上面的示例之后。

```python
next_editor = solve.reopen_model()
descriptor = next_editor.wait_ui(timeout=60)
assert next_editor.status()["reopened_from"]["revision_id"] == revision["id"]
# 连接 viewer 完成新一轮编辑，或仅检查后取消，释放资源
next_editor.cancel()
```

也可调用 `editor.reopen_model(revision["id"])` 指定版本。原编辑器与新编辑器各自有独立的资源、许可、暂存和版本记录。使用这个功能会重新上传模型，需保留原设备的私有保存记录、模型文件及服务端任务元数据。模型变更后可从独立目录作为新输入提交。服务端会再次检查所有权、清单、软件版本、配额和许可。商业适配的实际重新加载行为仍需逐项验收。

## FDTD / MODE

私有 adapter 启用 interactive，配置 gui_backend=lumerical、gui_executable_env=SCS_LUMERICAL_PYTHON、gui_save=api。兼容 Python 能加载匹配 lumapi；许可、实际路径只在私有配置/环境中。

输入可为 model.lsf，或已保存的 FSP/LMS，通过 params.entry 指定。桥接器创建可见 CAD 并持有同一会话，保存时调用实际 session.save。重排批处理读取保存的项目，不再用初始脚本覆盖更改。窗口必须属于新建 Job Object；不接管已有应用。商业控件输入/抓取尚未实测，未经验收不能对客户开启。

[Lumerical 官方 Reference](https://optics.synopsys.com/hc/en-us/articles/38660003331859-Lumerical-Python-API-Reference) 的可见会话能力不自动提供远程显示。

## MATLAB

私有配置 interactive=true、gui_backend=matlab-engine、gui_executable_env=SCS_MATLAB_ENGINE_PYTHON、gui_save=api；此 Python 须安装匹配 MATLAB release 的 Engine。SCS_MATLAB_EXE 仍指向对应 batch 安装。

桥接使用 start_matlab('-desktop')，把目录设为任务 editable。用户可改工作区、打开并保存脚本。保存调用真实 Engine.save，捕获 workspace.mat 与已落盘文件，**不包含未保存 Editor 文本**。batch 先加载工作区，再执行原 params.call/entry；脚本须消费保存的变量，避免开头重新初始化覆盖参数。

[MathWorks Desktop 启动说明](https://www.mathworks.com/help/matlab/apiref/matlab.engine.start_matlab.html)。真实 Desktop 在 Engine 所在机器/会话，本地显示仍需窗口通道。

## COMSOL

私有配置 interactive=true、gui_backend=external-file、gui_executable_env=SCS_COMSOL_GUI_EXE、gui_save=manual。GUI 变量指向自备 Desktop；SCS_COMSOL_EXE 仍是 batch launcher。输入 model.mph，启动本任务专属进程。

先在真实 GUI 保存原任务文件，再点击客户端保存并明确确认。快照来源标为 user_confirmed_disk_snapshot；**它不是自动保存 RPC，不能证明未保存改动已进入 MPH**。另存到别处不会自动替换原文件，须保存到任务打开的模型路径。

原生本地 Desktop↔mphserver 是后续独立适配，v0.2 未接通。官方说明跨机 client/server 需要 FNL；连接/断开可能传输模型，仍须接入版本/同步规则。[COMSOL 官方说明](https://doc.comsol.com/6.4/doc/com.comsol.help.comsol/comsol_installation.02.073.html)

## 故障和验收

保存请求的 request_id 和重排 job ID 在客户端私有恢复记录中先行落盘。丢失响应时使用 c.resume_save(request_id) 或 c.resume_solve(job_id)，不创建重复求解。保存失败/接纳失败不应删除已有本地版本；模型快照被修改则拒绝求解。

商业验收须核对实际版本/解释器、CAD 与引擎许可、窗口归属、界面输入可见、保存后的参数、重新求解结果变化、断线重连、跨用户/跨窗口拒绝以及资源释放。原生示例通过不能代替商业软件验收。

RDP/RemoteApp、per-user Windows launcher、IME/快捷键、GPU 视口与原生 COMSOL 服务仍为后续工作。本仓库不含真实服务器信息、用户映射、商业安装/许可或客户模型。
