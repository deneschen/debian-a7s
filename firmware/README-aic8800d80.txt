AIC8800D80 USB combo firmware for the Cubie A7S board.

Source: /tmp/kilo/radxa-a733.rootfs.tar.xz,
        aic8800-firmware 5.0+git20260123.5f7be68d-3,
        lib/firmware/aic8800_fw/USB/aic8800D80/

The board enumerates initially as USB VID:PID A69C:8D80. The matching
USB loader expects these files below /lib/firmware/aic8800D80/.
Do not substitute the SDIO, PCIe, D80N, or D80X2 firmware sets.
