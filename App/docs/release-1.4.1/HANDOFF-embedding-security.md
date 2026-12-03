# 共享嵌入服务的 libzstd1 修复

主线 `cc481489b5a0cefd3410364fa02172c9d45e051f` 的发布作业扫描批准的嵌入镜像时检出 CVE-2026-124851。旧镜像摘要为 `sha256:31b1263b50684aa368c3d324a33c6addb223767512dd85b3d886b74cffda9cd6`。Debian trixie 的修订版本为 `1.5.7+dfsg-1+deb13u1`。[发布作业](https://github.com/X1aoB/Project_Snow/actions/runs/47020697969/job/143969173214) · [Debian 安全公告](https://security-tracker.debian.org/tracker/DSA-6657-1)

2026-12-03 03:05 UTC 从宿主机和项目共享嵌入容器内分别读取 dpkg 记录。宿主机为上述已修订版本，运行中的容器为 `1.5.7+dfsg-1`，镜像与被拦截的摘要一致。原始测量保存在本机 `runtime/release-1.4.1/release-ops/cc481489b5a0/server-libzstd1-baseline.json`。生产应用当时为 1.4.0。

默认构建目标继承该批准摘要，升级 libzstd1，核验修订版本下限和其余 Debian 包清单，然后恢复服务运行用户。模型文件和 Python 环境取自父镜像。PR 构建和发布构建均比较两个实际镜像里逐文件读取的模型清单，检查候选的 libzstd1 版本，随后比较真实向量，扫描选定镜像。模型为 bge-small-zh-v1.5，维度为 512。

取得新摘要与签名发布证明后，按 [共享服务维护规程](../../ops/RECOVERY.md) 在服务器检查容量、两色锚点、固定备份、新旧镜像和隔离探针。记录对应该候选和摘要的维护授权，再按候选回执流程操作。替换后须实读运行中容器的包版本、模型和检索健康。应用晋级仍以小B对具体回执的批准为准。
