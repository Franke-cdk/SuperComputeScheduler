# 构建 Windows x64 安装包和便携版

本目录只含公开构建代码。用户安装请看 [Windows 指南](../../docs/WINDOWS.md)。管理员和客户使用同一包。

## 构建

在已登录的 Windows x64 构建机上准备 Python 3.11+、Windows Installer 与 .NET Framework 4.x 的 x64 C# 编译器。使用只含审核过的公开源码的目录，在项目根目录执行以下命令。缓存和成品目录必须在仓库外，使用自己的专用空目录。

```powershell
python -B -m scs scan
python -B packaging/windows/build.py --cache ../build-cache --output ../release
python -B packaging/windows/check_release.py --output ../release
```

首次构建下载 [CPython x64 NuGet 包](https://www.nuget.org/packages/python/3.13.17)、[Python 官方 Tcl/Tk 组件](https://www.python.org/ftp/python/3.13.17/amd64/)、Tcl/Tk 的许可文本及 [NSIS 3.11](https://sourceforge.net/projects/nsis/files/NSIS%203/3.11/)。`build.py` 固定了每个来源的 SHA-256，缓存命中也重新检查。构建时使用 [msiexec 的管理映像功能](https://learn.microsoft.com/en-us/windows-server/administration/windows-commands/msiexec)在临时目录展开组件。包内不提供 pip、商业求解器、客户项目、连接配置或许可。第三方声明和许可在 `runtime/` 中。

构建前检查公开源码，按 `scs.distribution._files` 白名单复制，生成图标、安装向导图、程序清单和逐项卸载清单。输出包含 `-Setup.exe` 与 `-Portable.zip`，各有同名 `.sha256`。构建脚本不签名或发布。对外分发前应复核依赖与许可，签名后重新计算发布摘要，并在干净的目标 Windows 系统上验证组织策略、快捷方式、升级和卸载。

## 验证

只用本次可信构建的输出目录运行 `check_release.py`。该测试会执行安装程序，在隔离临时目录解压、安装、模拟程序文件损坏、覆盖修复并卸载，检查程序外标记和程序内无关文件是否保留。子进程 PATH 移除系统 Python。安装程序的 `/S /D=...` 仅供独立目录解包测试，跳过快捷方式及安装登记，不能用它验证交互安装。正式安装请使用图形向导。

在程序目录还可以执行以下命令，退出码 0 表示相应检查通过。

```powershell
(Start-Process .\SuperComputeScheduler.exe -ArgumentList '--verify' -Wait -PassThru).ExitCode
(Start-Process .\SuperComputeScheduler.exe -ArgumentList '--self-test' -Wait -PassThru).ExitCode
```

`--verify` 逐个核对 `files.sha256`，用于发现缺失和损坏，无法证明来源或发现清单外新增的文件。`--self-test` 使用临时服务执行内置 XOR 训练。默认启动中心可通过 `--home` 打开。其他直接入口为 `--client`、`--server`、`--lab` 和 `--results`。后两项使用双角色示例环境。`--server` 启动本机专属管理端。
