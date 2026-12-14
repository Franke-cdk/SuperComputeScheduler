# 神经网络训练

## 现在能运行什么

`neural-demo / demo-1` 是真正的两层网络（2→4→1，tanh/sigmoid），用纯 Python 实现前向、反向传播和全批量 SGD；无需 NumPy、PyTorch、TensorFlow、GPU、网络下载或商业许可。默认用原创 XOR 数据，统一申请 CPU/RAM/scratch，与仿真任务共用队列和公平规则。

```powershell
python -m scs demo --neural
# 持久服务启动后，也可：
python -m examples.neural.submit
```

预期 labels=[0,1,1,0]、accuracy=1、loss<0.05。当前隔离 Windows 验证 2000 epoch 后 loss 约 0.00122。XOR 只是连通性与 checkpoint 示例，4 个点的训练准确率不能代表真实数据的泛化效果。

GUI 软件选择 neural-demo，版本 demo-1，params 输入 `{"epochs":2000,"learning_rate":1.0,"checkpoint_every":100}`。选择任务后底部显示最新 epoch/epochs/loss/accuracy；短作业可能在两个刷新之间完成，完成后仍能看最终进度。标准输出和 metrics.csv 保留完整报告点。

## 在任务中心继续训练

1. 在本机实验室点 **训练 XOR**。等待任务自动取回，详情应出现「检查点 2000 轮」。使用自定义表单且未选自动取回时，先点 **取回结果**。
2. 选中这条任务，点 **继续训练…**。填写**新增**轮数，例如 1000。确认显示「2,000 + 1,000 → 目标 3,000 轮」。累计最多 100000 轮。若已移动输入目录，点 **重新定位…** 选择含原始 dataset.json 的文件夹。
3. 点 **提交续训**。客户端核验原数据和已取回的 checkpoint.json，再向同一队列申请资源。任务中心会选中新任务，沿用原结果目录、限额与自动取回选择。两次输出分别保存在独立的任务子目录。
4. 新任务完成后点 **查看结果**，曲线横轴从检查点轮数开始。默认 XOR 的训练集损失实测从约 0.001223 降至 0.000804，两次准确率均为 100%。如改过输入或学习率，数值会不同。

| 遇到的情况 | 处理方式 |
|---|---|
| 任务已取消或中断 | 先点「取回日志与输出」。存在已完整保存的检查点时，可从实际保存轮次继续，最后一段未保存的进度会丢失。 |
| 任务显示暂存已清理 | 本机仍有取回记录和原文件，服务仍有该任务的检查点清单时可继续训练。旧版已清理且缺少该清单的任务可用下方手动方式。 |
| 提示检查点缺失或发生改动 | 清理前点「另存结果…」下载到新目录。清理后只能使用自己的完整备份。 |
| 数据校验失败 | 重新定位原文件。文件内容需逐字节一致。要换数据集请新建训练任务。 |
| 找不到可用的按钮 | 客户端与服务端均需包含此功能。当前仅为 neural-demo 提供直接续训。还须有本机结果、可用的检查点记录且未到轮数上限。 |

## 统一 API 与结果

```python
j = c.submit('input', software='neural-demo', version='demo-1',
    name='XOR training', estimated_seconds=30,
    resources={'cpu':1, 'ram_mb':256, 'scratch_mb':64},
    params={'epochs':2000, 'learning_rate':1.0, 'checkpoint_every':100})
s = j.wait()
assert s['state'] == 'returning', s
print(s.get('progress'))
p = j.results('result')
```

input/dataset.json 为 `{"x":[[0,0],[0,1],[1,0],[1,1]],"y":[0,1,1,0]}`。此微型后端限两输入/二分类、最多 1024 样本、最多 100000 epoch。模型和普通训练任务不受这个架构限制，自备模型使用下面的框架 adapter。

输出含 checkpoint.json、model.json、metrics.csv、predictions.json、progress.json、stdout/stderr。全部只落仓库外私有目录，经 SHA-256 回传。checkpoint 含模型结构、权重、epoch、数据指纹与 SGD 学习率。该演示初始化后无随机采样，所以恢复不需要继续 RNG 状态；真实框架的 optimizer/RNG/sampler 则要保存。

## 从已取回的检查点新建训练任务

接上面的 SDK 示例，直接使用 `j.results(...)` 返回的**任务子目录**。

```python
next_job = j.continue_training(p, additional_epochs=1000)
state = next_job.wait()
assert state["state"] == "returning", state
assert state["continued_from"]["epoch"] == 2000
assert state["training_checkpoint"]["epoch"] == 3000
new_result = next_job.results("result")
```

新任务复用学习率、检查点保存间隔和软件版本。客户端从原任务的私有提交记录定位数据，必要时可传 `dataset_dir` 重新选择原目录。只上传两份已校验的文件，原任务用内置数据时只上传 checkpoint.json。服务端根据原任务记录核对归属、文件清单和新增轮数。工作进程还会核对数据指纹与优化器学习率。新任务重新检查资源和配额，原任务的服务器暂存到期前仍会占用预算。

## 手动续训和断线恢复

如果只是续训任务的上传中断，使用该次提交的 `c.resume(job_id)` 继续上传，也可在任务中心点「继续上传」。再次点「继续训练…」会申请另一个计算任务。

如果要手动构建新输入，先取回最后一个完整检查点，在单独的 input 目录放入相同的 dataset.json 和这个 checkpoint.json，再显式提交。

```python
j2 = c.submit('input', software='neural-demo', version='demo-1',
    params={'epochs':4000, 'learning_rate':1.0,
            'resume_checkpoint':'checkpoint.json'})
```

epochs 是总目标，必须大于 checkpoint epoch；数据指纹或学习率不匹配时拒绝恢复。本项目测试将 1000 epoch 的 checkpoint 继续到 2000，得到与一次性 2000 epoch 完全相同的概率和 loss。取消会停止进程树，不承诺帮任意训练脚本在最后一刻保存；只能恢复此前已原子落盘的完整 checkpoint。不要使用 `.tmp`/`.write-*` 文件。数据和 checkpoint 受 scratch TTL 约束，应及时回收到本地持久盘。

## PyTorch / TensorFlow 受控环境

默认关闭的 `pytorch-train`、`tensorflow-train` 都使用同一 API、权限、目录、进度和进程控制。管理员先创建各自隔离解释器环境、选择精确框架版本并在私有配置中记录，用 `SCS_TRAIN_PYTHON_EXE` 或克隆 adapter 后的独立变量指定；不会在任务中自动 pip install 或下载模型/数据。当前开发未安装或实测这两个框架示例。

- 把 `examples/pytorch/main.py` 复制到仓库外 input。启用 pytorch-train，版本设为已核验的环境版本；params 为 `{"entry":"main.py","epochs":1000}`，按实际依赖申请足够 RAM/scratch。示例保存 checkpoint.pt（model/optimizer/epoch/RNG/数据指纹）、weights.pt、predictions.json、progress.json；预期 XOR labels=[0,1,1,0]。续训把 checkpoint.pt 作为新 input，epochs 设更大。只加载自己生成、可信且版本匹配的 checkpoint。
- TensorFlow 同样用 `examples/tensorflow/main.py` 与 `{"entry":"main.py","epochs":500}`；输出 checkpoint.keras、resume.json、predictions.json 和进度。续训将 checkpoint.keras 与匹配的 resume.json 一起作为新 input，epochs 设更大。该例无 dropout/shuffle，仅示范模型/optimizer 的恢复，不承诺任意训练随机过程逐位重现；实际生产应采用一致的 checkpoint manifest 和数据指纹。

PyTorch 官方建议为续训保存 optimizer 和 epoch 等状态；本例使用 `weights_only=True` 加载可信结构。TensorFlow/Keras 的完整模型保存格式包含模型与训练配置，具体版本与自定义对象加载仍须核验。[PyTorch checkpoint 指南](https://docs.pytorch.org/tutorials/beginner/saving_loading_models.html)、[TensorFlow 保存与加载](https://www.tensorflow.org/tutorials/keras/save_and_load)

自定义训练脚本通过 `SCS_INPUT_DIR`、`SCS_OUTPUT_DIR`、`SCS_PARAMS_FILE` 使用任务文件；定期原子写 progress.json，只上报 epoch/epochs/step/steps/loss/accuracy/learning_rate 的有限数值。日志、曲线 CSV/图片、权重和数据都是私有，不能提交开源树。

## GPU 与后续训练能力

当前只交付 CPU 训练。GPU/VRAM 申请明确返回 `gpu_device_assignment_not_implemented`，默认 worker 清空 CUDA_VISIBLE_DEVICES，示例也显式用 CPU。环境变量是协作约束，不是阻止恶意代码使用 GPU 的硬隔离。没有真实 GPU 分配/显存观测前，不把任意可信 Python 偷用整卡称为支持 GPU 调度。

后续需实现 GPU UUID/索引绑定、显存预算/实测、CUDA/驱动/框架与 OS 支持矩阵，再验收 GPU 训练。DDP、多节点、训练自动重试、模型注册表和 TensorBoard 端口代理均未实现。v0.2 的 open_ui 支持已绑定的交互模型窗口；训练 batch 不会自动产生 TensorBoard GUI。
