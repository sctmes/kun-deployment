# kun-deployment

KUN 站点配置、离线装机工具和运维网站。

## 现场装机入口

从 [KUN 离线装机网站](https://sctmes.github.io/kun-deployment/) 选择站点和机器，按页面指引在 Windows（WSL2）或 x86-64 Linux 笔记本上制包，再到现场通过局域网安装。制包使用锁定的运行包，不需要 KUN 源码、GitHub 账号或现场密码。

- [装机和制包参考](assembly/README.md)
- [宁福一期现场清单](sites/ningfu-phase1/README.md)：从业务网装机，通过 VIP 验收；管理网仅用于装机后的维护。

## 三仓边界

- `sctmes/dotfiles` 提供通用裸机底座；本仓库按锁定提交导入。
- `sctmes/kun` 维护服务、数据库和通用拓扑；构建侧只导出明确列出的运行文件和模块。
- 本仓库负责版本锁定、现场配置、组装安装、Release 分发和运维网站，不维护第二套应用或裸机模块。

历史验证保留在 [Cluster-3 固定提交](https://github.com/sctmes/kun-deployment/tree/4f829f140d30d166d8094cc8d3831aedb0f37729)和 [Small-1 固定提交](https://github.com/sctmes/kun-deployment/tree/36de177e0e30db9e4ffd510f3db6f8d8f03a7bf9)，不作为现场装机入口。此前根目录的签名式制包工具可在[旧固定提交](https://github.com/sctmes/kun-deployment/tree/26944623eb3070d591c2ad3dcee84e474b4ee2ea)复现。
