# A7S 构建与宿主烧写交接

## 结果

- 独立 worktree：`/home/denes/Allwinner/A7S/debian-a7s-build-flash`
- 分支：`task/a7s-build-flash`
- 起点：`3af3f1c`
- 提交：`1b96b2ba598df0911d17fe6843cc4a91200d1582` 构建修复；`f025d8046c4765ab8ef849a276d170f9184cc0c3` 宿主烧写候选
- 原 `debian-a7s` 工作区未提交 diff SHA-256：`1873267e93d0f869a67662d79f144757c781ff05a3a018ae814170198d8dc177`，与开工前一致。
- `Share/flash.sh` 未修改，SHA-256 仍为 `be3dfc01f7445a79d3bb5c125a14f85c984bc8519750f66619fb14e266cfe04e`。

## 失败基线

原有定向测试：`pytest -q tests/test-flash.py tests/test-verify.py`，结果 56 passed。

新增回归测试在实现前运行：构建组 1 passed / 10 failed，宿主组 1 passed / 10 failed。首次宿主结果含测试夹具路径错误；修正夹具后，失败仍集中在缺少内核安装器、boot 链构建器、宿主候选脚本，以及 `configure-rootfs.sh` 未使用统一安装器。

## 构建修复

- `build-image.sh:30` 默认先构建 boot0/FIP，再执行 rootfs 配置；`--skip-boot-build` 是显式跳过。
- `build-image.sh:43` 检查内核与 boot 清单，`build-image.sh:69` 和 `build-image.sh:101` 两次校验全部输入哈希。
- `build-image.sh:125` 输出镜像哈希，并生成 `debian-trixie-a7s-current.sha256`。
- `configure-rootfs.sh:94` 改用统一内核安装器。
- `tools/install-kernel.sh:69` 一次构建 `Image dtbs modules`，避免只执行 `modules_install` 打包旧 `.ko`。
- `tools/install-kernel.sh:98` 先暂存 `modules_install`，成功后再替换旧模块树。
- `tools/install-kernel.sh:126` 记录内核提交、dirty 状态、Image/DTB/模块哈希。
- `tools/build-boot-chain.sh:54` 默认重建 boot0/FIP；`:69` 校验大小、对齐和 magic；`:93` 记录 boot0、ATF、U-Boot 来源及产物哈希。

## 宿主烧写候选

- 权威副本只在 `Share/flash.sh`；`debian-a7s` 仓库无 tracked 宿主副本。
- 候选：`tools/host/flash.sh` 和 `tools/host/flash-lib.sh`。
- 差异：`tools/host/Share-flash.diff`。
- 说明：`tools/host/README.md`。
- 布局：`tools/host/flash-lib.sh:4`，boot0 LBA 256、FIP 备份 LBA 24576、FIP 主份 LBA 32800、rootfs LBA 65536。
- 卸载：`tools/host/flash-lib.sh:77`，卸载失败或仍挂载即停止。
- 写入回读：`tools/host/flash-lib.sh:101`，精确块数写入，直接 I/O 回读，短读/短写/哈希/字节不一致均失败。
- 发布顺序：`tools/host/flash-lib.sh:209`，先卸载，再写 boot0 和两份 FIP，全部校验后最后发布 extlinux。
- 配置发布：`tools/host/flash-lib.sh:153`，同目录临时文件、原子改名、复核内容、失败保留旧配置。
- 全盘回读：`tools/host/flash-lib.sh:225`，直接 I/O 计算完整镜像 SHA-256。
- 主流程：`tools/host/flash.sh:255`。

## 测试

```sh
cd /home/denes/Allwinner/A7S/debian-a7s-build-flash
PYTHONDONTWRITEBYTECODE=1 pytest -q tests/test-*.py
```

结果：205 passed。

真实产物只读检查：

```sh
bash tools/build-boot-chain.sh --skip-build \
  --boot0-dir ../boot0-A7S \
  --manifest /tmp/a7s-boot-inputs-real.sha256

bash tools/host/flash.sh --dry-run \
  /tmp/a7s-dry-target \
  ../Share/debian-trixie-a7s.img
```

结果：boot0 241664 bytes、FIP 604160 bytes 校验通过；4 GiB 镜像 dry-run 通过，未写目标。

## 风险与限制

- 未运行完整镜像构建。worktree 缺少 gitignored 的 `rootfs/`、`local-repo/`、`boot-seed-32M.img`、固件和工具载荷。
- 未写真实 SD/eMMC，未冷启动，未发布，未推送，未重启。
- 新默认构建会重建 boot0/FIP，耗时更长，并依赖完整交叉编译环境。
- `--skip-boot-build` 只校验现有 boot 产物的大小、magic 和哈希，不证明源码新鲜；该选择会写入 provenance。
- 部分 USB 读卡器不支持 O_DIRECT。候选按要求直接失败，不退回缓存读。
- `tests/test-rootfs-image-metadata.sh` 与 `tests/test-rootfs-package-db.sh` 未运行；worktree 无 `rootfs.ext4` 和 `rootfs/var/lib/dpkg/status`。

## 独立复验

1. `git -C /home/denes/Allwinner/A7S/debian-a7s-build-flash log --oneline -3`
2. `cd /home/denes/Allwinner/A7S/debian-a7s-build-flash && PYTHONDONTWRITEBYTECODE=1 pytest -q tests/test-*.py`
3. `bash tools/build-boot-chain.sh --skip-build --boot0-dir ../boot0-A7S --manifest /tmp/a7s-boot-inputs-real.sha256`
4. `bash tools/host/flash.sh --dry-run /tmp/a7s-dry-target ../Share/debian-trixie-a7s.img`
5. 板端测试前，只使用明确空闲的 SD 卡，并先运行候选 `--dry-run`。
