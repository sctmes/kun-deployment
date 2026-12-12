# kun-deployment

KUN 站点 inventory、通用主机与磁盘配置、离线交付和维护流程。

版本绑定的应用产物、初始化定义及运行适配由 KUN 仓库提供。
本地仓库首先实现 Deployment-001 的 Small-1 离线生命周期；远端创建、发布及生产操作另行授权。

操作命令与信任边界见 [Small-1 offline runbook](docs/small-1-runbook.md)。
构建命令会同时发布离线归档、归档 SHA-256 和独立 bootstrap；控制机无需预装本仓库的 Python 工具。

打包验收包含本地 `release-contract` 和 PVE 测试 VM 内的真实 G2 测试，两者都必须通过。
测试镜像不属于站点交付包，也不代表安装、更新或回滚已经验收；命令见 runbook 的 Packaging checks。

剩余生命周期通过本地独立 NixOS 双 VM 验证，保留原 PVE G2 证据。
`small-1-lifecycle-driver` 只构建测试驱动；必须另行运行并取得完整 G3–G5 结果。
未完成的更新保持业务隔离，通过匹配旧包的 `rollback --recover` 人工恢复，不手工删除维护记录。

Cluster-3 的可复现演练独立于现有 Small-1 部署，见 [按需运行说明](labs/cluster3/README.md)。这是隔离 VM 实验，不会触发 CI 或连接现场。
