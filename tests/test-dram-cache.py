#!/usr/bin/env python3
"""Exercise a7s-dram-cache without root, /dev/mem, or a block device.

The record layout here must stay in step with boot0-A7S/dram_cache_a733.h;
tests/test_dram_cache_a733.c checks the same offsets from the boot0 side.
"""

from contextlib import redirect_stderr, redirect_stdout
import io
from pathlib import Path
import runpy
import struct
import unittest
import zlib


SCRIPT = Path(__file__).resolve().parents[1] / "tools/system/a7s-dram-cache"
CACHE = runpy.run_path(str(SCRIPT), run_name="a7s_dram_cache_test")
Record = CACHE["Record"]
newest = CACHE["newest"]
plan = CACHE["plan"]
trained_words = CACHE["trained_words"]
parse_dram_para = CACHE["parse_dram_para"]
CACHE_LBA = CACHE["CACHE_LBA"]
SECTOR = CACHE["SECTOR"]

CHIPID_CRC = 0x89abcdef
BASE_CRC = 0x12345678
STATE_MAGIC = CACHE["STATE_MAGIC"]
STATES = CACHE["STATES"]


def make_record(sequence=1, flags=0, fail_count=0, trained=None):
    if trained is None:
        trained = [0x30303030 + index for index in range(20)]
    return Record(sequence, flags, fail_count, CHIPID_CRC, BASE_CRC, trained)


def trained_para(tpr1=0, tpr10=0, words=None):
    para = [0] * 96
    para[23] = tpr1
    para[27] = tpr10
    if words is None:
        words = [0x1000 + index for index in range(20)]
    para[32:52] = words
    return para


def build_fdt(para, node="/dram"):
    """A device tree with one node holding dram_para00..dram_paraNN."""
    strings = {}

    def string(name):
        if name not in strings:
            strings[name] = sum(len(known) + 1 for known in strings)
        return strings[name]

    body = struct.pack(">I", 1) + b"\0\0\0\0"          # root node
    body += struct.pack(">I", 1) + node.lstrip("/").encode() + b"\0"
    body += bytes(-len(body) % 4)
    for index, value in enumerate(para):
        name = "dram_para%02d" % index
        body += struct.pack(">III", 3, 4, string(name))
        body += struct.pack(">I", value)
    body += struct.pack(">II", 2, 2)                    # end node, end root
    body += struct.pack(">I", 9)
    string_block = b"".join(name.encode() + b"\0" for name in strings)
    off_struct = 40 + 16
    off_strings = off_struct + len(body)
    header = struct.pack(">10I", 0xD00DFEED, off_strings + len(string_block),
                         off_struct, off_strings, off_struct - 16, 17, 16, 0,
                         len(string_block), len(body))
    return header + bytes(16) + body + string_block


class FakeBoard:
    """A board whose registers, memory and boot medium live in dictionaries."""

    def __init__(self, registers, memory=None, sectors=None):
        self._registers = registers
        self.memory = memory or {}
        self.sectors = dict(sectors or {})
        self.writes = []

    def registers(self):
        return self._registers

    def read_phys(self, address, length):
        return self.memory[address][:length]

    def block_device(self, card):
        return "/dev/mmcblk%d" % card

    def read_sectors(self, device, lba, count):
        return b"".join(self.sectors.get(lba + index, bytes(SECTOR))
                        for index in range(count))

    def write_sectors(self, device, lba, data):
        self.writes.append((device, lba, data))
        for index in range(len(data) // SECTOR):
            self.sectors[lba + index] = data[index * SECTOR:(index + 1) * SECTOR]


def board(status, memory=None, sectors=None, chipid_crc=CHIPID_CRC,
          base_crc=BASE_CRC):
    # GPR1 carries the chip id CRC; GPR0 and GPR3 stay free for the boot chain.
    registers = [0, chipid_crc, 0, 0, base_crc, status, 0, 0]
    return FakeBoard(tuple(registers), memory, sectors)


def status_for(state, card=0):
    return STATE_MAGIC | card << 8 | state


class LayoutTests(unittest.TestCase):
    def test_offsets_match_boot0(self):
        packed = make_record().pack()
        self.assertEqual(len(packed), 512)
        self.assertEqual(packed[:8], b"A7SDRAMC")
        self.assertEqual(struct.unpack_from("<I", packed, 0x18)[0], CHIPID_CRC)
        self.assertEqual(struct.unpack_from("<I", packed, 0x28)[0], BASE_CRC)
        self.assertEqual(struct.unpack_from("<I", packed, 0x30)[0], 0x30303030)
        self.assertEqual(struct.unpack_from("<I", packed, 0x1FC)[0],
                         zlib.crc32(packed[:0x1FC]))

    def test_uses_only_the_free_rtc_registers(self):
        """GPR0/GPR3 hold boot-chain handoffs and GPR6/GPR7 are the kernel's."""
        used = (CACHE["GPR_CHIPID_CRC"], CACHE["GPR_BASE_CRC"],
                CACHE["GPR_STATE"])
        self.assertEqual(used, (1, 4, 5))

    def test_rejects_nonzero_reserved_words(self):
        packed = bytearray(make_record().pack())
        struct.pack_into("<I", packed, 0x1C, 1)
        struct.pack_into("<I", packed, 0x1FC, zlib.crc32(bytes(packed[:0x1FC])))
        self.assertIsNone(Record.parse(bytes(packed)))

    def test_round_trip(self):
        record = make_record(sequence=9, flags=1, fail_count=2)
        parsed = Record.parse(record.pack())
        self.assertEqual(parsed.sequence, 9)
        self.assertEqual(parsed.fail_count, 2)
        self.assertTrue(parsed.disabled)
        self.assertEqual(parsed.chipid_crc, CHIPID_CRC)
        self.assertEqual(parsed.trained, record.trained)

    def test_rejects_damage(self):
        packed = bytearray(make_record().pack())
        packed[0x30] ^= 1
        self.assertIsNone(Record.parse(bytes(packed)))
        self.assertIsNone(Record.parse(bytes(256)))
        self.assertIsNone(Record.parse(bytes(SECTOR)))

    def test_empty_slot_is_not_a_record(self):
        self.assertIsNone(Record.parse(bytes(SECTOR)))


class NewestTests(unittest.TestCase):
    def test_picks_the_higher_sequence(self):
        self.assertEqual(newest([make_record(7), make_record(8)]), 1)

    def test_ignores_a_torn_write(self):
        torn = bytearray(make_record(8).pack())
        torn[0x40] ^= 1
        self.assertEqual(newest([make_record(7), Record.parse(bytes(torn))]), 0)

    def test_handles_sequence_wrap(self):
        self.assertEqual(newest([make_record(0xFFFFFFFF), make_record(0)]), 1)

    def test_no_valid_slot(self):
        self.assertIsNone(newest([None, None]))


class PlanTests(unittest.TestCase):
    def test_first_boot_writes_slot_zero(self):
        message, target, record = plan(status_for(3), [None, None],
                                       trained_para(tpr10=0), CHIPID_CRC, BASE_CRC)
        self.assertIn("storing", message)
        self.assertEqual(target, 0)
        self.assertEqual(record.sequence, 1)
        self.assertEqual(record.fail_count, 0)
        self.assertEqual(record.trained, tuple(range(0x1000, 0x1014)))

    def test_second_boot_uses_the_other_slot(self):
        message, target, record = plan(status_for(3), [make_record(4), None],
                                       trained_para(), CHIPID_CRC, BASE_CRC)
        self.assertEqual(target, 1)
        self.assertEqual(record.sequence, 5)

    def test_hit_does_nothing(self):
        message, target, record = plan(status_for(2), [make_record(4), None],
                                       None, CHIPID_CRC, BASE_CRC)
        self.assertIsNone(record)
        self.assertIn("used the cached", message)

    def test_hit_clears_a_failure_count(self):
        message, target, record = plan(status_for(2),
                                       [make_record(4, fail_count=1), None],
                                       None, CHIPID_CRC, BASE_CRC)
        self.assertEqual(target, 1)
        self.assertEqual(record.fail_count, 0)
        self.assertEqual(record.sequence, 5)
        self.assertEqual(record.trained, make_record(4).trained)

    def test_fallback_counts_a_failure(self):
        message, target, record = plan(status_for(4),
                                       [make_record(4, fail_count=0), None],
                                       trained_para(), CHIPID_CRC, BASE_CRC)
        self.assertEqual(record.fail_count, 1)
        self.assertFalse(record.disabled)

    def test_two_fallbacks_disable_the_cache(self):
        message, target, record = plan(status_for(4),
                                       [make_record(4, fail_count=1), None],
                                       trained_para(), CHIPID_CRC, BASE_CRC)
        self.assertTrue(record.disabled)
        self.assertIn("disabling", message)

    def test_a_foreign_record_does_not_disable_this_board(self):
        foreign = Record(4, 1, 0, (9, 9, 9, 9), BASE_CRC, [0] * 20)
        message, target, record = plan(status_for(4), [foreign, None],
                                       trained_para(), CHIPID_CRC, BASE_CRC)
        self.assertFalse(record.disabled)
        self.assertEqual(record.fail_count, 1)
        self.assertEqual(target, 1)

    def test_disabled_record_stops_writing(self):
        message, target, record = plan(status_for(5),
                                       [make_record(4, flags=1), None],
                                       None, CHIPID_CRC, BASE_CRC)
        self.assertIsNone(record)
        self.assertIn("disabled", message)

    def test_disabled_boot0_state_stops_writing(self):
        message, target, record = plan(status_for(5), [None, None],
                                       trained_para(), CHIPID_CRC, BASE_CRC)
        self.assertIsNone(record)

    def test_a_reused_record_has_nothing_to_store(self):
        with self.assertRaises(CACHE["CacheError"]):
            plan(status_for(3), [None, None], trained_para(tpr1=0x80000000),
                 CHIPID_CRC, BASE_CRC)

    def test_an_unsaved_training_is_refused(self):
        with self.assertRaises(CACHE["CacheError"]):
            plan(status_for(3), [None, None], trained_para(tpr10=0x20000000),
                 CHIPID_CRC, BASE_CRC)

    def test_an_empty_training_is_refused(self):
        with self.assertRaises(CACHE["CacheError"]):
            trained_words(trained_para(words=[0] * 20))


class ParserTests(unittest.TestCase):
    def test_reads_all_96_parameters(self):
        para = list(range(96))
        self.assertEqual(parse_dram_para(build_fdt(para)), para)

    def test_rejects_a_missing_parameter(self):
        with self.assertRaises(CACHE["CacheError"]):
            parse_dram_para(build_fdt([1] * 95))

    def test_rejects_a_bad_magic(self):
        blob = bytearray(build_fdt([1] * 96))
        blob[0] = 0
        with self.assertRaises(CACHE["CacheError"]):
            parse_dram_para(bytes(blob))

    def test_ignores_other_nodes(self):
        blob = build_fdt([1] * 96, node="/other")
        with self.assertRaises(CACHE["CacheError"]):
            parse_dram_para(blob)


class CommandTests(unittest.TestCase):
    def invoke(self, command, fake):
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(out):
            code = CACHE["main"]([command], fake)
        return code, out.getvalue()

    def test_sync_stores_the_result_on_the_boot_medium(self):
        memory = {CACHE["HW_CONFIG"]: build_fdt(trained_para())}
        fake = board(status_for(3), memory)
        code, out = self.invoke("sync", fake)
        self.assertEqual(code, 0)
        self.assertIn("wrote /dev/mmcblk0 slot 0", out)
        self.assertEqual([lba for _, lba, _ in fake.writes], [CACHE_LBA])
        self.assertEqual(Record.parse(fake.sectors[CACHE_LBA]).chipid_crc,
                         CHIPID_CRC)

    def test_sync_is_quiet_after_a_hit(self):
        fake = board(status_for(2), sectors={CACHE_LBA: make_record(4).pack()})
        code, out = self.invoke("sync", fake)
        self.assertEqual(code, 0)
        self.assertEqual(fake.writes, [])
        self.assertIn("used the cached", out)

    def test_sync_without_a_boot0_report_does_nothing(self):
        fake = board(0x12345678)
        code, out = self.invoke("sync", fake)
        self.assertEqual(code, 0)
        self.assertEqual(fake.writes, [])
        self.assertIn("nothing to do", out)

    def test_status_lists_both_slots(self):
        fake = board(status_for(2, card=2),
                     sectors={CACHE_LBA + 1: make_record(4).pack()})
        code, out = self.invoke("status", fake)
        self.assertEqual(code, 0)
        self.assertIn("device: /dev/mmcblk2", out)
        self.assertIn("boot0 state: hit (card 2)", out)
        self.assertIn("slot 0: empty", out)
        self.assertIn("slot 1: seq 4", out)

    def test_clear_removes_both_slots(self):
        fake = board(status_for(2), sectors={CACHE_LBA: make_record(4).pack()})
        code, out = self.invoke("clear", fake)
        self.assertEqual(code, 0)
        self.assertEqual(fake.sectors[CACHE_LBA], bytes(SECTOR))
        self.assertEqual(fake.sectors[CACHE_LBA + 1], bytes(SECTOR))

    def test_disable_writes_a_disabled_record(self):
        fake = board(status_for(2))
        code, out = self.invoke("disable", fake)
        self.assertEqual(code, 0)
        self.assertTrue(Record.parse(fake.sectors[CACHE_LBA]).disabled)

    def test_sync_reports_a_short_write(self):
        class Broken(FakeBoard):
            def write_sectors(self, device, lba, data):
                pass

        fake = Broken((0, CHIPID_CRC, 0, 0, BASE_CRC, status_for(3), 0, 0),
                      {CACHE["HW_CONFIG"]: build_fdt(trained_para())})
        code, out = self.invoke("sync", fake)
        self.assertEqual(code, 1)
        self.assertIn("read-back", out)


if __name__ == "__main__":
    unittest.main()
