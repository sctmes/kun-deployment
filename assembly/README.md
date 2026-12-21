# 无源码制包与装机参考

面向现场运维的操作步骤以[离线装机网站](https://sctmes.github.io/kun-deployment/)为准。本节的 `test-small-1` 示例只用于合成环境，宁福现场包见下节。

构建工程师可以在已安装 Nix 的 x86-64 Linux 上，用配套运行包验证合成单机配置：

```sh
nix --extra-experimental-features 'nix-command flakes' run \
  --no-write-lock-file path:./assembly \
  -- test-small-1 /absolute/path/runtime.tar.zst "$PWD/site.tar.zst"
```

运行包可用本地文件或锁定的 HTTPS Release 下载地址。它包含 KUN 二进制、OST、初始化 SQL 与 KUN 导出的通用运行模块；本仓库按锁定提交导入裸机底座并提供现场参数。运行包须与组装版本配套；已发布版本使用各自固定的组装提交。

制包不连目标机、不问现场密码、不写目标盘。成功后才会生成含 NixOS 及其依赖、安装器、磁盘布局的离线包。

## 宁福一期现场包

从[离线装机页](https://sctmes.github.io/kun-deployment/)选择现场，只制一份整站安装包。为每台要装的机器另存一张离线装机单，包可以重复使用。制包在能联网的 x86-64 Linux 或 WSL2 上运行；不需要 GitHub 账号、KUN 源码或现场密码。到现场后，笔记本接入与服务器相同的业务网，使用装机单上的节点地址安装，不需要在线下载依赖。不要使用 VIP 当作装机地址；管理网仅用于装机后的维护。维护者在出发前私下提供现场维护密码，参见[密码交接](../docs/site-maintenance-credentials.md)。

在标准 NixOS U 盘系统设好服务器静态 IP 和 `nixos` 临时密码，回到笔记本运行页面生成的命令：

```sh
tar --zstd --occurrence=1 -xOf kun-ningfu-phase1-r1.tar.zst install.sh > install.sh
bash install.sh kun-ningfu-phase1-r1.tar.zst server-01
```

安装地址直接从包内清单取所选节点的业务 IP，不需要再填。装机中依次输入 U 盘临时密码、确认节点与系统盘、输入并确认现场维护密码。两种服务器密码必须不同，不写进命令。不用准备 SSH 密钥或手动核对主机指纹。正式系统的维护账号是 `kun-maint`，仅从管理网登录，禁止 root 直接 SSH 登录。

### 全新站点首次上线

仅在整个站点从未承载业务、没有旧节点仍持有同一业务地址时，三个节点的安装命令都加 `--new-site`。重装或替换现有站点的机器不加。安装后拔掉 U 盘，各节点从系统盘启动，顺序不限。只准备声明的空白数据盘，不自动擦除记录了已有文件系统或 DRBD 元数据的数据盘。待两份数据副本同步、见证节点正常参与且 KUN 就绪后，初始数据节点发布业务地址。该流程不授权重装、重启后的重新接管或故障切换；无法确认旧入口隔离时仍不接管。

在能连通业务网的笔记本打开页面给出的「KUN 就绪检查」。看到 `ready` 后再做现场安排的业务操作；正常验收不用逐台登录。此接口检查应用，不是持续的集群健康看板。若地址一直打不开，由维护者排查。

### 已有站点

默认安装只准备系统盘，不自动擦除、初始化现有数据盘，不自动发布业务地址。恢复和换机由维护者使用已有的维护与隔离流程。
