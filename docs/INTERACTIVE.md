# 真实 GUI 交互：v0.2 实现与边界

操作位置、截图和按钮区别见 [图解上手](VISUAL-GUIDE.md) / [离线逐页教程](visual-guide.html)。

现在可在 Windows 已登录用户桌面运行真实应用窗口，通过同一授权 API 把应用客户区画面显示到本地客户端，并传递输入、保存模型版本、校验本地副本、关闭编辑会话后重新排队求解。

**已实际验证的是原创 model-editor / model-solve**：真实 Tk 窗口与 1D Poisson 数值求解器，不冒充商业软件。FDTD/MODE、MATLAB、COMSOL 交互桥接代码已编写、默认关闭，仍需自备安装和许可验收。

## 立即体验

```powershell
python -m scs interactive-demo
```

该命令启动临时隔离控制器、真实编辑窗口和客户端画面窗口。点击画面中的 Length，用 Home/Delete 定位编辑，将 1.0 改成 2.0，然后点击客户端 **保存并排队求解**。编辑器退出后才释放原资源/许可，新 job 进入统一队列。方程 -u''=1 在长度 2 的区间上中点解为 0.5。

**临时 demo 关闭后清理全部示例数据**。需要持久保存时使用正常 serve/gui 和仓库外项目目录。旧版私有配置先停服执行 `python -m scs upgrade-config`；只增补缺失定义，不替换 token、路径、容量或已有许可预算。

## 客户端持久操作

1. 将 examples/interactive/input/model.json 复制到仓库外项目的 input；启动服务和 GUI，连接自己的私有 client.json。
2. 选择 model-editor / demo-1，Mode 自动选择 interactive；申请 CPU/RAM/scratch，提交后等待 running。
3. 选择任务，点击 打开实时界面。画面来自此任务 Windows Job Object 内的真实窗口。原生示例通过应用内适配器操作原始控件，不改变全局桌面焦点。
4. 保存版本到本机 保存新 revision 到项目的 models/<session>/<revision>/；全部 SHA 校验通过后才确认 local_synced。
5. 保存并排队求解 等待已发送输入完成，再保存/同步；新 job 通过公共接纳检查。接纳失败时编辑器保持打开；成功时先关闭编辑进程树、确认退出、释放租约，再入队。
6. 新计算任务在主列表出现，用 取回结果 取回 result.json/solution.csv；source_revision 对应具体模型版本。

关闭普通 viewer 只断开画面，不取消会话。取消用主列表 取消任务；会话仍受 max_job_seconds 管理。只有临时 demo 的关闭才同时停止其自建控制器。

## 授权和资源治理

- GUI 会话也是 mode=interactive 的 job，沿用 CPU/RAM/许可、用户并发、scratch 和优先级；另有限额 max_interactive_sessions。
- 采用保守的**全会话预留**：编辑期间占用完整资源和交互许可预算，覆盖 GUI 内直接 Run，不宣称已拦截每个厂商 Compute 按钮。Windows Job Object 对进程树施加 CPU 周期份额硬上限和 RAM 上限；不是独占物理核，GPU 请求仍拒绝。设限失败时不启动任务。
- interactive_licenses 可配置 CAD 与引擎的合计需求；未设置时沿用 licenses。GUI 自动预留 adapter 声明的全部 toolbox。专属环境还应限制允许能力；预算不等于实时厂商 checkout。
- 每次取帧和输入核对窗口属于本任务的 Job Object；没有整桌面截图回退，不能指定其他应用/任务的窗口。
- 第二台设备默认只读；接管控制 显式转移控制。保存期间拒绝并发写入。人和 agent 使用同一权限。
- 保存时确认应用保存、复制并核对源/副本清单；求解前再次验哈希。不可变版本通过 API 规则和完整性校验实现，不能阻止拥有 OS 权限的恶意管理员改文件。

## 当前传输与部署限制

owned-window-stream 是轻量 Windows 客户区 PNG 通道，默认约 2–3 帧/秒，并非完整 RDP。原生示例的应用内鼠标/文本/导航已验证；商业软件的通用窗口消息输入未实测，可能被控件或 UIPI 拒绝/忽略。组合快捷键、IME、拖放/剪贴板、高帧率、GPU/3D 视口不作保证。黑屏或抓取失败时返回错误，不提供替代截图。

服务器必须在专属、已登录且解锁的非 Session-0 Windows 用户桌面启动。尚无 Windows 服务跨会话 launcher、RDS per-user broker 或 OS 级多租户隔离；不会连接已有第三方软件进程。正式多客户部署仍需专属 OS 会话/VM 与 RDP/RemoteApp 等经过验收的传输。

## 商业保存语义

| 后端 | 已编写的桥接 | 限制 |
|---|---|---|
| FDTD/MODE | hide=False 创建可见 CAD，持有同一 lumapi session，调用 session.save；重排加载保存的 FSP/LMS | 实际 PID 归属、版本、许可、抓取与控件输入均待实测 |
| MATLAB | 指定 Engine Python 启动 Desktop，保存 workspace.mat 和已保存文件，batch 加载工作区 | 不捕获未保存的 Editor buffer；脚本不能无条件重置编辑后的变量 |
| COMSOL | 专属 Desktop 打开任务 MPH，用户在实际 GUI 保存并确认，系统快照已落盘文件 | 属于人工确认的磁盘快照，不是自动 Java save RPC，也未接通原生 mphserver |

部署与验收见 [GUI 操作教程](GUI-WORKFLOW.md)。batch.open_ui() 仍明确返回 unavailable，不能凭空生成同一执行的 GUI。
