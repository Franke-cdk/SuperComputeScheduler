# 用户自建的最小 COMSOL 输入

不分发 MPH 二进制、商业库模型或客户模型。以下为原创简单方程，用户用合法 COMSOL 安装创建；菜单文字可能随版本/语言略有差异。

1. Model Wizard → 1D → Mathematics → PDE Interfaces → Coefficient Form PDE → Stationary。
2. Geometry 中添加 Interval，端点 0 和 1，Build All。为避免量纲争议，可把几何长度单位设为 m，并按该接口单位给出系数。
3. Coefficient Form PDE 中设 c=1、a=0、f=1，其余导数/对流项为 0；方程为 `-u''=1`。
4. 为两个端点添加 Dirichlet Boundary Condition，u=0（r=0、h=1）。确认覆盖两个端点，避免保留默认零通量条件。
5. Mesh 用较细网格，Study 为 Stationary。先在 Desktop Compute 一次确认成功。中点精确解 `u=x*(1-x)/2`，在 x=0.5 为 0.125。
6. 保存为仓库外 `input/model.mph`。提交前确认模型 study 可在 batch 执行，不含绝对导入文件路径、客户命名或外部数据引用。
7. 用同一已核验版本的 COMSOL adapter 提交，等待 returning 并取回 solved.mph/batch.log。打开 solved.mph，Derived Values → Point Evaluation 在 x=0.5 计算 u，容差先设 1e-3；看 batch.log 无求解错误。

如果模型尚未生成，API 不会为缺失的商业输入伪造结果。安装或许可不足应保留 failed 状态和私有日志。这个例子只验收方程和后端连通性，不代表已验证所有 COMSOL 模块、集群或 LiveLink。
