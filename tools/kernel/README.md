# sunxi-autogen.h 构建输入

`sunxi-autogen.h` 是内核 BSP 的生成头文件。它在
`linux-5.15.147-a7s/bsp/.gitignore` 中被忽略，干净工作区不会自带该文件。

本仓库保存受控模板 `sunxi-autogen.h`。内容取自原工作区同版本文件，
SHA-256 为：

```text
63cbbc63f513a7cd1c89cde862d98601b8305a1823cc31e4ef66e357cc7731b7
```

`tools/install-kernel.sh` 每次构建会：

1. 把模板复制到临时 include 目录。
2. 通过 `KCFLAGS=-I<临时目录>` 让内核编译使用该副本。
3. 如果内核树已有 `bsp/include/sunxi-autogen.h`，比较 SHA-256。
   不一致时直接失败，不静默复用未知旧头文件。
4. 缺少 `include/generated/autoconf.h` 或 `include/config/auto.conf`
   时执行 `olddefconfig`；生成后仍缺失则失败。
5. 构建期间 `.config`、`autoconf.h` 或 `auto.conf` 变化时失败。
6. 把模板路径、模板哈希、生成头哈希、已有头状态，以及 `.config`、
   `autoconf.h`、`auto.conf` 哈希写入内核清单。

需要更换 BSP 版本时，显式更新本模板，或通过
`A7S_SUNXI_AUTOGEN_TEMPLATE` 指定新的受控模板。不要直接依赖内核树里
来源不明的忽略文件。
