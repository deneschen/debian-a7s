# A7S 构建与宿主烧写交接

## 结果

- 独立 worktree：`/home/denes/Allwinner/A7S/debian-a7s-build-flash`
- 分支：`task/a7s-build-flash`
- 起点：`3af3f1c`
- 原提交：`1b96b2b` 构建输入；`f025d80` 宿主烧写候选；`e503812` 初版交接。
- 整改提交：`2b1162a` F1/F2/F8；`6cbf588` F3/F4；`b66e8e4` F5/F6 与 BSP 生成头；`7668063` 内核生成配置预检。
- 二轮整改提交：`3e96260` 失败测试；`87c4201` 回滚与配置同步；`0e98adb` 配置快照；`f31265c` GPU 清单；`cacb2e7` 清单测试；`13f8183` 强制重建生成配置；`ab00960` 保留未变生成头时间戳。
- 三轮整改提交：`f1382b2` 失败测试；`8cee56c` GPU 清单目标绑定；`37cef4d` 启动区事务回滚；`1f6fb4f` 发布暂存哈希复核。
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
- 每次构建前先删除 `autoconf.h`、`auto.conf` 和 `auto.conf.cmd`，再运行 `olddefconfig`。真实内核实验证明：只运行 `olddefconfig` 不会重算时间戳上“已最新”的陈旧头文件。
- 重算后比较旧副本：若 `.config` 和生成内容均未变，恢复生成头原 mtime，避免无意义的全量重编。内容变化时保留新 mtime，强制相关对象重建。
- 生成后仍缺失、或构建期间 `.config`/autoconf/auto.conf 变化，均直接失败。
- 内核 manifest 记录配置同步前后的 `.config`、`autoconf.h`、`auto.conf` 哈希，以及 `kernel_config_sync_changed=yes|no`、`kernel_config_mtime_preserved=yes|no`。
- 回滚逐项检查 Image、DTB、模块树和 manifest 的恢复结果。任一恢复失败时保留整个事务目录，输出旧模块树备份路径和恢复命令，并返回非零。

## 宿主烧写候选

- 权威副本只在 `Share/flash.sh`；`debian-a7s` 仓库无 tracked 宿主副本。
- 候选：`tools/host/flash.sh` 和 `tools/host/flash-lib.sh`。
- 差异：`tools/host/Share-flash.diff`，参考副本哈希未变。
- 说明：`tools/host/README.md`。
- 布局：boot0 LBA 256、FIP 备份 LBA 24576、FIP 主份 LBA 32800、rootfs LBA 65536。
- 全盘尾块写入同时设置输入 `skip` 和输出 `seek`。4 MiB + 512 B、5 MiB 和 4 MiB + 1536 B 真实 `dd` 测试通过，写入范围外哨兵保持不变。
- 写 boot0/FIP 前先检查 `extlinux.conf`，并挂载 extlinux 分区、检查目录、写删探针、卸载。缺配置、挂载失败、目录缺失、不可写或卸载失败都在组件写入前退出。
- 预检时把 `extlinux.conf` 固定为只读快照，记录大小和 SHA-256。direct-I/O 探针后、首次组件写入前复核快照和源配置；源配置删除、改写或快照变化时零写入退出。
- 发布阶段只接受已核验快照。组件写入开始后源配置再变化，不影响已固定的发布内容。快照由 `EXIT` trap 清理。
- 写入前对目标做 512 B 和 4 MiB direct-I/O 探针。不支持 O_DIRECT 时返回明确的 `direct I/O unsupported`，不回退缓存读。
- 组件写入后按精确块数 direct-I/O 回读；短读、哈希不一致和字节不一致均失败。full-image 写入和回读使用同一 tail 偏移语义。
- 发布 `extlinux.conf` 仍在所有组件回读通过后执行；同目录临时文件、原子改名、复核内容。

## 三轮整改：GPU 目标绑定与启动区回滚

- `tools/write-gpu-manifest.sh` 新增 `--verify`。写入和复核共用模块对校验：`cmp`、实际 `vermagic`、源/入镜 SHA-256。
- `--verify` 要求固定头字段各出现一次：release、source、source hash、installed、installed hash、vermagic。
- `--verify` 要求清单恰好两条哈希行，路径必须等于调用方给出的实际源模块和入镜 `extra/pvrsrvkm.ko`。清单自述路径不单独采信。
- `build-image.sh` 在 `mke2fs` 前调用 `--verify`，传入本次构建的 release、内核源模块路径和 rootfs 安装路径。
- 缺失、无关条目、漏源路径、漏入镜路径、错 release、错 vermagic、内容不符、路径顶替均在组盘前非零退出，不调用 `mke2fs`。
- `write_components` 在首次组件写入前建立事务目录，direct-I/O 备份 boot0、FIP 主份、FIP 备份三个旧范围，记录大小和 SHA-256。
- 任一组件写入或 extlinux 发布失败时，恢复三个旧范围并 direct-I/O 回读。恢复失败保留事务目录和三个备份，stderr 输出每个备份绝对路径和 `dd` 恢复命令。
- 成功路径删除事务目录，范围外字节保持不变。
- 发布 `extlinux.conf` 时先校验复制到分区上的暂存文件哈希和大小，再原子改名；改名后再校验目标文件哈希。发布中快照被改写时不发布篡改内容。

## 测试

```sh
cd /home/denes/Allwinner/A7S/debian-a7s-build-flash
PYTHONDONTWRITEBYTECODE=1 pytest -q tests/test-*.py
```

- tmpfs：278 passed、1165 subtests passed。
- ext4 `TMPDIR`：265 passed、13 skipped、1162 subtests passed。跳过项都是目标文件系统不支持 512 B O_DIRECT 的成功路径；显式不支持错误路径仍通过。
- 专项：
  - `pytest -q tests/test-host-flash.py`
  - `pytest -q tests/test-build-inputs.py`
  - `bash tools/validate-seed.sh ../debian-a7s/boot-seed-32M.img`
- 真实普通文件测试覆盖：空种子、1 字节、33 MiB、坏 MBR、坏分区字段、过期 boot 清单、篡改 boot 产物、`modules_install` 失败、模块/Image 改名失败、非 4 MiB 整倍数尾块。

## 真实隔离构建

- 目录：`/home/denes/.orca/chat-scratch/8197e42c613c25b110d9d1c223f2fbf7/a7s-final-build`
- 命令：

```sh
A7S_ROOT=<scratch>/A7S \
A7S_BOOT0_DIR=<scratch>/A7S/boot0-A7S \
A7S_KERNEL_DIR=<scratch>/A7S/linux-5.15.147-a7s \
JOBS=16 bash build-image.sh
```

- boot0：`241664` 字节，SHA-256 `bb39432b2fd41bfea65dec477b413e05e6bd07501d64adc136d4ad623bc99ef2`。
- FIP：`604160` 字节，SHA-256 `e1eb7e660ef7ac1cde3a46f121fad311bed03efc391b62f87a892cf6ccad9347`。
- boot 清单：`build_skipped=0`、`artifact_fresh=yes`；boot0/ATF/U-Boot 均 `dirty=no`，记录源码指纹。
- Image：SHA-256 `2914c19b3a6dfe8bdb1caae86d5b06cdb66dcc625e3808aeddba236906f8b684`。
- DTB：SHA-256 `de597429b4940f3a7895714b976a67495ce84854d6815521bbbb219b1074712a`。
- 内核源码：`9f963018427f73a82fd5343036eef34b31da4e33`，`dirty=no`；`.config` 哈希 `c1d16170b3c317796471579290f0d4f53a05246505943200ca3db493bccf8e7c`。
- rootfs.ext4：`4261412864` 字节，SHA-256 `13b4f1e0217dfd9cd62b3903b6ddc0b44114bebad3b95a04d480c659de718503`。
- 最终镜像：`4294967296` 字节，SHA-256 `85fe7d8cd1a478ee6425c86bfbcd021d478716af420caad0ff7924fc5a0266d5`。
- rootfs 内 `extlinux/Image`、`extlinux/sunxi.dtb` 与上述构建产物哈希一致。
- `e2fsck -fn`、`build/outputs.sha256`、`build/kernel-inputs.sha256`、`build/boot-inputs.sha256` 全部通过。
- 镜像 boot0、FIP 主份、FIP 备份、rootfs 起始偏移的 `cmp` 全部通过。
- 种子 SHA-256 `915d1b42e1bf0eb712a6656da0932f9341c9e59c78cf3f990226f1fd96cf77a7`。新 boot0/FIP 会覆盖种子中的对应区域；镜像前缀与种子的差异全部位于 boot0/FIP 范围，范围外差异为 0。
- 内核清单覆盖 903 个树内 `.ko.xz`。`tools/write-gpu-manifest.sh` 另行生成 `build/gpu-module.sha256`，覆盖外置 GPU 构建产物和入镜的 `extra/pvrsrvkm.ko`，并校验两文件字节一致与 `vermagic`。
- `build-image.sh` 要求 GPU 清单存在、含哈希行，并把其文件项和来源注释并入 `build/all-inputs.sha256` 与 `build/provenance.txt`。GPU 源或入镜模块在组盘前变化会失败。

## 风险与限制

- 未写真实 SD/eMMC，未冷启动，未发布，未推送，未重启，未上板。
- `--skip-boot-build` 现在要求之前的真实构建清单；没有清单时必须先运行默认构建。
- 真实完整构建会重建 boot0/FIP 和内核，耗时较长，并依赖完整交叉编译环境。
- 部分 USB 读卡器不支持 O_DIRECT。候选按要求直接失败，不退回缓存读。
- 多文件替换只能通过命令失败回滚，不能抵抗替换过程中的断电。需要断电原子性时应改为单文件 A/B 方案。
- 启动配置“首次写前复核”与随后第一条写命令之间仍有不可消除的 TOCTOU 窗口；没有跨文件原子锁。快照保证复核后发布内容不再受源文件影响。
- 强制重建生成配置会删除内核树内的生成文件，再运行 `olddefconfig`。若 `.config` 有未知或冲突项，内核会按 Kconfig 规则改写 `.config`；manifest 记录改写前后哈希。
- `tests/test-rootfs-image-metadata.sh` 与 `tests/test-rootfs-package-db.sh` 需要真实 rootfs；普通主机测试不构造完整 rootfs。

## 独立复验

1. `git -C /home/denes/Allwinner/A7S/debian-a7s-build-flash log --oneline -6`
2. `cd /home/denes/Allwinner/A7S/debian-a7s-build-flash && PYTHONDONTWRITEBYTECODE=1 pytest -q tests/test-*.py`
3. `bash tools/validate-seed.sh ../debian-a7s/boot-seed-32M.img`
4. 只有存在真实 boot 清单时：`A7S_ROOT=.. bash tools/build-boot-chain.sh --skip-build --boot0-dir ../boot0-A7S --manifest build/boot-inputs.sha256`
5. `bash tools/host/flash.sh --dry-run /tmp/a7s-dry-target ../Share/debian-trixie-a7s.img`
6. 板端测试前只使用明确空闲的 SD 卡，并先运行候选 `--dry-run`。
7. `git -C /home/denes/Allwinner/A7S/debian-a7s-build-flash show --stat 13f8183`
