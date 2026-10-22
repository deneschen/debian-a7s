#!/usr/bin/env python3
"""Run the real Trilinear DP timing writer against a register mock."""

from pathlib import Path
import re
import subprocess
import tempfile
import unittest


SOURCE = (Path(__file__).resolve().parents[2] / "linux-5.15.147-a7s" /
          "bsp/drivers/drm/sunxi_device/hardware/lowlevel_edp/"
          "trilinear_dp14/trilinear_dp14.c")


def function_body(source, name):
    match = re.search(r"s32\s+" + re.escape(name) + r"\s*\([^)]*\)\s*\{",
                      source, flags=re.S)
    if not match:
        raise AssertionError("function not found: " + name)
    stripped = re.sub(r'/\*.*?\*/|//[^\n]*|"(?:\\.|[^"\\])*"',
                      lambda token: " " * len(token[0]), source, flags=re.S)
    opening = source.index("{", match.start())
    depth = 1
    for index in range(opening + 1, len(stripped)):
        depth += (stripped[index] == "{") - (stripped[index] == "}")
        if depth == 0:
            return source[match.start():index + 1]
    raise AssertionError("unclosed function: " + name)


PREAMBLE = r"""
#include <assert.h>
#include <stdint.h>
#include <stdio.h>

typedef int32_t s32;
typedef uint32_t u32;

#define RET_OK 0
#define TR_SRC0_MAIN_STREAM_HTOTAL 0x820
#define TR_SRC0_MAIN_STREAM_VTOTAL 0x824
#define TR_SRC0_MAIN_STREAM_POLAR 0x828
#define TR_SRC0_MAIN_STREAM_HSW 0x82C
#define TR_SRC0_MAIN_STREAM_VSW 0x830
#define TR_SRC0_MAIN_STREAM_HRES 0x834
#define TR_SRC0_MAIN_STREAM_VRES 0x838
#define TR_SRC0_MAIN_STREAM_HSTART 0x83C
#define TR_SRC0_MAIN_STREAM_VSTART 0x840

struct sunxi_edp_hw_desc { u32 reg[0x1000 / 4]; };
struct disp_video_timings {
    u32 x_res, y_res;
    u32 hor_total_time, hor_back_porch, hor_sync_time, hor_sync_polarity;
    u32 ver_total_time, ver_back_porch, ver_sync_time, ver_sync_polarity;
};

static u32 TR_READ(struct sunxi_edp_hw_desc *edp_hw, u32 addr)
{
    return edp_hw->reg[addr / 4];
}

static void TR_WRITE(struct sunxi_edp_hw_desc *edp_hw, u32 addr, u32 value)
{
    edp_hw->reg[addr / 4] = value;
}

static void TR_SET_BITS(struct sunxi_edp_hw_desc *edp_hw, u32 addr,
                        u32 shift, u32 width, u32 value)
{
    u32 mask = ((1u << width) - 1u) << shift;

    TR_WRITE(edp_hw, addr, (TR_READ(edp_hw, addr) & ~mask) |
             ((value << shift) & mask));
}
"""


HARNESS = r"""
static void check(u32 initial, u32 hpos, u32 vpos, u32 expected)
{
    struct sunxi_edp_hw_desc hw = {{0}};
    struct disp_video_timings timing = {
        1440, 900, 1904, 232, 152, hpos, 934, 25, 6, vpos,
    };

    hw.reg[TR_SRC0_MAIN_STREAM_POLAR / 4] = initial;
    assert(trilinear_set_video_timings(&hw, &timing) == RET_OK);
    if (hw.reg[TR_SRC0_MAIN_STREAM_POLAR / 4] != expected) {
        fprintf(stderr, "initial=%#x h=%u v=%u got=%#x expected=%#x\n",
                initial, hpos, vpos,
                hw.reg[TR_SRC0_MAIN_STREAM_POLAR / 4], expected);
        assert(0);
    }
    assert(hw.reg[TR_SRC0_MAIN_STREAM_HSTART / 4] == 384);
    assert(hw.reg[TR_SRC0_MAIN_STREAM_VSTART / 4] == 31);
}

int main(void)
{
    /* The register is active-low: bit0=HSP, bit1=VSP; DRM flags are inverse. */
    check(0x0, 1, 1, 0x0);
    check(0x0, 0, 1, 0x1);
    check(0x0, 1, 0, 0x2);
    check(0x0, 0, 0, 0x3);
    check(0xfffffff0, 0, 1, 0xfffffff1);
    return 0;
}
"""


class DpMsaPolarityTest(unittest.TestCase):
    def test_drm_positive_sync_flags_are_encoded_as_active_low_bits(self):
        source = SOURCE.read_text()
        body = function_body(source, "trilinear_set_video_timings")
        with tempfile.TemporaryDirectory(prefix="a7s-dp-msa-") as temporary:
            source_file = Path(temporary) / "msa.c"
            binary = Path(temporary) / "msa"
            source_file.write_text(PREAMBLE + body + HARNESS)
            compiled = subprocess.run(
                ["gcc", "-std=c11", "-Wall", "-Wextra", "-Werror",
                 str(source_file), "-o", str(binary)],
                capture_output=True, text=True)
            self.assertEqual(compiled.returncode, 0, compiled.stderr)
            result = subprocess.run([str(binary)], capture_output=True,
                                    text=True)
            self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
