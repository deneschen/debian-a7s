#!/usr/bin/env python3
"""Check that recovered hardware errors cannot produce a clean test result."""
from pathlib import Path
import subprocess
import tempfile

script = Path(__file__).resolve().parents[1] / "tools/emmc-diagnostic/a7s-emmc-read-test"
subprocess.run(["bash", "-n", str(script)], check=True)
normal = "[1.0] mmc0: new HS400 MMC card at address 0001\n"
cases = [
    (normal, 0),
    (normal + "[812.775556] sunxi:sunxi_mmc_host-4022000.sdmmc:[ERR]: smc 0 p2 err, cmd 18, RD DCE !!\n"
     "[812.812980] 1,end\n1073741824 bytes copied, 103 MB/s\n", 1),
    (normal + "[1.1] sunxi:sunxi_mmc_host-4022000.sdmmc:[INFO]: retry:start\n", 1),
    (normal + "kern  :warn  : [1.1] mmc0: unrecognised card state\n", 1),
    (normal + "[1.1] EXT4-fs error (device mmcblk0p1): read failed\n", 1),
    (normal + "[1.1] blk_update_request: I/O error, dev mmcblk0, sector 1234\n", 1),
    (normal + "[1.1] WARNING: controller 4022000.sdmmc timed out\n", 1),
    (normal + "[1.1] sunxi:sunxi_mmc_host-4020000.sdmmc:[ERR]: SD error\n", 0),
    # Without board sysfs, the script cannot identify eMMC by its current
    # mmcblk index, so it conservatively rejects every MMC I/O error.
    (normal + "[1.1] blk_update_request: I/O error, dev mmcblk1, sector 1234\n", 1),
]
with tempfile.TemporaryDirectory(prefix="a7s-emmc-log-test-") as directory:
    log = Path(directory) / "kernel.log"
    for content, expected in cases:
        log.write_text(content)
        result = subprocess.run(["bash", str(script), "--check-log", str(log)],
                                capture_output=True, text=True)
        assert result.returncode == expected, (expected, result.returncode, result.stdout, result.stderr)
print("PASS: clean eMMC log accepted; CRC, retries, warnings and ext4 failures rejected.")
