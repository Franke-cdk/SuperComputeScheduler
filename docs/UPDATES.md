# 用同一个 GitHub 仓库分发 Windows 更新

[离线图解](local-lab.html#sharing)　·　[安装、保留项目和卸载](WINDOWS.md)　·　[互助权限](SHARING.md)

**v0.7.0 本地试用包未签名，当前未绑定线上仓库。** 可以直接试用安装版或便携版。正式自动下载需要发布者先准备公开仓库、可信 Windows 代码签名证书和签过名的新版安装包。未签名版本不能通过自动更新，也没有跳过校验的选项。

## 每台电脑只需订阅一次

1. 管理员从 **启动中心 → 软件更新** 填写公开的 `组织名/仓库名` 和签名证书的 SHA-256 指纹。点 **导出配置**，选择新文件 `update-channel.json`。导出文件只含 `repo` 与 `signer` 两个字段。
2. 其他电脑打开同一入口，点 **导入配置**。用独立可信渠道核对仓库名和指纹。不要从同一个未经确认的下载页同时获取安装包和信任依据。没有 GitHub 账号、Git 客户端或个人访问令牌也可以订阅公开仓库。
3. 要自动下载，勾选 **启动中心打开时及每 6 小时自动检查并下载**，再点 **保存并检查**。未勾选时只有点击才检查。关闭启动中心后无后台常驻更新进程。检查只获取版本信息和安装文件，不发送任务、设备清单或权限。网络服务仍会看到请求来源等常规连接信息。
4. **安装更新** 需本人确认。启动中心发现本用户通过本版桌面启动器打开的工作窗口时会等待。命令行服务、SDK 脚本、其他用户和旧版进程不在此检测范围，请手动确认已完成任务、取回结果、备份设置并退出。安装前复验通过才启动安装向导。完成后重新打开，核对右下角版本和启动检查。
5. **取消订阅** 会删除该用户的订阅设置。已缓存安装包不自动运行。便携版请在可信渠道下载新 ZIP，核对摘要后解压到新目录。自动安装入口启动的是安装版程序。

## 发布者准备清单

- 使用单一公开仓库分发公开软件。运算服务、连接配置、私有资料和密钥均保留在仓库外。用户无需克隆仓库或运行仓库中的脚本。发布前执行 `python -B -m scs scan`，检查提交历史、构建产物、许可和示例数据。私钥只留在签名环境中。
- 在干净环境按 源码中 `packaging/windows` 的构建说明 构建、测试。正式发布前用自己的受信任代码签名流程签署最终安装 EXE。签名后重新计算文件 SHA-256，核对产品名、版本及签名。以下 PowerShell 示例仅读取发布者设置的文件，输出证书指纹和文件摘要。

```powershell
$file = $env:SCS_SIGNED_INSTALLER
$sig = Get-AuthenticodeSignature -LiteralPath $file
if ($sig.Status -ne 'Valid') { throw 'Invalid signature' }
$sha = [System.Security.Cryptography.SHA256]::Create()
[BitConverter]::ToString($sha.ComputeHash($sig.SignerCertificate.RawData)).Replace('-', '')
Get-FileHash -LiteralPath $file -Algorithm SHA256
```

证书指纹取自签名者证书的完整 DER 数据，和安装文件摘要用途不同。证书轮换时先独立通知成员，新指纹需手动核对和保存，客户端不会自动信任替换证书。

- 由仓库管理员决定何时发布。标签必须是 `v主版本.次版本.修订号`，附件必须包含唯一的 `SuperComputeScheduler-主版本.次版本.修订号-win-x64-Setup.exe`。例如标签 `v1.2.3` 对应 `SuperComputeScheduler-1.2.3-win-x64-Setup.exe`。当前限制为 100 MiB。发布稳定版并核对 GitHub 返回的附件摘要。上传源码、提交分支或发布预览版均不触发安装。
- 客户端使用 [GitHub 最新正式发布接口](https://docs.github.com/en/rest/releases/releases#get-the-latest-release) 与[发布附件摘要](https://docs.github.com/en/rest/releases/assets)。只接受更高的三段数字版本、固定仓库和标签下的 HTTPS 附件、受限的 GitHub 下载跳转、严格匹配的大小和 SHA-256。随后使用 Windows [Get-AuthenticodeSignature](https://learn.microsoft.com/en-us/powershell/module/microsoft.powershell.security/get-authenticodesignature?view=powershell-5.1) 校验系统信任、发布证书指纹、产品名、安装程序描述与内嵌产品版本。不从远程加载命令或读写用户项目。

## 出现问题时

| 提示 | 操作 |
|---|---|
| 无法检查 | 核对是否公开仓库、有稳定版、网络可直接访问 GitHub，并稍后重试。当前无代理或私有仓库令牌配置 |
| 版本、摘要或签名不符 | 保持当前版本。请发布者检查签名后的文件、版本和证书。不要关闭签名验证 |
| 工作窗口未退出 | 先完成计算、传输和接单收尾，再关闭相关窗口。保留当前版本继续工作也可 |
| 新版安装后出现兼容问题 | 停止使用新版本，保留私有目录，按[切回说明](LINKED-FOLDER.md#升级与切回)用可信旧包恢复。安装过程未提供事务回滚 |

离线验证覆盖合成发布数据、签名通过的替身、真实 Windows 拒绝未签名样本、重复下载与篡改拦截。尚未进行真实 GitHub 正式发布、有效生产证书或多台实体电脑同步安装验收。
