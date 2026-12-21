# kun-deployment

KUN 站点配置、离线装机工具和运维网站。

## 现场装机入口

从 [KUN 离线装机网站](https://sctmes.github.io/kun-deployment/) 选择现场，按页面指引在 Windows（WSL2）或 x86-64 Linux 笔记本上制包，再按各机器的装机单到现场安装。每个现场只需制一个安装包。制包使用锁定的运行包，不需要 KUN 源码、GitHub 账号或现场密码。

- [装机和制包参考](assembly/README.md)
- [宁福一期现场清单](sites/ningfu-phase1/README.md)：从业务网装机，通过 VIP 验收；管理网仅用于装机后的维护。

## 版本怎么编号

- **装机工具与通用运行包**：用同一个 `installer-v1`、`installer-v2` 等 Release 标签。标签指向配套的组装提交，该 Release 的资产提供对应运行包；正式开始按此编号前，沿用现有 `runtime-3.0.0-rc.1` 预发布；还未上线的演练阶段可原位替换这一条预发布。
- **站点交付**：各现场独立递增修订号。例如宁福一期首次交付为 `ningfu-phase1-r1`，下一次正式交付为 `ningfu-phase1-r2`。站点正式交付采用不同配置或运行版本时递增该修订，不因发了另外一个现场而递增。现场修订不是 KUN 产品版本；产品版本由运行包来源记录。
- **默认入口**：Pages 每次构建只解析一次 GitHub latest，并从解析出的具体标签读取站点清单。页面、装机单和复制的制包命令使用同一个标签；不会拿 main 的现场数据搭配旧包。首次正式发布前，GitHub latest 返回 404 时使用 `web/installer-preview.txt` 固定的预发布。正式交付后不覆盖旧标签及其资产。
- **切换顺序**：验证配套制品后打标签，确认运行资产可匿名下载，再正式发布。Pages 在 Release 发布时重新构建；本地预览先在仓库根目录运行 `bash web/prepare-release.sh`。预上线阶段仍只维护一条预发布。

## 三仓边界

- `sctmes/dotfiles` 提供通用裸机底座；本仓库按锁定提交导入。合并裸机底座时保留被锁提交的历史；如果 squash，正式发布前把组装锁更新到已合入的提交。
- `sctmes/kun` 维护服务、数据库和通用拓扑；构建侧只导出明确列出的运行文件和模块。
- 本仓库负责版本锁定、现场配置、组装安装、Release 分发和运维网站，不维护第二套应用或裸机模块。

历史验证保留在 [Cluster-3 固定提交](https://github.com/sctmes/kun-deployment/tree/4f829f140d30d166d8094cc8d3831aedb0f37729)和 [Small-1 固定提交](https://github.com/sctmes/kun-deployment/tree/36de177e0e30db9e4ffd510f3db6f8d8f03a7bf9)，不作为现场装机入口。此前根目录的签名式制包工具可在[旧固定提交](https://github.com/sctmes/kun-deployment/tree/26944623eb3070d591c2ad3dcee84e474b4ee2ea)复现。
