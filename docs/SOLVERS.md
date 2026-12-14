# 受控求解器适配与最小案例

## 本地原生工程与求解交付

首选[链接文件夹](LINKED-FOLDER.md)，选本地工程，在兼容且有许可的 Windows 程序中检查。提交时关闭编辑器并列出必要的依赖。服务端运行私有快照，按配置的后端与许可预算排队。主工程必须非空，下载后核验完整 SHA-256。缺少主文件时任务标记为 `native_model_missing`。独立外部数据和相对引用仍需用户另行验证。

FDTD 的 `run` 和 MODE 的 `findmodes` 完成后先保存 `model.fsp` 或 `model.lms`，再尝试导出约定的曲线或有效折射率。自有模型缺少固定监视器时请查 `stderr.log` 中的可选导出提示。Ansys 文档说明 [save 会将仿真结果存入已求解的工程](https://optics.ansys.com/hc/en-us/articles/360034410814-save-Script-command)，[切换回布局会清除已有结果](https://optics.ansys.com/hc/en-us/articles/360034923993-switchtolayout-Script-command)。重新求解只在服务端私有工作环境切回布局。建议保留原始交付件，使用复查副本改参。

COMSOL 的[官方 Windows 批处理说明](https://doc.comsol.com/6.4/doc/com.comsol.help.comsol/comsol_ref_running.38.31.html)给出了输入、输出与日志选项。该后端约定返回 `solved.mph`。实机验收务必用兼容版本打开结果，检查实际解、数据集和自定义外置文件。

以下商业适配器已编写但未用真实商业安装/许可运行验收，默认 disabled。先在独立试运行节点上按本教程核对，再在私有 config 启用。不能把“命令生成测试通过”写成“真实仿真通过”。安装包、许可证、实际安装路径和客户模型不随源码分发。

## 共同配置流程

1. 停止本项目控制器。在仓库外私有 config 复制所需 adapter，设置独立 ID 和精确版本；多版本分别使用不同 executable_env，必要时不同兼容 Python。不要让客户端提交任意可执行文件路径。
2. 在控制器的私有启动环境中为这些变量赋实际安装路径：`SCS_PYTHON_EXE`、`SCS_MATLAB_EXE`、`SCS_COMSOL_EXE`、`SCS_LUMERICAL_PYTHON`、`SCS_LUMAPI_DIR`。例子只列变量名，不提供设备目录。FDTD/MODE 的解释器要能导入同一安装版本的 `lumapi` 及 NumPy。
3. 把 adapter 的 enabled 设 true。独立 licenses 池给出已核实的可调度并发；capacity 给出为试验保留的 CPU/RAM/scratch，而非复制整机数据进仓库。商业示例一般需要比默认 256 MiB 更多内存，按自备安装测量后申请。
4. 如需许可环境，只在 adapter 的 `env_names` 中加入管理员批准的变量名，值来自私有服务环境。worker 默认不继承 token 等任意环境变量。商业程序仍可访问其运行账户资料；使用低权限专用账户，防止可信模型误写生产目录。
5. 启动服务，用 `c.catalog()` 查 ID/version；请求指定完全一致版本。将本仓库原创案例复制到仓库外 input，再提交。GUI 的软件列表来自同一 catalog；params 用下列 JSON，toolbox 可在文本框填写。

所有后端 stdin 不提供交互问答，超时由管理员 max_job_seconds 控制；stdout/stderr 回传为私有文件。只收集 output 目录中的常规文件。求解器自己的全局配置/激活缓存是否在任务外写文件，必须在真实部署验收；任务 scratch 是本项目管理的数据范围，并非 OS 文件访问沙箱。COMSOL 将 temp/prefs/recovery/configuration/data 定向到 run；其他产品需继续核对其账户缓存，配额强隔离需专用账户/卷或 VM。

## Python

`python-demo / demo-1` 默认启用，是固定且可离线执行的原生 Python 数组计算。input `numbers.json` 内容 `[1,2,3,4]`，输出 count=4、sum=10、sum_squares=30。`python -m scs demo` 验证 HTTP 全流程；`examples/python/submit.py` 可持久演示。

`mock / demo-1` 与相同 API 可用 `sleep_seconds` 模拟运行时长，不宣称执行商业软件。用它测试队列、断线、许可预算和重连。

`python-trusted` 是管理员显式启用的任意可信 Python 脚本执行，固定由 `SCS_PYTHON_EXE` 指定解释器，版本声明与环境由管理员管理。把 `examples/python-trusted/` 复制到外部 input，`params={"entry":"main.py"}`。预期 result.json 的 sum=10，stdout 包含 trusted_python_completed。第三方依赖预先安装在该专属解释器环境，客户端不能调用 pip 改运行环境。

## MATLAB：脚本和函数

首版选 Windows `matlab.exe -wait -noFigureWindows -sd ... -logfile ... -batch ...`，由独立进程保证生命周期。MathWorks 明确 `-batch` 用于非交互脚本/命令，记录 stdout/stderr 并以退出码报告成功；Windows 使用 `-wait` 获取退出码。`-batch` 不启动 MATLAB Desktop，图像通过不可见 figure 导出。[官方 Windows 参数](https://www.mathworks.com/help/matlab/ref/matlabwindows.html)

将 `examples/matlab/` 复制到外部 input，配置 MATLAB 精确版本及 base MATLAB 许可池。仅本例无需额外 toolbox。脚本例：

```python
j = c.submit('input', software='matlab', version=matlab_version,
    resources={'cpu': 1, 'ram_mb': 4096, 'scratch_mb': 256},
    estimated_seconds=60, params={'call':'script', 'entry':'demo.m'})
s = j.wait()
assert s['state'] == 'returning', s
p = j.results('result')
```

预期 squares.mat、squares.png、matlab.log、stdout.log、stderr.log。MATLAB 中加载 squares.mat，断言 x=1:4、y=[1,4,9,16]、sum(y)=30；打开图片应见平方曲线；日志含 sum_squares=30。用户脚本必须把输出写到 `getenv('SCS_OUTPUT_DIR')`，不要依赖脚本运行目录，因为 `run` 可能切换当前目录。

函数例保持同一 input：

```python
j = c.submit('input', software='matlab', version=matlab_version,
    resources={'cpu':1, 'ram_mb':4096, 'scratch_mb':256},
    params={'call':'function', 'entry':'scs_add', 'args':[2,3]})
assert j.wait()['state'] == 'returning'
p = j.results('result')
# result.json 数值为 5；result.mat 中 value=5；stdout 含 function_completed。
```

JSON 参数支持普通数值、数组、布尔、字符串和对象，由 MATLAB jsondecode 转换；函数返回一个可保存/可 JSON 编码值。复杂 class、handle、多输出或超大矩阵应用脚本与 MAT 输入文件，不通过 params 拼 MATLAB 代码。脚本错误会产生非零退出和 failed，日志仍可取。

**Engine API 边界：**在服务器兼容 Python 中调用函数、转换数据；不是桌面传输协议。v0.2 新增专属 Engine Desktop 桥接及工作区保存，尚未商业验收，详见 [交互教程](GUI-WORKFLOW.md)。安装必须匹配 MATLAB release 和支持的 64 位 CPython，不要给旧 MATLAB 盲装最新版。官方当前表中 R2024a 支持 3.9–3.11，R2024b/R2025a/R2025b 支持 3.9–3.12，R2026a 支持 3.9–3.13，R2026b 支持 3.10–3.14；以当期表为准。[兼容表](https://www.mathworks.com/support/requirements/python-compatibility.html)、[安装 Engine](https://www.mathworks.com/help/matlab/matlab_external/install-the-matlab-engine-for-python.html)

toolbox 能力必须在 adapter 和 toolbox_licenses 声明，任务再用 `toolboxes=['Optimization_Toolbox']` 申请，调度器同时预留 base 和 toolbox 池；真实安装与许可仍需 ver/license 等部署检查。安装数量不能换算许可并发。版本兼容与授权检查记录仅放私有运行维护目录。

## FDTD 与 MODE

两者分别配置软件 ID、精确版本、许可池。服务器用管理员选定的 Python 加载对应 `lumapi`，通过 FDTD/MODE 构造器 `hide=True` 启动；SDK 本身不用安装 lumapi。官方远程 `remoteArgs` / Interop Server 说明限定支持的 Linux 服务，不可直接当成通用 Windows 远程 GUI API。[官方会话管理](https://optics.synopsys.com/hc/en-us/articles/360041873053-Session-Management-Python-API)、[Python Reference](https://optics.synopsys.com/hc/en-us/articles/38660003331859-Lumerical-Python-API-Reference)

- **FDTD**：复制 `examples/fdtd/model.lsf` 到外部 input，提交 software=fdtd、version=管理员版本，建议试验申请 1 CPU/4096 MiB RAM/256 MiB scratch。原创 2D 真空偶极子与功率监视器；bridge 执行脚本、run、保存 transmission.npz 和 model.fsp。验证文件非空，用 NumPy 检查 T 数据有限且频率/波长轴存在；此例只作连通性验证，不承诺特定透射值或科学收敛。
- **MODE**：复制 `examples/mode/model.lsf`，提交 software=mode。原创均匀高折射率矩形波导的 FDE 求模，bridge 运行 findmodes 并保存 neff.json/model.lms。验证至少找到一个模式、neff 为有限复数，实部通常在包层与芯折射率之间（本例 1 到 3.45）；网格和版本可能改变数值，正式计算另做收敛检查。

两个案例都不含厂商二进制模型或客户几何。lsf 属性和软件版本在启用前需真实执行核验；MODE 的 wavelength/trial modes 若该版本需 setanalysis，应依该版本官方脚本接口调整并记录。失败时看私有 stderr，不用 mock 输出代替成功。

## COMSOL

`SCS_COMSOL_EXE` 指向自备的 Windows `comsolbatch.exe`，不是普通 Desktop launcher。适配器传 `-inputfile model.mph -outputfile solved.mph -batchlog ... -np ...`，并将临时/恢复/偏好目录放在任务 run。无参数 sweep 自动展开和 LiveLink for MATLAB 承诺；批量/集群 sweep 及 `-usebatchlic` 必须按许可证另配 adapter。[Windows 官方命令](https://doc.comsol.com/6.4/doc/com.comsol.help.comsol/comsol_ref_running.38.31.html)、[batch 许可说明](https://www.comsol.com/support/knowledgebase/1304)

本仓库不附商业 MPH。按 [原创最小建模步骤](../examples/comsol/README.md) 在用户自备 COMSOL 中创建 model.mph 并保存到仓库外 input。提交 software=comsol/version=精确版本/params={"entry":"model.mph"}，建议试验 1 CPU/4096 MiB RAM/512 MiB scratch。预期 solved.mph、batch.log 与 stdout/stderr；打开输出检查 1D 方程中点 u≈0.125。保留私有验收记录，公开只给是否通过和所用虚构配置。
