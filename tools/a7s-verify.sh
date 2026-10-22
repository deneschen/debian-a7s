#!/bin/bash
# Closed-loop acceptance check for an A7S image update.
#
# Run on the board as root:  sudo bash a7s-verify.sh [--baseline DIR] [--quick]
#
# It writes raw evidence to $OUT and prints one "PASS/FAIL/INFO <name> <detail>"
# line per requirement, so the release note can quote the summary verbatim.
# --baseline DIR points at a previous run (or a7s-audit.sh output) and makes
# the dmesg error/warning diff and the regulator diff meaningful.
# Exit 0 means no checks failed, not that INFO/untested functions passed.
# Exit 1 means a failed check; exit 2 means invalid invocation.
set -u
export LC_ALL=C
umask 077

usage() {
  echo "usage: $0 [--baseline DIR] [--out DIR] [--quick] [--ping-target HOST]"
}

BASELINE=
QUICK=0
PING_TARGET=
OUT=${OUT:-/home/debian/a7s-verify-$(date +%Y%m%d-%H%M%S)}
while [[ $# -gt 0 ]]; do
  case "$1" in
    --baseline|--out|--ping-target)
      [[ $# -ge 2 && -n "$2" && "$2" != --* ]] || {
        echo "$1 requires a value" >&2; usage >&2; exit 2;
      }
      case "$1" in
        --baseline) BASELINE=$2 ;;
        --out) OUT=$2 ;;
        --ping-target) PING_TARGET=$2 ;;
      esac
      shift 2 ;;
    --quick) QUICK=1; shift ;;
    --help|-h) usage; exit 0 ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done
if [[ "$PING_TARGET" == -* || "$PING_TARGET" =~ [[:space:]] ]]; then
  echo "invalid ping target" >&2; exit 2
fi
if [[ -n "$BASELINE" ]]; then
  BASELINE=$(cd -- "$BASELINE" && pwd -P) || exit 2
fi

[[ $EUID -eq 0 ]] || { echo "run as root" >&2; exit 2; }
mkdir -p -- "$OUT" || exit 1
OUT=$(cd -- "$OUT" && pwd -P) || exit 1
[[ "$BASELINE" != "$OUT" ]] || { echo "baseline and output must differ" >&2; exit 2; }
cd -- "$OUT" || exit 1
RESULTS="$OUT/summary.txt"
: >"$RESULTS" || exit 1

record() { # record <status> <name> <detail>
  printf '%-4s %-28s %s\n' "$1" "$2" "$3" | tee -a "$RESULTS" || exit 1
}
run() { # run <file> <cmd...>
  local f=$1 rc; shift
  {
    printf '### command:'; printf ' %q' "$@"; printf '\n'
    "$@"; rc=$?
    echo "### rc=$rc"
    return "$rc"
  } >"$f" 2>&1
}

# ---------------------------------------------------------------- boot state
run cmdline.txt cat /proc/cmdline
run uname.txt uname -a
run mounts.txt cat /proc/mounts
run lsmod.txt lsmod
run failed.txt systemctl --failed --no-pager --plain --no-legend
failed_rc=$?
run dmesg-boot.txt dmesg

case "$(readlink /lib 2>/dev/null)" in
  usr/lib) record PASS lib_symlink "/lib -> usr/lib" ;;
  *)       record FAIL lib_symlink "/lib is '$(readlink /lib 2>/dev/null)' (want usr/lib)" ;;
esac
if [[ -e /usr/lib/ld-linux-aarch64.so.1 ]]; then
  record PASS dynamic_loader "present"
else
  record FAIL dynamic_loader "missing"
fi
if [[ -s /usr/lib/modules/"$(uname -r)"/modules.dep ]]; then
  record PASS modules_dep "modules.dep present for $(uname -r)"
else
  record FAIL modules_dep "missing for $(uname -r)"
fi
# boot0 skips the Pstate 0 DRAM training when it can reuse the stored result.
# MISS is correct on the first boot after flashing, so this stays INFO: it
# records what boot0 reported and what the service last stored.
if command -v a7s-dram-cache >/dev/null 2>&1 &&
   run dram-cache.txt a7s-dram-cache status; then
  state=$(sed -n 's/^boot0 state: \([A-Za-z]*\).*/\1/p' dram-cache.txt)
  slots=$(sed -n 's/^slot .*/&/p' dram-cache.txt | paste -sd';')
  record INFO dram_cache "boot0 state ${state:-unknown}; ${slots:-no slots}"
else
  record INFO dram_cache "a7s-dram-cache unavailable; see dram-cache.txt"
fi

failed_n=$(awk '!/^###/ && NF { n++ } END { print n+0 }' failed.txt)
if [[ $failed_rc -ne 0 ]]; then
  record FAIL systemd_failed "systemctl rc=$failed_rc; see failed.txt"
elif [[ $failed_n -eq 0 ]]; then
  record PASS systemd_failed "none"
else
  record FAIL systemd_failed "$failed_n failed units"
fi

# ------------------------------------------------------------------- accelerators
if [[ $QUICK -eq 0 ]]; then
  if run npu.txt timeout -k 5 40 vpm_run -s /usr/share/a7s-npu/sample.txt -l 1; then
    record PASS npu "vpm_run rc=0 $(grep -oiE '[0-9]+ ?(us|µs)' npu.txt | tail -1)"
  else
    record FAIL npu "see npu.txt"
  fi
  if command -v a7s-gpu-native-smoke >/dev/null 2>&1; then
    # The PowerVR runtime is private; a7s-gpu-run sets up its loader paths.
    if run gpu.txt timeout -k 5 40 a7s-gpu-run -- a7s-gpu-native-smoke; then
      record PASS gpu "smoke test rc=0"
    else
      record FAIL gpu "see gpu.txt"
    fi
  else
    record FAIL gpu "a7s-gpu-native-smoke not installed"
  fi
else
  record INFO npu "not run (--quick)"
  record INFO gpu "not run (--quick)"
fi

# ---------------------------------------------------------------------- display
kms_input_pid=
cleanup_kms_input() {
  if [[ -n "$kms_input_pid" ]]; then
    kill "$kms_input_pid" 2>/dev/null || true
    wait "$kms_input_pid" 2>/dev/null || true
    kms_input_pid=
  fi
}
trap cleanup_kms_input EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
if [[ -e /dev/dri/card0 ]]; then
  record PASS drm_card0 "present"
  connected=0
  : >display.txt
  for status in /sys/class/drm/card0-*/status; do
    [[ -r "$status" ]] || continue
    state=$(cat "$status")
    printf '%s %s\n' "$status" "$state" >>display.txt
    [[ "$state" != connected ]] || connected=$((connected+1))
  done
  if [[ $QUICK -ne 0 ]]; then
    record INFO kmscube "not run (--quick)"
  elif [[ $connected -eq 0 ]]; then
    record INFO kmscube "not run: no connected card0 connector; see display.txt"
  elif ! command -v kmscube >/dev/null 2>&1; then
    record FAIL kmscube "kmscube not installed"
  else
    # kmscube treats even stdin EOF as user input. Keep a silent pipe open for
    # SSH/non-TTY runs, then stop the writer without waiting out its timeout.
    exec {kms_input_fd}< <(sleep 50)
    kms_input_pid=$!
    run kmscube.txt timeout -k 5 40 a7s-gpu-run --backend gbm -- \
      kmscube -D /dev/dri/card0 -c 600 <&"$kms_input_fd"
    kms_rc=$?
    exec {kms_input_fd}<&-
    cleanup_kms_input
    fps=$(grep -aoE '([0-9]+([.][0-9]+)? fps|fps [0-9]+([.][0-9]+)?)' kmscube.txt | tail -1)
    if [[ $kms_rc -eq 0 ]] && awk '($1=="fps" ? $2 : $1)+0 > 0 { ok=1 } END { exit !ok }' <<<"$fps" &&
        ! grep -qi 'user interrupted' kmscube.txt; then
      record PASS kmscube "rc=0 $fps; visible output needs human confirmation"
    else
      record FAIL kmscube "rc=$kms_rc; incomplete render test, see kmscube.txt"
    fi
  fi
else
  record FAIL drm_card0 "device node missing; this does not mean a disconnected monitor"
  record INFO kmscube "not run: no DRM device"
fi

# ------------------------------------------------------------------ connectivity
if [[ -e /sys/class/net/wlan0 ]]; then
  run wifi-addr.txt ip -4 addr show dev wlan0
  wifi_addr_rc=$?
  if command -v iw >/dev/null 2>&1; then
    run wifi-link.txt iw dev wlan0 link
  fi
  run wifi-route.txt ip -4 route show default dev wlan0
  wifi_route_rc=$?
  target=$PING_TARGET
  if [[ -z "$target" ]]; then
    target=$(awk '$1=="default" { for (i=2;i<NF;i++) if ($i=="via") { print $(i+1); exit } }' wifi-route.txt)
  fi
  if [[ $wifi_addr_rc -ne 0 || $wifi_route_rc -ne 0 ]]; then
    record FAIL wifi "unable to inspect wlan0 address/route; see wifi-*.txt"
  elif [[ -z "$target" ]]; then
    record INFO wifi "reachability not tested: no wlan0 gateway; use --ping-target HOST"
  elif run wifi.txt ping -I wlan0 -c 2 -W 2 "$target"; then
    record PASS wifi "ICMP reply from $target via wlan0; throughput/Internet not tested"
  else
    record FAIL wifi "no ICMP reply from $target via wlan0; see wifi.txt"
  fi
else
  record FAIL wifi "wlan0 missing"
fi
if [[ -e /sys/class/bluetooth/hci0 ]]; then
  record PASS bluetooth_presence "hci0 present"
else
  record FAIL bluetooth_presence "hci0 missing"
fi
record INFO bluetooth_function "pairing, transfer and audio not tested"

# ----------------------------------------------------------------------- audio
if run audio.txt cat /proc/asound/cards && grep -qE '^[[:space:]]*[0-9]+ \[' audio.txt; then
  record PASS audio_presence "ALSA cards present"
else
  record FAIL audio_presence "no ALSA card or unreadable inventory"
fi
record INFO audio_playback "playback, capture and audible output not tested"

# ---------------------------------------------------------------- cpu / thermal
run cpufreq.txt sh -c 'for p in /sys/devices/system/cpu/cpufreq/policy*; do
  [ -d "$p" ] || continue
  echo "$(basename "$p") cpus=$(cat "$p/related_cpus") gov=$(cat "$p/scaling_governor") max=$(cat "$p/cpuinfo_max_freq")";
done'
run thermal.txt sh -c 'for z in /sys/class/thermal/thermal_zone*; do
  [ -d "$z" ] || continue
  echo "$(basename "$z") type=$(cat "$z/type") temp=$(cat "$z/temp") policy=$(cat "$z/policy" 2>/dev/null)";
done'
run thermal-cooling.txt sh -c 'for c in /sys/class/thermal/cooling_device*; do
  echo "$(basename $c) type=$(cat $c/type) cur=$(cat $c/cur_state) max=$(cat $c/max_state)";
done'
run cpuidle.txt sh -c 'echo driver=$(cat /sys/devices/system/cpu/cpuidle/current_driver 2>/dev/null);
cat /sys/devices/system/cpu/cpu0/cpuidle/state*/name 2>/dev/null'
if awk '$1 ~ /^policy[0-9]+$/ {
    n++; max="";
    for (i=2;i<=NF;i++) if ($i ~ /^max=/) { split($i,a,"="); max=a[2] }
    if ($1=="policy0" && max==1794000) little=1;
    else if ($1=="policy6" && max==1976000) big=1;
    else bad=1;
  } END { exit (bad || n!=2 || !little || !big) }' cpufreq.txt; then
  record PASS cpufreq_ceiling "cpuinfo ceilings 1794/1976 MHz; sustained frequency not tested"
else
  record FAIL cpufreq_ceiling "unexpected cpuinfo_max_freq"
fi
if awk '$1 ~ /^thermal_zone[0-9]+$/ {
    n++; good=0;
    for (i=2;i<=NF;i++) if ($i=="policy=step_wise") good=1;
    if (!good) bad=1;
  } END { exit (n==0 || bad) }' thermal.txt; then
  record PASS thermal_policy "step_wise on every zone"
else
  record FAIL thermal_policy "unexpected governor, see thermal.txt"
fi

# --------------------------------------------------------------------- storage
run storage.txt sh -c 'lsblk -o NAME,SIZE,FSTYPE,MOUNTPOINT,PARTUUID,MODEL
for d in /sys/class/mmc_host/mmc*; do
  for c in "$d"/mmc*:*; do
    [ -e "$c" ] || continue
    echo "$c name=$(cat "$c/name") type=$(cat "$c/type") speed=$(cat "$c/speed" 2>/dev/null) \
bits=$(cat "$c/bus_width" 2>/dev/null) clk=$(cat "$c/clock" 2>/dev/null)"
  done
done
for q in /sys/block/mmcblk*/queue; do
  [ -d "$q" ] || continue
  echo "$q sched=$(cat "$q/scheduler")"
done
tune2fs -l "$(findmnt -no SOURCE /)"'
storage_rc=$?
if [[ $storage_rc -eq 0 ]] && grep -qE '^Filesystem state:[[:space:]]*clean[[:space:]]*$' storage.txt; then
  record PASS rootfs_clean "ext4 superblock state clean; not an offline fsck or I/O stress test"
else
  record FAIL rootfs_clean "not clean or unreadable (rc=$storage_rc); see storage.txt"
fi

# ---------------------------------------------------------------- power rails
run regulators.txt sh -c 'for r in /sys/class/regulator/regulator.*; do
  printf "%s %-22s %s\n" "$(basename $r)" "$(cat $r/name)" "$(cat $r/state 2>/dev/null)";
done'
if [[ -n "$BASELINE" && -f "$BASELINE/regulators.txt" ]]; then
  if diff -u "$BASELINE/regulators.txt" regulators.txt >regulators.diff 2>&1; then
    record PASS regulators_vs_baseline "identical to $BASELINE"
  else
    record INFO regulators_vs_baseline "changed, see regulators.diff"
  fi
fi

# ---------------------------------------------------------------- idle thermal
if [[ $QUICK -eq 0 ]]; then
  sleep 60
  run idle-thermal.txt sh -c 'for z in /sys/class/thermal/thermal_zone*; do
    echo "$(cat $z/type) $(cat $z/temp)";
  done'
  record INFO idle_thermal "$(grep -v '^###' idle-thermal.txt | tr '\n' ' ')"
fi

# ------------------------------------------------------------- final kernel log
# Capture after the probes so new accelerator/display/storage errors are included.
if run dmesg.txt dmesg; then
  # A bare "timeout" would also match the watchdog's normal startup banner.
  STORAGE_RE='mmc[0-9]*: (error|timeout)|sdmmc.*(timeout|err)|ext4-fs error|I/O error|cmd [0-9]+.*(CRC|SBE|DCE)|blk_update_request|(sdmmc|mmc|mmcblk).*(timeout|timed out)|(timeout|timed out).*(sdmmc|mmc|mmcblk)'
  if grep -qiE "$STORAGE_RE" dmesg.txt; then
    grep -iE "$STORAGE_RE" dmesg.txt >storage-errors.txt
    record FAIL storage_errors "$(wc -l <storage-errors.txt) hits, see storage-errors.txt"
  else
    record PASS storage_errors "no MMC/ext4/I-O errors in available dmesg; not an I/O test"
  fi
else
  record FAIL storage_errors "dmesg unavailable; see dmesg.txt"
fi
for severity in errors warnings; do
  if [[ "$severity" == errors ]]; then
    levels=emerg,alert,crit,err; log=dmesg-err.txt
  else
    levels=warn; log=dmesg-warn.txt
  fi
  if ! dmesg --level="$levels" >"$log" 2>&1; then
    record FAIL "dmesg_$severity" "dmesg unavailable; see $log"
  elif [[ -s "$log" ]]; then
    record FAIL "dmesg_$severity" "$(wc -l <"$log") lines; see $log"
  else
    record PASS "dmesg_$severity" "0 lines in available kernel log"
  fi
done
if [[ -n "$BASELINE" && -f "$BASELINE/dmesg-err.txt" ]]; then
  if diff -u "$BASELINE/dmesg-err.txt" dmesg-err.txt >dmesg-err.diff 2>&1; then
    record INFO dmesg_errors_vs_baseline "identical to $BASELINE; equality alone is not health"
  else
    record INFO dmesg_errors_vs_baseline "changed, see dmesg-err.diff"
  fi
fi

echo
echo "== summary =="
cat "$RESULTS"
echo "== raw evidence in $OUT =="
fail_count=$(grep -c '^FAIL' "$RESULTS")
echo "FAIL lines: $fail_count"
echo "INFO lines remain unverified; exit 0 does not certify every hardware function."
[[ $fail_count -eq 0 ]]
