# A7S NPU 诊断：共享 SRAM 归属（2026-10-07）

2026-10-07 用户提供的启动与推理日志已验证本次故障原因：自建 U-Boot 遗漏厂商的共享 SRAM 归属切换，SYSCTRL `0x03000008` 的 bit1 原为 1；在 U-Boot 中清 bit1 后，同一内核、库和样例完成硬件推理。修复在 `u-boot/board/sunxi/board.c` 的 `board_init()`，在代码和栈进入 DRAM 后执行。

## 板端验证结果

原始 UART 原样保存为 `boot0-A7S/build/npu-sram-20261007/board-uart-20261007-sram-success.log`，共 21,592 字节，SHA256 `1770a3fa1afedf689d0db23c277d14a1978b32fb4abfe9f2aa4c32d692ac0300`。日志的 U-Boot 构建时间、FIP 大小及 BL31 版本与 SRAM 单变量诊断链相符；没有提供板端全盘哈希。

```text
A7S NPU SRAM: SYSCTRL[0x03000008] 00000002 -> 00000000
NOTICE:  BL31: v2.15.0(release):v2.15.0-384-g7c1c399bb
cur_freq: 1008000000
run time for this network 0: 3668 us.
run network done...
profile inference time=2771us, cycle=2926951
vpm run ret=0
=== vpm_run exit: 0 ===
```

内核记录 task `0x80040000` 的 `HW RUN`、`HW END`、`wait ... done` 和用户态等待返回，证明任务在硬件上完成。上面摘录按主题排列，原始日志保留实际顺序。

本次是 `/usr/share/a7s-npu/network_binary.nb`、`loop_count=1` 的成功测试，硬件 profile 约 2.77 ms，整个 run 调用约 3.67 ms。没有 golden 文件，因此本次验证任务完成，不验证输出数值精度；多模型和长时间运行仍是后续回归范围。

NPU 仍为 1008 MHz、DCDC2 840 mV，缓冲物理地址包括 `0x10b700000`、`0x10a7c0000` 和 `0x10c000000`（均大于 4 GiB）。本次成功使用上游 BL31 v2.15 和原有内核/用户态，说明修复此次挂死所需的改变是 SRAM 归属切换。

启动时 `4022000.sdmmc`（eMMC）出现两次 `cmd 18, RD SBE`；后续样例文件读取与硬件推理成功，提供的日志没有持续 EXT4 读错误。这不等于完成存储压力测试。末尾 `find: './sys/module/maxio/drivers': Input/output error` 位于 sysfs，不能据此认定 ext4/rootfs 损坏。

## 本轮确认的证据

- 厂商 `official/u-boot-aw2501/src/arch/arm/mach-sunxi/board_sun60iw2.c:119-132` 的 `sunxi_set_sramc_mode()` 对 `0x03000008` 做 RMW，清 bit1，注释明确是把 SRAM 交给 NPU；调用在 `src/board/sunxi/board.c:249-252`。本地主线 U-Boot 此前没有对应操作。
- boot0 实际栈在 `0x0008d000`，本地 data/BSS 延伸至 `0x000821ac`，位于 CPUX 共享 SRAM 窗口 `0x00074000..0x000f3fff`。厂商预编译 boot0 同样使用这段栈。因此切换应在 U-Boot 代码/栈/GD 已进入 DRAM 后执行，不能直接放进 boot0 的 `platform_shims.c`。
- 四个模型的 target 都是 A733 PID `0x1000003b`，格式版本与 VIPLite v2 兼容；它们各需 `0x79d00..0x80000` 内部 VIP SRAM。四模型共同失败与 SRAM 通路异常相容，但不能单独证明原因。
- 驱动的 `0x00400000` 是 NPU 内部 SRAM 地址窗口，CPU 的 `0x00074000` 是另一个地址空间；两者不同本身不是错误。
- 手册没有给出 SYSCTRL bit1 的复位默认值；本轮 UART 实测切换前为 `0x2`，切换后为 `0x0`。

## 诊断版实际改动

仅修改 `u-boot/board/sunxi/board.c:240`：在 `board_init()` 中清 SYSCTRL bit1，并打印前后值：

```text
A7S NPU SRAM: SYSCTRL[0x03000008] xxxxxxxx -> xxxxxxxx
```

U-Boot 初始 SP 为 `0x49f00000`；执行 `board_init()` 时已完成迁栈和重定位。反汇编确认最终指令对 `0x03000008` 读、清掩码 `0x2`、写、回读。

## 镜像与验证

诊断镜像：`Share/debian-trixie-a7s-npu-sram.img`，4 GiB。

| 产物 | SHA256 |
|---|---|
| 诊断镜像 | `de0973f74d30e89ba6e911c5ea640f80234c2d7d39e39523bd94d0daa502c8e6` |
| 诊断 FIP | `cdc8cb865e29470dc20fbbb95c1551bd5108a909aeb76cec400028e5e56b492b` |
| 新 U-Boot | `d24910088e02e151ad4231797c15b2b985f3c04702aacd55bedb8f0a9a469c5c` |
| 基线镜像（原 Share/debian-trixie-a7s.img） | `14f3228d45ec584bbd76e12a621047ca9209084b233ab46d97a2a9726560c58e` |
| 镜像内 boot0 | `5ae5510e3dc7f46ea0505396adc932b3691ad257239d921c4eb2ea508dbfc711` |
| 镜像内上游 BL31 monitor | `26d1328df0ab4f1f22778bc7fce455cee02f7f35a0c3d7d8425ade526782d327` |
| 镜像内 rootfs 范围 | `8d5cf7f33027925566cfbd13b0d19510eedffe1a6e86fefab5963612a8fd7a03` |

通过 U-Boot 构建与 ELF/DTB 校验、FIP 校验、逐块全盘对比、提取 rootfs 的 `e2fsck -fn`。相对基线，只有两份 FIP 中的 BL33 payload 改变；分区表、boot0、SCP、BL31、HW_CONFIG 和整个 rootfs 均逐字节相同。保留原 Share 基线和 vendorbl31 镜像。

构建/验证记录及原始 payload 在 `boot0-A7S/build/npu-sram-20261007/`。原有重包厂商 monitor/FIP 已备份为该目录的 `legacy-rewrapped-vendor-*.bin`；常规 `build/bl31-monitor.bin` 和 `build/fip.bin` 恢复为有效的本地上游 BL31 + 本轮 U-Boot 组合。主机验证与上述板端样例成功记录分别保存在 manifest 中。

## 一次冷启动怎样判读

本轮日志已满足以下第 1 种情况。下面保留实验步骤，便于后续复测。

烧录诊断镜像后断电再上电，保留完整 UART，尤其是上述 SRAM 前后值。在 Debian 执行：

```sh
sudo sh -c 'uname -a; cat /proc/cmdline; cat /sys/module/vipcore/version; a7s-npu-test; dmesg; cat /proc/interrupts' 2>&1 | tee npu-sram-result.txt
```

1. 原 bit1=1，切后=0，NPU 推理成功：可以把本次挂死归因于缺失的 SRAM 归属切换；再用模型矩阵验证。
2. 原 bit1 已为 0：该操作没有改变选择，不能作为本次故障解释。
3. 原 bit1=1，切后=0，仍同点挂死：缺失步骤真实存在但不足以修复；保留日志，再做原样厂商 monitor 的独立对照。
4. 回读 bit1 仍为 1：写入未生效；调查安全访问和寄存器权限，不宣称已验证 SRAM 假设。

历史记录出现过持续 MMC/ext4/I/O 错误。后续复测若出现持续错误或库/模型读失败，应先恢复存储健康再解释 NPU 结果。启动时一两次已恢复的 HS400 `RD SBE` 与持续文件系统读失败应分开判读。

## 修正此前 BL31 推论

- 旧 `Share/debian-trixie-a7s-vendorbl31.img`（SHA256 `ac4df042da1abda968b297aa6ebcc3d80006e45f007cb0f4b87e4de00e8b6bbc`）把厂商 payload 从 `+0x108` 搬到 `+0x1000`。厂商二进制含 ADRP 和绝对指针，这会破坏地址引用；FIP 格式通过不等于此对照可执行。
- 正确方案应保留整份原始 monitor，加载在 `0x48000000`，RVBAR 同为 `0x48000000`，执行首条 AArch64 `b +0x108`。原发布 boot0 只支持本地 `+0x1000` 格式；本轮已另建匹配原始 monitor 的 boot0，见下述备用包。
- `npu_status` 实际是 SID offset `0x88` 的 eFuse key 表项；DRM 字符串来自描述符查询/保存恢复，不能据此证明厂商 BL31 做了 NPU SRAM 初始化。
- 厂商 BL31 确有额外 SPC、CPUS SPC、R_TZMA 和 DMA 安全设置，目前没有证据把其中一项确定为 NPU 根因。

详尽静态证据在 `boot0-A7S/build/npu-sram-20261007/` 的 `npu-evidence.md`、`bl31-analysis.md`、`boot-security-analysis.md`。Radxa 的 [A7S LeNet 文档](https://docs.radxa.com/cubie/a7s/app-dev/npu-dev/model-zoo/lenet-caffe)可作模型部署的官方参考，不能替代本板成功推理证据。

## 无需重刷的只读取证

`Share/a7s-npu-snapshot` 是主机 Share 中另行发布的文件，未包含在本轮保持原样的 rootfs 内。因此在板卡 `/root` 或 `/tmp` 直接运行 `./a7s-npu-snapshot` 会报文件不存在。先把文件复制到板卡当前目录，再运行：

```sh
sudo python3 ./a7s-npu-snapshot > a7s-npu-snapshot.txt
```

它读取 SYSCTRL 与 CCU 的 6 个白名单地址，打印 SRAM 选择、NPU PLL/clock/gate/reset、用户态和模块/模型文件哈希、已加载模块 srcversion 与 IRQ 计数。它不运行推理、不切模块、不改硬件；不读取 NPU core、IRQ ACK、PCK 或安全控制器。若 `/dev/mem` 被限制，保留错误输出即可。

## 原样厂商 BL31 的备用对照包

SRAM 单变量实验已经成功，当前上游 BL31 可完成推理。下面保留 `Share/npu-native-20261007/` 的备用实验说明；这些产物仍未板测，不属于此次修复的必要步骤。本包不是此前错误重包的 vendorbl31.img。

已修正入口交接、vendor runtime DRAM MiB 字段（`+0x2c`）、32 个 trained DRAM 参数（`+0x30`），并让 U-Boot 从对应字段读取物理内存容量。保持已知本地 SCP 与 HW_CONFIG；当前 U-Boot 只调用兼容的 RUNNSOS `0x8000ff04`，不调用 vendor ARISC_STARTUP `0x8000ff10`。后者会把当前的 HW_CONFIG 地址当 SCP 镜像，不能在这一组合上使用。

| 产物 | SHA256 |
|---|---|
| 兼容两种 monitor 的 boot0 | `9baa6020541ec3c3ed0e1bc6977dd8adb642a444b40d7f1a71d22c1b6e6da8d8` |
| 本地 BL31 控制 FIP | `f6f866284d2340f8d122a66ccf58f2de80dd5807dc2de93641649332f52b0baf` |
| 原样厂商 BL31 FIP | `cd017a27ece0e3231db96bb6511c72c6efd88cc9566ce4ea155636c976c1c8ed` |

将设备占位符换成实际 SD 卡设备；本地控制链先冷启动记录结果：

```sh
sudo bash Share/flash.sh /dev/sdX Share/npu-native-20261007/boot0.bin Share/npu-native-20261007/fip-local-control.bin
```

然后换厂商 BL31，再断电冷启动并记录同一模型的结果：

```sh
sudo bash Share/flash.sh /dev/sdX Share/npu-native-20261007/boot0.bin Share/npu-native-20261007/fip-native-vendor.bin
```

两个 FIP 的 SCP、BL33 和 HW_CONFIG payload 逐字节一致，唯一不同 payload 是 BL31；厂商 monitor 与提取原件逐字节相同。boot0 verify/tests/ASan/UBSan、U-Boot ELF/DTB 验证、两个实际 FIP 的解析和 ABI 反汇编核对均通过。源码、产物及 manifest 在 `boot0-A7S/build/npu-native-20261007/`。备用包尚未板测，PSCI 重启/挂起与本地 SCP 的运行期兼容未验证。

若本地 BL31 失败、原样厂商 BL31 成功，才能进一步把原因约束到 BL31 初始化差异；若厂商链无法启动，则先分析其 UART 交接阶段，不把它当 NPU 推理失败。
