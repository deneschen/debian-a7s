A733 NPU (Vivante VIP9000 / VIPLite v2.0) userspace
===================================================

- Runtime libs: /usr/lib/a7s-npu/{libVIPhal.so,libNBGlinker.so}  (v2.0, matches kernel vipcore 2.0.3.0)
- Runner:       /usr/local/bin/vpm_run  (source: https://github.com/ZIFENG278/ai-sdk, examples/vpm_run)
- Samples:      /usr/share/a7s-npu/{network_binary.nb,input_0.dat,sample.txt}  (A733 / NPU v3 sample)

Quick test:
    sudo vpm_run -s /usr/share/a7s-npu/sample.txt -l 1
    # optional: -b 1 to skip saving output files, -l N loop count, -d device index

Custom models: convert ONNX/Keras/TF to .nb with the Acuity Toolkit docker image
(ubuntu-npu:v2.0.10.1) on an x86 PC, then run the .nb with vpm_run.
See https://docs.radxa.com/en/cubie/a7s/app-dev/npu-dev/ for details.
