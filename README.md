# kun-deployment

KUN 站点配置、裸机配置和离线安装工具。KUN 应用源码不在此仓库。

## 现场装机入口

从 [KUN 离线装机网站](https://sctmes.github.io/kun-deployment/) 选择站点和机器，按页面指引在 Windows（WSL2）或 x86-64 Linux 笔记本上制包，再到现场通过局域网安装。制包会下载固定版本的预发行二进制包，不需要 KUN 源码、GitHub 账号或现场密码。

- [装机和制包参考](assembly/README.md)
- [宁福一期现场清单](sites/ningfu-phase1/README.md)：从业务网装机，通过 VIP 验收；管理网仅用于装机后的维护。

## 三仓边界

- dotfiles 管通用裸机底座；本站依据锁定提交导入。
- KUN 私仓维护服务、数据库和拓扑。公开 Release 发布其明确选出的二进制、OST、初始化 SQL 和部署模块，不发布应用源码。
- 本仓库锁定版本、声明站点参数、组装和安装，并提供网页说明；不维护第二套应用或裸机模块。

## 三仓边界

- sctmes/dotfiles 管通用裸机底座；本仓库按锁定提交导入。
- sctmes/kun 维护服务、数据库和拓扑；构建侧只导出公开制包所需的运行文件和模块。
- 本仓库负责版本锁定、站点参数、组装和安装、Release 分发与网页说明，不维护第二套应用或裸机模块。

## 历史演练

仓库根 flake 和 [Small-1 旧 runbook](docs/small-1-runbook.md)只保留历史实验入口。根 flake 依赖开发机上的 KUN 源码检出。旧 runbook 的签名、单独校验和升级回退流程不属于现行现场装机流程。
