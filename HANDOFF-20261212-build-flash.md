# A7S 构建与宿主烧写交接

## 结果

- 独立 worktree：`/home/denes/Allwinner/A7S/debian-a7s-build-flash`
- 分支：`task/a7s-build-flash`
- 起点：`3af3f1c`
- 原提交：`1b96b2b` 构建输入；`f025d80` 宿主烧写候选；`e503812` 初版交接。
- 整改提交：`2b1162a` F1/F2/F8；`6cbf588` F3/F4；`b66e8e4` F5/F6 与 BSP 生成头。
- 原 `debian-a7s` 工作区未提交 diff SHA-256：`1873267e93d0f869a67662d79f144757c781ff05a3a018ae814170198d8dc177`，与开工前一致。
- `Share/flash.sh` 未修改，SHA-256 仍为 `be3dfc01f7445a79d3bb5c125a14f85c984bc8519750f66619fb14e266cfe04e`。

## 失败基线

- 原定向测试：`pytest -q tests/test-flash.py tests/test-verify.py`，56 passed。
- F1/F2/F8 新增测试在修复前：12 passed / 11 failed。
- F3/F4 新增测试在修复前：8 passed / 4 failed。
- F6 新增测试用旧 `build-boot-chain.sh` 运行：7 failed / 1 passed；修复后 8 passed。
- 验收报告的原复现目录保留在 `/tmp/a7s-accept-tail.9IUITK`、`/tmp/a7s-accept-preflight.OfI4nV`、`/tmp/a7s-accept-kernel-now.40Y2qK` 和 `/tmp/a7s-build-image-test`。

## 构建修复

- `build-image.sh` 先执行 `tools/validate-seed.sh`。种子必须正好 32 MiB，MBR 为 `55aa`，分区 1 可启动、类型 `83`、起始 LBA `65536`、扇区数 `8323072`，分区 2-4 为空。
- `build-image.sh` 要求内核和 boot 清单含真实哈希行。boot 清单必须来自真实构建，`artifact_fresh=yes`，并含 boot0/ATF/U-Boot 的提交和源码指纹。
- `build-image.sh --inside-fakeroot` 只接受外层已证明的输入；没有 `A7S_BOOT_PROVENANCE_OK=1` 时直接失败。
- `tools/build-boot-chain.sh` 默认构建记录 boot0、ATF、U-Boot 的 HEAD、tracked dirty 状态和源码指纹。构建 marker 之后 boot0 或 FIP 未更新即失败；构建期间源码变化也失败。
- `--skip-build` 只接受已有的真实构建清单。它重新校验清单哈希、源码提交/指纹和产物 magic；不重新运行 builder。
- `tools/install-kernel.sh` 一次构建 `Image dtbs modules`。Image、DTB 和模块树先进入同一事务暂存目录，全部校验通过后才替换正式位置。
- 替换前把旧 Image、旧 DTB、旧模块树和旧 manifest 放入备份目录。`modules_install` 失败、模块树改名失败或 Image 改名失败时，旧状态完整恢复。
- `tools/install-kernel.sh` 用受控模板 `tools/kernel/sunxi-autogen.h` 生成临时 include 头，通过 `KCFLAGS=-I<临时目录>` 编译。内核树已有不同头文件时直接失败，不静默复用未知旧文件。
- 内核 manifest 记录 autogen 模板路径、模板哈希、生成头哈希和已有头状态。

## 宿主烧写候选

- 权威副本只在 `Share/flash.sh`；`debian-a7s` 仓库无 tracked 宿主副本。
- 候选：`tools/host/flash.sh` 和 `tools/host/flash-lib.sh`。
- 差异：`tools/host/Share-flash.diff`，参考副本哈希未变。
- 说明：`tools/host/README.md`。
- 布局：boot0 LBA 256、FIP 备份 LBA 24576、FIP 主份 LBA 32800、rootfs LBA 65536。
- 全盘尾块写入同时设置输入 `skip` 和输出 `seek`。4 MiB + 512 B、5 MiB 和 4 MiB + 1536 B 真实 `dd` 测试通过，写入范围外哨兵保持不变。
- 写 boot0/FIP 前先检查 `extlinux.conf`，并挂载 extlinux 分区、检查目录、写删探针、卸载。缺配置、挂载失败、目录缺失、不可写或卸载失败都在组件写入前退出。
- 写入前对目标做 512 B 和 4 MiB direct-I/O 探针。不支持 O_DIRECT 时返回明确的 `direct I/O unsupported`，不回退缓存读。
- 组件写入后按精确块数 direct-I/O 回读；短读、哈希不一致和字节不一致均失败。full-image 写入和回读使用同一 tail 偏移语义。
- 发布 `extlinux.conf` 仍在所有组件回读通过后执行；同目录临时文件、原子改名、复核内容。

## 测试

```sh
cd /home/denes/Allwinner/A7S/debian-a7s-build-flash
PYTHONDONTWRITEBYTECODE=1 pytest -q tests/test-*.py
```

- tmpfs：242 passed。
- ext4 `TMPDIR`：236 passed、6 skipped、1162 subtests passed。跳过项都是目标文件系统不支持 512 B O_DIRECT 的成功路径；显式不支持错误路径仍通过。
- 专项：
  - `pytest -q tests/test-host-flash.py`
  - `pytest -q tests/test-build-inputs.py`
  - `bash tools/validate-seed.sh ../debian-a7s/boot-seed-32M.img`
- 真实普通文件测试覆盖：空种子、1 字节、33 MiB、坏 MBR、坏分区字段、过期 boot 清单、篡改 boot 产物、`modules_install` 失败、模块/Image 改名失败、非 4 MiB 整倍数尾块。

## 风险与限制

- 未写真实 SD/eMMC，未冷启动，未发布，未推送，未重启，未上板。
- `--skip-boot-build` 现在要求之前的真实构建清单；没有清单时必须先运行默认构建。
- 真实完整构建会重建 boot0/FIP 和内核，耗时较长，并依赖完整交叉编译环境。
- 部分 USB 读卡器不支持 O_DIRECT。候选按要求直接失败，不退回缓存读。
- 多文件替换只能通过命令失败回滚，不能抵抗替换过程中的断电。需要断电原子性时应改为单文件 A/B 方案。
- `tests/test-rootfs-image-metadata.sh` 与 `tests/test-rootfs-package-db.sh` 需要真实 rootfs；普通主机测试不构造完整 rootfs。

## 独立复验

1. `git -C /home/denes/Allwinner/A7S/debian-a7s-build-flash log --oneline -6`
2. `cd /home/denes/Allwinner/A7S/debian-a7s-build-flash && PYTHONDONTWRITEBYTECODE=1 pytest -q tests/test-*.py`
3. `bash tools/validate-seed.sh ../debian-a7s/boot-seed-32M.img`
4. 只有存在真实 boot 清单时：`bash tools/build-boot-chain.sh --skip-build --boot0-dir ../boot0-A7S --manifest build/boot-inputs.sha256`
5. `bash tools/host/flash.sh --dry-run /tmp/a7s-dry-target ../Share/debian-trixie-a7s.img`
6. 板端测试前只使用明确空闲的 SD 卡，并先运行候选 `--dry-run`。
