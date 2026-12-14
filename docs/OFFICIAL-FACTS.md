# 官方接口核查

核查日期：2026-12-13。只摘录结论和链接，不复制厂商安装材料、内部配置或长篇文档。实际自备版本还须逐一验证。

| 范围 | 官方事实与设计影响 | 来源 |
|---|---|---|
| Windows GUI | 服务处于 Session 0，不能假定普通登录用户能看到服务的 GUI；需独立交互用户组件 | [Interactive Services](https://learn.microsoft.com/en-us/windows/win32/services/interactive-services) |
| 应用窗口抓取 | PrintWindow 请求目标应用绘制；并非所有 GPU/控件都保证兼容，不能用整桌面截图替代 | [PrintWindow](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-printwindow) |
| 输入消息 | PostMessage 传递窗口消息且受 UIPI 约束；消息成功排队不证明厂商控件已实际响应 | [PostMessageW](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-postmessagew) |
| 进程归属 | IsProcessInJob 可核对进程是否属于指定 Job Object，用于限定本任务窗口 | [IsProcessInJob](https://learn.microsoft.com/en-us/windows/win32/api/jobapi/nf-jobapi-isprocessinjob) |
| CPU 约束 | Job Object 支持 ENABLE+HARD_CAP 的 CPU 周期份额；嵌套父 Job 会进一步约束，RDS DFSS 有兼容限制 | [CPU rate control](https://learn.microsoft.com/en-us/windows/win32/api/winnt/ns-winnt-jobobject_cpu_rate_control_information) |
| RDP/RemoteApp | RDS 提供桌面/应用发布和会话管理，可作为后续真实窗口通道 | [RDS overview](https://learn.microsoft.com/en-us/windows-server/remote/remote-desktop-services/remote-desktop-services-overview) |
| FDTD/MODE Python | 使用各自构造器创建会话，可 hide、上下文关闭；serverArgs 传启动参数 | [Session Management](https://optics.synopsys.com/hc/en-us/articles/360041873053-Session-Management-Python-API) |
| 远程 lumapi | remoteArgs 的 Interop Server 文档为支持的 Linux 环境；不据此声称 Windows 可直接转发真实 GUI | [Python API Reference](https://optics.synopsys.com/hc/en-us/articles/38660003331859-Lumerical-Python-API-Reference) |
| COMSOL Windows | comsolbatch 支持 MPH/class 批处理；np 和临时/偏好/恢复目录有命令选项 | [COMSOL 6.4 Windows commands](https://doc.comsol.com/6.4/doc/com.comsol.help.comsol/comsol_ref_running.38.31.html) |
| COMSOL 许可 | batch license 要用对应选项/许可类型；安装版本不是并发授权 | [Batch licenses](https://www.comsol.com/support/knowledgebase/1304) |
| COMSOL 无 GUI | batch 命令运行不提供可见 Desktop | [Batch mode guide](https://www.comsol.com/blogs/how-to-run-simulations-in-batch-mode-from-the-command-line) |
| COMSOL 原生 GUI | 本地 Desktop 可连接远端计算引擎；跨机 client/server 要求 FNL，不能把批处理当作已存在的交互服务 | [Client–Server Mode](https://doc.comsol.com/6.4/doc/com.comsol.help.comsol/comsol_installation.02.073.html) |
| MATLAB Desktop | Engine 可在所在主机/会话启动 Desktop，但仍须独立的远程显示通道 | [start_matlab](https://www.mathworks.com/help/matlab/apiref/matlab.engine.start_matlab.html) |
| MATLAB Windows | batch 非交互、无 Desktop、记录 stdout/stderr 并返回退出码；wait 用于捕获退出码 | [matlab Windows](https://www.mathworks.com/help/matlab/ref/matlabwindows.html) |
| MATLAB Engine | 安装匹配 MATLAB release 的 engine 包和受支持的 64 位 Python；客户端 SDK 无需 engine | [Install Engine](https://www.mathworks.com/help/matlab/matlab_external/install-the-matlab-engine-for-python.html) |
| MATLAB Python 版本 | release 间支持范围不同，不能统一假定开发机 Python 兼容所有 MATLAB | [Python compatibility by release](https://www.mathworks.com/support/requirements/python-compatibility.html) |
| PyTorch 训练恢复 | 完整训练 checkpoint 需包含模型、optimizer、epoch 等状态，不能只保存权重 | [Saving and Loading Models](https://docs.pytorch.org/tutorials/beginner/saving_loading_models.html) |
| TensorFlow/Keras 恢复 | 完整模型与 checkpoint 的保存/加载有专门格式及自定义对象约束 | [Save and load models](https://www.tensorflow.org/tutorials/keras/save_and_load) |

本次只阅读公开文档和编写适配器，没有读取任何现有科研/生产调度配置，也没有安装或实际启动商业求解器。
