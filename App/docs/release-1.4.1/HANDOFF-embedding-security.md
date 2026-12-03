# 共享嵌入服务的 libzstd1 修复

主线 `cc481489b5a0cefd3410364fa02172c9d45e051f` 的发布作业扫描批准的嵌入镜像时检出 CVE-2026-124851。旧镜像摘要为 `sha256:31b1263b50684aa368c3d324a33c6addb223767512dd85b3d886b74cffda9cd6`。Debian trixie 的修订版本为 `1.5.7+dfsg-1+deb13u1`。[发布作业](https://github.com/X1aoB/Project_Snow/actions/runs/47020697969/job/143969173214) · [Debian 安全公告](https://security-tracker.debian.org/tracker/DSA-6657-1)

2026-12-03 03:05 UTC 从宿主机和项目共享嵌入容器内分别读取 dpkg 记录。宿主机为上述已修订版本，运行中的容器为 `1.5.7+dfsg-1`，镜像与被拦截的摘要一致。原始测量保存在本机 `runtime/release-1.4.1/release-ops/cc481489b5a0/server-libzstd1-baseline.json`。生产应用当时为 1.4.0。

默认构建目标继承该批准摘要，升级 libzstd1，核验修订版本下限和其余 Debian 包清单，然后恢复服务运行用户。模型文件和 Python 环境取自父镜像。PR 构建和发布构建均比较两个实际镜像里逐文件读取的模型清单，检查候选的 libzstd1 版本，随后比较真实向量，扫描选定镜像。模型为 bge-small-zh-v1.5，维度为 512。

服务器隔离探针回执为 `840e5d7600f5e6c6c27533f167782e99380d901dc22f98aef74ef729d6a97066`。小B批准该探针对应的单次共享镜像替换，并随后批准应用候选回执。正式晋级已消费授权。线上容器镜像摘要为 `sha256:74b53c43c062386b6b83e534499a8f4a0adab664579d7179844803bfae90a3ca`，实读修订为 `1.5.7+dfsg-1+deb13u1`；9 个模型文件的摘要符合发布证明，实际检索成功。已回读 GitHub 批准镜像变量，与生产摘要一致。绿色 1.4.0 的镜像与锚点仍可供恢复。[生产验收](../release-1.4.1-validation.md#候选验收与生产晋级) · [恢复规程](../../ops/RECOVERY.md)
