# 图解上手：改参数、保存模型、重新排队

v0.4 可先用一条命令同时打开管理员与普通客户端：见 [本机操作卡](local-lab.html) 和 [本机实验室教程](LOCAL-LAB.md)。下面的 8 步图解继续解释真实模型编辑、版本保存与重新求解。

中文任务中心请先看 [新版操作卡](local-lab.html)。需要对照旧版时可打开 [离线逐页图文教程](visual-guide.html)。包含 8 个步骤，可用“下一步”或方向键浏览，也可打印。

![交互流程总览](visual-assets/workflow.svg)

## 先选路线

| 你的目标 | 从哪里开始 | 数据是否保留 |
|---|---|---|
| 先体验真实窗口编辑 | 教程第 2 页：python -m scs interactive-demo | 临时示例，退出清理 |
| 在自己的项目中长期使用 | 第 3-7 页：serve + gui + 仓库外项目目录 | 模型与取回结果保存在本地 |

## 最容易混淆的三个按钮

| 按钮 | 在哪里 | 实际作用 |
|---|---|---|
| Save model | 原生模型编辑窗口内部 | 保存服务器可编辑文件，不排队、不建立本地版本 |
| 保存版本到本机 | 客户端实时画面窗口上方 | 保存 revision，取回并核验本地副本；编辑器继续占资源 |
| 保存并排队求解 | 同上 | 保存并核验，然后释放编辑会话，创建新的求解任务 |

## 完成一次持久计算

1. 私有项目 input 放入 examples/interactive/input/model.json。
2. 主客户端 连接服务 选择用户 client.json，选择 Project/Input/Result 目录。
3. Software=model-editor，version=demo-1，Mode=interactive；示例资源 CPU=1、RAM=256、Scratch=64，GPU/VRAM=0。
4. 提交任务 后选 running 的编辑任务，打开实时界面。
5. 将 Length 从 1.0 改到 2.0，客户端上方点击 保存并排队求解。
6. 回主列表选择新出现的“任务名 / solve”，等到 returning 后 取回结果。
7. 本地 result/<新任务>/result.json 中 model.length 应为 2.0，中点结果约 0.5。
8. 在新版任务中心选中这条求解任务，点 **继续编辑… → 新建编辑任务**，直接从本次用过的模型开始。选原编辑任务可挑选其他已同步版本。参见[第二轮对比](LOCAL-LAB.md#从结果继续编辑)。

旧编辑行 completed 表示编辑租约结束，不表示新计算完成。关闭普通 viewer 只是断开；要释放会话用主列表 取消任务。临时 demo 退出会停止其独立控制器并清理数据。

本教程的真实截图来自原创 1D 模型编辑器；外框、编号和主窗口为位置示意，未冒充商业软件 GUI。商业 FDTD/MODE、MATLAB、COMSOL 待真实安装/许可验收，RDS 多用户和 GPU 调度尚未实现。详细边界见 [交互说明](INTERACTIVE.md)，排错见 [恢复说明](RECOVERY.md)。
