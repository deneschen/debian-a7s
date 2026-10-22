#!/usr/bin/env python3
"""Check the video PLL reference invariant, not hardware timing or stability.

These source constraints and host bit-expression tests deliberately cover only
the early FREF selection. Cold boot, PLL lock, pixel timing and display output
still need board validation.
"""

from pathlib import Path
import random
import re
import unittest


DRIVER = (Path(__file__).resolve().parents[2] / "linux-5.15.147-a7s/bsp/drivers/clk/"
          "sunxi-ng/ccu-sun60iw2.c")
SOURCE = DRIVER.read_text(encoding="utf-8")
FREF = "SUN60IW2_PLL_VIDEO_FREF_SEL_REFPLL"
REGISTERS = ["SUN60IW2_PLL_VIDEO%d_CTRL_REG" % index for index in range(3)]
ARRAY = "sun60iw2_video_pll_regs"


class VideoPllReferenceTests(unittest.TestCase):
    def reference_mask(self):
        match = re.search(r"^#define\s+" + FREF + r"\s+BIT\((\d+)\)\s*$", SOURCE, re.M)
        self.assertIsNotNone(match, "video PLL hardware reference must be selected explicitly")
        self.assertEqual(int(match[1]), 24)
        return 1 << int(match[1])

    def test_only_the_three_video_pll_registers_are_targeted(self):
        match = re.search(r"static const u32 " + ARRAY + r"\[\] = \{([^}]+)\};", SOURCE)
        self.assertIsNotNone(match, "normalization must have a bounded video-only register list")
        registers = re.findall(r"SUN60IW2_\w+_CTRL_REG", match[1])
        self.assertEqual(registers, REGISTERS)
        for name, offset in zip(registers, (0x0120, 0x0140, 0x0160)):
            definition = re.search(r"^#define\s+" + name + r"\s+(0x[\da-fA-F]+)\s*$", SOURCE, re.M)
            self.assertIsNotNone(definition)
            self.assertEqual(int(definition[1], 16), offset)

    def test_reference_selection_precedes_clock_provider_registration(self):
        self.reference_mask()
        start = SOURCE.index("static int sun60iw2_ccu_really_probe(")
        end = SOURCE.index("#if IS_ENABLED(CONFIG_AW_KERNEL_ORIGIN)", start)
        probe = SOURCE[start:end]
        loop = re.search(
            r"for \(i = 0; i < ARRAY_SIZE\(" + ARRAY + r"\); i\+\+\) \{\s*"
            r"val = readl\(reg \+ " + ARRAY + r"\[i\]\);\s*"
            r"if \(!\(val & " + FREF + r"\)\)\s*"
            r"writel\(val \| " + FREF + r",\s*reg \+ " + ARRAY + r"\[i\]\);\s*\}", probe)
        self.assertIsNotNone(loop, "use a read/OR/conditional-write; do not reset other PLL bits")
        self.assertLess(probe.index("of_iomap(node, 0)"), loop.start())
        self.assertLess(probe.index("return PTR_ERR(reg)"), loop.start())
        self.assertLess(loop.end(), probe.index("sunxi_ccu_probe(node, reg,"))

    def test_ccf_parent_model_remains_pll_ref(self):
        for index in range(3):
            self.assertRegex(SOURCE, r'CLK_HW_INIT\("pll-video' + str(index) + r'", "pll-ref",')

    def test_or_expression_preserves_every_other_bit_and_is_idempotent(self):
        mask = self.reference_mask()
        generator = random.Random(0xA733)
        values = [0, 0xffffffff, 0xfc724600, 0xfd724600, 0x40126200]
        values += [1 << bit for bit in range(32)]
        values += [0xffffffff ^ (1 << bit) for bit in range(32)]
        values += [generator.getrandbits(32) for _ in range(1024)]
        for value in values:
            with self.subTest(value=hex(value)):
                selected = value | mask
                self.assertEqual(selected & ~mask, value & ~mask)
                self.assertEqual(selected & mask, mask)
                self.assertEqual(selected | mask, selected)
        self.assertEqual(0xfc724600 | mask, 0xfd724600)

    def test_live_register_factor_model_reproduces_old_26_over_24_error(self):
        mask = self.reference_mask()
        ref_control = 0xf9675f00
        video_control = 0xfc724600
        dcxo = 26_000_000
        ref_n = ((ref_control >> 8) & 0xff) + 1
        ref_m = ((ref_control >> 16) & 0x7f) + 1
        ref_rate = dcxo * ref_n // ref_m
        self.assertEqual(ref_rate, 24_000_000)

        def pixel_rate(control):
            parent = ref_rate if control & mask else dcxo
            n = ((control >> 8) & 0xff) + 1
            p0 = ((control >> 20) & 7) + 1
            return parent * n / p0 / 2

        old_pixel = pixel_rate(video_control)
        selected_pixel = pixel_rate(video_control | mask)
        self.assertEqual(selected_pixel, 106_500_000)
        self.assertAlmostEqual(old_pixel / selected_pixel, 26 / 24)
        self.assertAlmostEqual(old_pixel / (1904 * 934), 64.8780658139)
        self.assertAlmostEqual(selected_pixel / (1904 * 934), 59.8874453667)
        self.assertEqual(round(old_pixel * 32768 / 270_000_000), 14002)
        self.assertEqual(round(selected_pixel * 32768 / 270_000_000), 12925)


if __name__ == "__main__":
    unittest.main()
