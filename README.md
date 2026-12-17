# kun-deployment

KUN 站点配置、裸机配置和离线安装工具。KUN 应用源码不在此仓库。

## 新交付入口（开发中，暂勿用于现场）

运维人员将在 GitHub Pages 选择站点和机器，复制一条命令，在已装好 Nix 的 x86_64 Linux 或 WSL2 上组装站点离线包。命令固定部署仓的提交和 GitHub Release 的版本化二进制附件，不需要 KUN 源码、GitHub 登录或 SSH 凭据。现场从工作笔记本经 LAN 安装到确认过的磁盘；本轮只验装机、拔介质冷启动和业务，不做原地升级、回退或保留旧数据。

- [无源码组装原型](assembly/README.md)目前只支持合成 Small-1，不能装到实机，也不是宁福的交付入口。
- [宁福一期蓝奇 IMS（Small-2 Witnessed）现场清单](sites/ningfu-phase1/README.md)用于准备真实站点配置。公开配置不包含现场密码或其他凭据。

## 历史演练

仓库根 flake 和 [Small-1 旧 runbook](docs/small-1-runbook.md)仅保留历史实验入口。根 flake 依赖开发机上的 KUN 源码检出；旧 runbook 的签名、单独校验和升级回退流程不适用于本轮新交付。不要把它们作为现场安装指引。
