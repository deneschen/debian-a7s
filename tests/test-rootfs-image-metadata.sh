#!/bin/bash
set -euo pipefail

IMAGE=${1:-rootfs.ext4}

if [[ ! -f "$IMAGE" ]]; then
	echo "missing rootfs image: $IMAGE" >&2
	exit 1
fi

stat_field() {
	local path=$1
	local field=$2
	local output

	output=$(debugfs -R "stat $path" "$IMAGE" 2>&1)
	if grep -q "File not found" <<<"$output"; then
		echo "missing path in rootfs image: $path" >&2
		return 1
	fi

	case "$field" in
		mode)
			sed -n 's/.*Mode:[[:space:]]*\([0-7][0-7]*\).*/\1/p' <<<"$output" | head -n1
			;;
		uid)
			sed -n 's/.*User:[[:space:]]*\([0-9][0-9]*\).*/\1/p' <<<"$output" | head -n1
			;;
		gid)
			sed -n 's/.*Group:[[:space:]]*\([0-9][0-9]*\).*/\1/p' <<<"$output" | head -n1
			;;
		*)
			echo "unknown stat field: $field" >&2
			return 2
			;;
	esac
}

check_metadata() {
	local path=$1
	local expected_mode=$2
	local expected_uid=$3
	local expected_gid=$4
	local mode uid gid

	mode=$(stat_field "$path" mode)
	uid=$(stat_field "$path" uid)
	gid=$(stat_field "$path" gid)
	if [[ "$mode" != "$expected_mode" || "$uid" != "$expected_uid" || "$gid" != "$expected_gid" ]]; then
		echo "$path: expected mode=$expected_mode uid=$expected_uid gid=$expected_gid; got mode=$mode uid=$uid gid=$gid" >&2
		return 1
	fi
}

check_metadata /usr/bin/mount 04755 0 0
check_metadata /usr/bin/umount 04755 0 0
check_metadata /usr/bin/su 04755 0 0
check_metadata /usr/bin/sudo 04755 0 0
check_metadata /usr/bin/passwd 04755 0 0
check_metadata /usr/bin/chfn 04755 0 0
check_metadata /usr/bin/chsh 04755 0 0
check_metadata /usr/bin/gpasswd 04755 0 0
check_metadata /usr/bin/newgrp 04755 0 0
check_metadata /usr/lib/openssh/ssh-keysign 04755 0 0
check_metadata /etc/shadow 0640 0 42
check_metadata /tmp 01777 0 0
check_metadata /run/lock 0775 0 0
check_metadata /home/debian 0755 1000 1000
check_metadata /dev/hugepages 0755 0 0
check_metadata /dev/mqueue 0755 0 0
check_metadata /sys/kernel/debug 0755 0 0
check_metadata /sys/kernel/tracing 0755 0 0
check_metadata /sys/kernel/config 0755 0 0
check_metadata /etc/bluetooth 0555 0 0
check_metadata /etc/locale.conf 0644 0 0
check_metadata /etc/environment 0644 0 0

check_path() {
	local path=$1
	if grep -q "File not found" <<<"$(debugfs -R "stat $path" "$IMAGE" 2>&1)"; then
		echo "missing path in rootfs image: $path" >&2
		exit 1
	fi
}

check_path /var/lib/dpkg/info/libc6.list
check_path /var/log/journal
check_path /etc/systemd/system/timers.target.wants/fstrim.timer
check_path /etc/systemd/journald.conf.d/a7s.conf
check_path /etc/modprobe.d/a7s-aic8800.conf
check_path /etc/sysctl.d/50-a7s-ping.conf

for link in '/etc/default/locale:../locale.conf' \
	'/usr/lib/firmware/regulatory.db:regulatory.db-upstream' \
	'/usr/lib/firmware/regulatory.db.p7s:regulatory.db.p7s-upstream'; do
	if ! grep -Fq "Fast link dest: \"${link#*:}\"" <<<"$(debugfs -R "stat ${link%%:*}" "$IMAGE" 2>&1)"; then
		echo "${link%%:*} must link to ${link#*:}" >&2
		exit 1
	fi
done
check_path /var/lib/dpkg/info/libc6.control
check_path /lib/modules/5.15.147-21-a733/modules.dep
check_path /lib/modules/5.15.147-21-a733/modules.alias
check_path /lib/modules/5.15.147-21-a733/kernel/bsp/drivers/npu/aw_nna_vip/vip2/vipcore.ko.xz
check_path /lib/modules/5.15.147-21-a733/extra/pvrsrvkm.ko
check_path /lib/firmware/rgx.fw.36.56.104.183
check_path /lib/firmware/rgx.sh.36.56.104.183
check_path /opt/a7s-gpu/dri/pvr_dri.so
check_path /opt/a7s-gpu/lib/libEGL.so.1.0.0
check_metadata /opt/a7s-gpu/a7s-gpu-test 0755 0 0
check_path /usr/local/bin/a7s-gpu-test
check_path /etc/modules-load.d/a7s-gpu.conf
check_metadata /usr/local/bin/a7s-gpu-run 0755 0 0
check_metadata /opt/a7s-gpu/a7s-gpu-native-smoke 0755 0 0
check_path /usr/local/bin/a7s-gpu-native-smoke
check_metadata /opt/a7s-gpu/bin/kmscube 0755 0 0
check_path /usr/local/bin/kmscube
check_path /usr/share/doc/a7s-gpu/kmscube-COPYING
check_path /usr/share/doc/a7s-gpu/kmscube-manifest.json
check_path /opt/a7s-gpu/lib/libVK_IMG.so.1
check_path /opt/a7s-gpu/lib/libPVROCL.so.1
check_metadata /usr/share/vulkan/icd.d/img-bxm.json 0644 0 0
check_metadata /etc/OpenCL/vendors/pvr.icd 0644 0 0
check_path /usr/lib/aarch64-linux-gnu/libvulkan.so.1
check_path /usr/lib/aarch64-linux-gnu/libOpenCL.so.1
check_metadata /usr/bin/vulkaninfo 0755 0 0
check_metadata /usr/bin/clinfo 0755 0 0
vulkan_icd=$(debugfs -R "cat /usr/share/vulkan/icd.d/img-bxm.json" "$IMAGE" 2>/dev/null)
if ! grep -Fq '"/opt/a7s-gpu/lib/libVK_IMG.so.1"' <<<"$vulkan_icd" ||
   ! grep -Fq '"api_version"' <<<"$vulkan_icd"; then
	echo "Vulkan ICD json missing library_path or api_version" >&2
	exit 1
fi
if [[ "$(debugfs -R "cat /etc/OpenCL/vendors/pvr.icd" "$IMAGE" 2>/dev/null)" != \
	"/opt/a7s-gpu/lib/libPVROCL.so.1" ]]; then
	echo "OpenCL ICD vendor file must point at libPVROCL.so.1" >&2
	exit 1
fi
check_metadata /usr/local/bin/a7s-health 0755 0 0
check_metadata /usr/local/bin/a7s-verify 0755 0 0
check_metadata /usr/local/sbin/a7s-flash 0755 0 0
check_metadata /usr/local/sbin/a7s-health-history 0755 0 0
check_metadata /usr/local/sbin/a7s-backup 0755 0 0
check_metadata /usr/lib/systemd/system/a7s-health-history.service 0644 0 0
check_metadata /usr/lib/systemd/system/a7s-health-history.timer 0644 0 0
check_path /etc/systemd/system/timers.target.wants/a7s-health-history.timer
check_metadata /usr/local/bin/a7s-boot-splash 0755 0 0
check_metadata /usr/lib/systemd/system/a7s-boot-splash.service 0644 0 0
check_metadata /etc/udev/rules.d/90-a7s-boot-splash.rules 0644 0 0
check_metadata /usr/lib/systemd/system-shutdown/a7s-boot-splash-shutdown 0755 0 0
check_path /etc/systemd/system/multi-user.target.wants/a7s-boot-splash.service
check_path /etc/systemd/system/timers.target.wants/a7s-health-history.timer
check_path /usr/share/doc/a7s-experience/README-flash.md
check_path /usr/share/doc/a7s-experience/README-health-backup.md
check_path /usr/share/doc/a7s-experience/README-fan.md
check_metadata /usr/bin/aplay 0755 0 0
check_metadata /usr/bin/lsusb 0755 0 0
check_metadata /usr/bin/lspci 0755 0 0
check_metadata /usr/sbin/ethtool 0755 0 0
check_metadata /usr/local/bin/a7s-expand-rootfs 0755 0 0
check_metadata /usr/local/sbin/a7s-firstboot 0755 0 0
check_metadata /usr/lib/systemd/system/a7s-firstboot.service 0644 0 0
check_path /etc/systemd/system/multi-user.target.wants/a7s-firstboot.service
check_metadata /usr/local/sbin/a7s-fan 0755 0 0
check_metadata /usr/local/sbin/a7s-dram-cache 0755 0 0
check_metadata /usr/lib/systemd/system/a7s-dram-cache.service 0644 0 0
check_path /etc/systemd/system/multi-user.target.wants/a7s-dram-cache.service
check_metadata /etc/profile.d/a7s-health.sh 0644 0 0

splash_service=$(debugfs -R \
  'cat /usr/lib/systemd/system/a7s-boot-splash.service' "$IMAGE" 2>/dev/null)
for expected_line in \
  'DefaultDependencies=no' \
  'ExecStart=/usr/local/bin/a7s-boot-splash --watch'; do
  if ! grep -Fxq "$expected_line" <<<"$splash_service"; then
    echo "missing boot-splash service directive: $expected_line" >&2
    exit 1
  fi
done
if grep -Eq '^Before=.*(basic|multi-user)\.target' \
    <<<"$splash_service"; then
  echo 'boot-splash must not block a boot target' >&2
  exit 1
fi

splash_rules=$(debugfs -R \
  'cat /etc/udev/rules.d/90-a7s-boot-splash.rules' "$IMAGE" 2>/dev/null)
if ! grep -Fq 'KERNEL=="fb0"' <<<"$splash_rules" ||
    ! grep -Fq 'ENV{SYSTEMD_WANTS}+="a7s-boot-splash.service"' \
      <<<"$splash_rules"; then
  echo 'missing fb0 -> boot-splash udev trigger' >&2
  exit 1
fi

splash_link=$(debugfs -R \
  'stat /etc/systemd/system/multi-user.target.wants/a7s-boot-splash.service' \
  "$IMAGE" 2>&1)
if ! grep -Fq '/usr/lib/systemd/system/a7s-boot-splash.service' \
    <<<"$splash_link"; then
  echo 'display watcher is not enabled in the new image' >&2
  exit 1
fi

history_timer_link=$(debugfs -R \
  'stat /etc/systemd/system/timers.target.wants/a7s-health-history.timer' \
  "$IMAGE" 2>&1)
if ! grep -Fq '/usr/lib/systemd/system/a7s-health-history.timer' \
    <<<"$history_timer_link"; then
  echo 'health history timer is not enabled in the new image' >&2
  exit 1
fi

firstboot_link=$(debugfs -R \
    'stat /etc/systemd/system/multi-user.target.wants/a7s-firstboot.service' "$IMAGE" 2>&1)
if ! grep -Fq '/usr/lib/systemd/system/a7s-firstboot.service' <<<"$firstboot_link"; then
    echo 'first-boot service is not enabled in the new image' >&2
    exit 1
fi

dram_cache_link=$(debugfs -R \
    'stat /etc/systemd/system/multi-user.target.wants/a7s-dram-cache.service' "$IMAGE" 2>&1)
if ! grep -Fq '/usr/lib/systemd/system/a7s-dram-cache.service' <<<"$dram_cache_link"; then
    echo 'DRAM training cache service is not enabled in the new image' >&2
    exit 1
fi

# A staging tree reused after a boot must not silently skip a new board's setup
# or carry provisioning credentials into the published image.
for unexpected in /var/lib/a7s-firstboot/state.json /etc/a7s/firstboot.disabled \
    /etc/a7s/firstboot.json /extlinux/a7s-firstboot.json \
    /var/lib/a7s-health/history.jsonl /var/lib/a7s-health/.lock; do
    if ! grep -q 'File not found' <<<"$(debugfs -R "stat $unexpected" "$IMAGE" 2>&1)"; then
        echo "unexpected first-boot state or provisioning input in release image: $unexpected" >&2
        exit 1
    fi
done

mtab_stat=$(debugfs -R 'stat /etc/mtab' "$IMAGE" 2>&1)
if ! grep -Fq 'Fast link dest: "/proc/mounts"' <<<"$mtab_stat"; then
	echo "/etc/mtab is not a symlink to /proc/mounts" >&2
	exit 1
fi

root_password=$(debugfs -R 'cat /etc/shadow' "$IMAGE" 2>/dev/null |
	awk -F: '$1 == "root" { print $2 }')
if [[ $root_password != \$* ]]; then
	echo "root account has no usable password hash" >&2
	exit 1
fi

# pam_unix reads /etc/shadow only when the passwd field is "x".
unshadowed=$(debugfs -R 'cat /etc/passwd' "$IMAGE" 2>/dev/null |
	awk -F: '$2 != "x" { print $1 }')
if [[ -n $unshadowed ]]; then
	echo "passwd entries not pointing at /etc/shadow:" $unshadowed >&2
	exit 1
fi

etc_group=$(debugfs -R 'cat /etc/group' "$IMAGE" 2>/dev/null)
for expected_group in 'video:*:44:debian' 'render:x:106:debian' \
	'audio:*:29:debian' 'adm:*:4:debian'; do
	if ! grep -Fxq "$expected_group" <<<"$etc_group"; then
		echo "missing group membership in image: $expected_group" >&2
		exit 1
	fi
done

# Without pam_systemd, logins get no logind session, XDG_RUNTIME_DIR or user
# manager.
if ! grep -Eq '^session[[:space:]]+optional[[:space:]]+pam_systemd\.so' \
	<<<"$(debugfs -R 'cat /etc/pam.d/common-session' "$IMAGE" 2>/dev/null)"; then
	echo 'pam_systemd is not in /etc/pam.d/common-session' >&2
	exit 1
fi
check_path /usr/lib/aarch64-linux-gnu/security/pam_systemd.so

alsa_rules=$(debugfs -R 'cat /etc/udev/rules.d/90-alsa-restore.rules' "$IMAGE" 2>/dev/null)
if ! grep -Fxq 'LABEL="alsa_restore_std"' <<<"$alsa_rules" ||
	[[ $(grep -c '^LABEL="alsa_restore_go"$' <<<"$alsa_rules") != 1 ]]; then
	echo 'missing fixed ALSA restore udev rule override' >&2
	exit 1
fi

ssh_host_keys_dropin=$(debugfs -R \
	'cat /etc/systemd/system/ssh.service.d/host-keys.conf' "$IMAGE" 2>/dev/null)
for expected_line in \
	'ExecStartPre=' \
	'ExecStartPre=/usr/bin/ssh-keygen -A' \
	'ExecStartPre=/usr/sbin/sshd -t'; do
	if ! grep -Fxq "$expected_line" <<<"$ssh_host_keys_dropin"; then
		echo "missing SSH host-key setup directive: $expected_line" >&2
		exit 1
	fi
done

# A hung system must reset itself instead of waiting for someone to pull the
# power.  sunxi-wdt accepts at most 16 s, so the runtime value has to be set
# here; systemd's compiled-in default leaves the watchdog disarmed.
watchdog_conf=$(debugfs -R \
	'cat /etc/systemd/system.conf.d/10-a7s-watchdog.conf' "$IMAGE" 2>/dev/null)
for expected_line in 'RuntimeWatchdogSec=15s' 'RebootWatchdogSec=0'; do
	if ! grep -Fxq "$expected_line" <<<"$watchdog_conf"; then
		echo "missing watchdog directive in image: $expected_line" >&2
		exit 1
	fi
done

# dhclient times its lease on the wall clock.  The board has no battery RTC, so
# the NTP step after boot looks like an expired lease and dhclient drops the
# address and DISCOVERs a new one, cutting every open connection.  dhcpcd uses
# the monotonic clock.
dpkg_status=$(debugfs -R 'cat /var/lib/dpkg/status' "$IMAGE" 2>/dev/null)
if grep -Fxq 'Package: isc-dhcp-client' <<<"$dpkg_status"; then
	echo 'isc-dhcp-client is installed; ifupdown would prefer dhclient' >&2
	exit 1
fi
check_path /usr/sbin/dhcpcd
if ! grep -Eq '^dhcpcd:x:[0-9]+:65534:' \
	<<<"$(debugfs -R 'cat /etc/passwd' "$IMAGE" 2>/dev/null)"; then
	echo 'missing dhcpcd privilege-separation user' >&2
	exit 1
fi
dhcpcd_conf=$(debugfs -R 'cat /etc/dhcpcd.conf' "$IMAGE" 2>/dev/null)
for expected_line in 'clientid' 'background' 'ipv4only' 'noarp'; do
	if ! grep -Fxq "$expected_line" <<<"$dhcpcd_conf"; then
		echo "dhcpcd.conf lacks the dhclient-equivalent option: $expected_line" >&2
		exit 1
	fi
done

# timesyncd's first attempt runs before Wi-Fi has a route; without a retry on
# the lease it backs off ~30 s with the clock still at 1970.
if ! grep -Fq 'try-restart --no-block systemd-timesyncd.service' \
	<<<"$(debugfs -R 'cat /etc/dhcpcd.exit-hook' "$IMAGE" 2>/dev/null)"; then
	echo 'dhcpcd exit hook does not retry NTP when a lease is bound' >&2
	exit 1
fi

echo "rootfs image metadata checks passed: $IMAGE"
