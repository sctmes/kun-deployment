# kun-deployment

KUN 站点配置、离线装机工具和运维网站。

## 现场装机入口

从 [KUN 离线装机网站](https://sctmes.github.io/kun-deployment/) 选择现场，按页面指引在 Windows（WSL2）或 x86-64 Linux 笔记本上制包，再按各机器的装机单到现场安装。每个现场只需制一个安装包。制包使用锁定的运行包，不需要 KUN 源码、GitHub 账号或现场密码。

- [装机和制包参考](assembly/README.md)
- [宁福一期现场清单](sites/ningfu-phase1/README.md)：从业务网装机，通过 VIP 验收；管理网仅用于装机后的维护。

<a id="operations"></a>

## 技术维护

现场操作以[装机网站的故障提示](https://sctmes.github.io/kun-deployment/#after-install)为入口。维护者按以下场景进入 KUN 部署篇（需有 KUN 仓库读权限），查看命令、执行前提和必须停止的情况：

- [原节点断电或断网后恢复](https://github.com/sctmes/kun/blob/main/ARCHITECTURE/deployment.md#witnessed-return)
- [更换空白数据节点、恢复双副本](https://github.com/sctmes/kun/blob/main/ARCHITECTURE/deployment.md#witnessed-rejoin)
- [业务中断、需要接管](https://github.com/sctmes/kun/blob/main/ARCHITECTURE/deployment.md#witnessed-takeover)
- [已明确授权的整站清库重建](https://github.com/sctmes/kun/blob/main/ARCHITECTURE/deployment.md#site-install-and-rebuild)

装机和验收不需要访问私有仓库。

## 版本怎么编号

- **装机工具与通用运行包**：用同一个 `installer-v1`、`installer-v2` 等 Release 标签。标签指向配套的组装提交，该 Release 的资产提供对应运行包；正式开始按此编号前，沿用现有 `runtime-3.0.0-rc.1` 预发布；还未上线的演练阶段可原位替换这一条预发布。
- **站点交付**：各现场独立递增修订号。例如宁福一期首次交付为 `ningfu-phase1-r1`，下一次正式交付为 `ningfu-phase1-r2`。站点正式交付采用不同配置或运行版本时递增该修订，不因发了另外一个现场而递增。现场修订不是 KUN 产品版本；产品版本由运行包来源记录。
- **默认入口**：Pages 每次构建只解析一次 GitHub latest，并从解析出的具体标签读取站点清单。页面、装机单和复制的制包命令使用同一个标签；不会拿 main 的现场数据搭配旧包。首次正式发布前，GitHub latest 返回 404 时使用 `web/installer-preview.txt` 固定的预发布。正式交付后不覆盖旧标签及其资产。
- **切换顺序**：验证配套制品后打标签。新组装器须配套含节点重入工具的运行包，不混用旧预发布资产。在 Release 草稿中上传配套运行资产，确认上传完整后将草稿和资产一起发布。发布后不用 GitHub 登录，确认安装资产可下载，再更新网站。预上线阶段仍只维护一条预发布。

## 更新装机网站（维护者）

GitHub Pages 从 `gh-pages` 根目录发布。PR 工作流只检查候选清单和网站构建，不发布。更新网站时，在干净的 `main` 检出执行：

```bash
bash web/prepare-release.sh
tag=$(cat web/.release/tag.txt)
curl -q -fSL --output /dev/null \
  "https://github.com/sctmes/kun-deployment/releases/download/$tag/kun-runtime-x86_64-linux.tar.zst"
(cd web && RUSTUP_TOOLCHAIN=1.98.1 trunk build --release --locked)
```

用单独的工作树检出最新 `gh-pages`，以 `web/dist/` 的构建产物替换其网站文件，保留根目录的 `.nojekyll`（没有就创建）。核对变更后提交，用维护者已有的 GitHub 登录普通推送到 `gh-pages`，不强推。GitHub 完成部署后，匿名打开网站，确认页脚与任一站点制包命令都指向此次发布的标签。

## 三仓边界

- `sctmes/dotfiles` 提供通用裸机底座；本仓库按锁定提交导入。合并裸机底座时保留被锁提交的历史；如果 squash，正式发布前把组装锁更新到已合入的提交。
- `sctmes/kun` 维护服务、数据库和通用拓扑；构建侧只导出明确列出的运行文件和模块。
- 本仓库负责版本锁定、现场配置、组装安装、Release 分发和运维网站，不维护第二套应用或裸机模块。

历史验证保留在 [Cluster-3 固定提交](https://github.com/sctmes/kun-deployment/tree/4f829f140d30d166d8094cc8d3831aedb0f37729)和 [Small-1 固定提交](https://github.com/sctmes/kun-deployment/tree/36de177e0e30db9e4ffd510f3db6f8d8f03a7bf9)，不作为现场装机入口。此前根目录的签名式制包工具可在[旧固定提交](https://github.com/sctmes/kun-deployment/tree/26944623eb3070d591c2ad3dcee84e474b4ee2ea)复现。
