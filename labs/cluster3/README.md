# Cluster-3 按需演练

在 Linux x86_64 控制端用 Nix、KVM 和可用磁盘空间运行。不挂 CI、不需要
116 上的旧构建和实验目录；不要在现场主机上运行。本入口只覆盖 Cluster-3
实验构建，现有 Small-1 和真实站点不变。
VM 启动、控制台和隔离交换机由锁定版本的 NixOS 测试驱动负责。演练仍经
原版安装介质的内核和 initrd 启动，再由 `nixos-anywhere` 经 SSH 从签名缓存
装入空盘。这里不使用测试驱动的来宾后门或宿主 Nix store 共享，也不声称
覆盖实机的 USB/固件引导。

    nix run ./labs/cluster3#ops-lab -- list

从 KUN Draft #42 的分支取出列表所示的精确提交，作为第一个参数。构建阶段
需要网络、GitHub 访问、Docker 镜像和按仓库要求配置好的 Cargo 镜像。关闭
公网后才做安装与故障演练。路径用无空格的绝对路径，并预留至少 35 GiB；每轮
的四块合成盘另占约 12 GiB，串行运行，结束后可删除该轮自己的 target.qcow2，
保留 scenario.log。

    nix run ./labs/cluster3#ops-lab -- build /work/kun /work/cluster3-build
    nix run ./labs/cluster3#ops-lab -- bundle /work/cluster3-build/artifacts /work/handoff
    nix run ./labs/cluster3#ops-lab -- verify /work/handoff
    nix build ./labs/cluster3#stock-live --no-link --print-out-paths
    nix run ./labs/cluster3#ops-lab -- run /work/handoff /nix/store/…-iso /work/node1 1

第四行输出的是第五行的 ISO 路径。`bundle` 生成三台业务节点、模拟 IMS
及磁盘脚本的五个有序安装根，仅使用当次生成并立即清除的实验签名私钥。
`handoff/bundle` 是制品；同级的期望安装根、受信公钥和组件摘要是本控制端
生成的验收输入，不能换成制品内的自报值。跨机交接时从独立可信渠道交付这些输入。

节点 1 是叠加故障场景：断电前确认它同时持有 VIP、PD 主节点和所有 TiKV 分片主副本。
把最后一个参数分别改为 2、3，并使用不同的结果目录，复验剩余故障目标；
这两轮不指定 TiKV 主副本的位置。
每轮来一套新空盘，校验来宾程序摘要、同 VIP 的登记／预测、真实异步 OST、
冷重启、删除、失多数撤 VIP、恢复后写入和未确认少数派记录。只对合成数据，
不启用公网接入、不使用任何现场凭据。已安装的 VM 不挂宿主存储。
第 35 秒发出的 Store 只跑一次。看 `FIXED_EARLY_PROBE`、恢复后的
`EARLY_STORE_READBACK` 和独立的 `FUNCTIONAL_RECOVERY`；超时不代表未写入，
也不要重发。选主、就绪和 VIP 接管的时间从同一轮的来宾日志核对。固定探测点
不是恢复上限；正式构建、Windows/WSL2 装机端和真实现场要分别验收。

## 优化构建候选

把前两步分别换成 `build-release` 和 `bundle-release`，使用全新的构建
目录和交付目录；其余命令不变。普通 `bundle` 不接受候选制品，反向也不
接受，避免误用旧包。继续用合成凭据并分别验证三个故障目标。这一步只
比较优化构建后的业务结果，不替代现场 OST 签名、数据库认证或发布审批。
