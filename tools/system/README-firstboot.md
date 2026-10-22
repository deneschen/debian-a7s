# A7S first boot

`a7s-firstboot` is an optional Python 3 standard-library service for **newly
flashed images**. With no configuration it runs the existing
`/usr/local/bin/a7s-expand-rootfs` once and leaves accounts, SSH policy, keys,
hostname and networking unchanged. The existing helper finds the mounted root
partition; this service never hard-codes an SD/eMMC disk number.

Do not enable or start this service when merely upgrading an already deployed
board. Enabling automatic partition changes on existing installations is a
separate operator decision. No hardware acceptance is implied by the host tests.

## Integration

The image builder should install these files, not execute the service:

| Source | Installed path | Mode |
| --- | --- | --- |
| `tools/system/a7s-firstboot` | `/usr/local/sbin/a7s-firstboot` | `0755` |
| `tools/system/a7s-firstboot.service` | `/usr/lib/systemd/system/a7s-firstboot.service` | `0644` |

For a fresh image, add
`/etc/systemd/system/multi-user.target.wants/a7s-firstboot.service` pointing to
`/usr/lib/systemd/system/a7s-firstboot.service`. Keep the existing expansion helper
installed. Do not include a previous board's `/var/lib/a7s-firstboot` state or
personal provisioning files in a release image.

The unit runs after local filesystems and before `network-pre.target`,
`networking.service`, `ssh.service` and the main/`@wlan0` wpa_supplicant units.
It has no `Requires=` relationship to login
services. Failure returns nonzero, leaves the failed phase unfinished, and does
not prevent serial login. SSH can wait for the ordered service, bounded by the
180-second unit timeout. An empty `/etc/a7s/firstboot.disabled` opts out without
changing the installed unit. This is not a replacement network manager.

## Optional provisioning

Put exactly one UTF-8 JSON object in either:

- `/etc/a7s/firstboot.json`
- `/extlinux/a7s-firstboot.json`

The file must be a regular, singly linked file owned by root, mode `0600` or
`0400`, at most 64 KiB. Symlink files and symlink parent directories are rejected.
Both locations must use a filesystem supporting those ownership/permission
checks; an arbitrary FAT volume is not suitable. If both files exist, neither is
selected. Invalid input is retained for correction, with no provisioning writes.

The smallest complete configuration is:

```json
{
  "version": 1,
  "hostname": "my-a7s"
}
```

All fields other than `version` are optional, but at least one feature field is
required. Unknown or duplicate JSON members are errors. Supported fields:

| Field | Accepted value and behavior |
| --- | --- |
| `hostname` | Single DNS-style label, 1-63 ASCII letters/digits/hyphens, no leading/trailing hyphen. Updates `/etc/hostname`, the `127.0.1.1` hosts entry and the running hostname. |
| `debian.authorized_keys` | Nonempty list of plain OpenSSH `ssh-ed25519` public-key lines. Strict base64 and Ed25519 wire-format checks; no incoming key options or certificates. Existing authorized_keys lines/options remain, with new identities merged once. `.ssh` becomes `0700`, keys `0600`, owned by the existing target `debian` account. |
| `debian.password_hash` | Complete crypt hash using SHA-256 (`$5$`), SHA-512 (`$6$`) or yescrypt (`$y$`). Plaintext, lock markers and incomplete hashes are rejected. Passed to `chpasswd --encrypted` via stdin, never argv. This changes only `debian`, not root. |
| `wifi.ssid` | UTF-8 string occupying 1-32 bytes. Serialized as hexadecimal, so quotes, slashes and escaped newlines cannot inject configuration. |
| `wifi.passphrase` | WPA/WPA2-PSK printable ASCII passphrase, 8-63 characters. Converted to a 256-bit PSK using the standard PBKDF2-HMAC-SHA1 derivation. |
| `wifi.psk` | Exactly 64 hexadecimal characters, instead of `passphrase`. The two credential forms are mutually exclusive. |

`debian` may contain either or both supported user fields. `wifi` must contain an
SSID and exactly one credential field. Explicit Wi-Fi provisioning replaces only
`/etc/wpa_supplicant/wpa_supplicant-wlan0.conf` (root-owned `0600`), using the
existing ifupdown/wpa_supplicant setup. This minimal interface does not add open
networks, hidden-network options, enterprise authentication or WPA3-SAE policy.
It does not restart a live network connection when invoked manually.

Configuration can be supplied after an initial no-config boot: expansion and
provisioning have separate completion flags. After provisioning has succeeded,
future invocations do not reapply it or consume newly placed files. Reconfiguration
of an already provisioned system is an explicit normal administration task, not
an automatic first-boot reset.

## State, retry and secrets

`/var/lib/a7s-firstboot/state.json` stores only a version, successful stage flags,
and (while input deletion is pending) a fixed source selector plus device/inode
identity. The directory is `0700`; state and lock files are `0600`. No hostname,
key, password hash, SSID, passphrase or PSK is copied into state or status output.
Concurrent runs use a nonblocking lock.

Expansion is marked successful only after the existing helper returns zero.
Provisioning input is fully validated before either phase runs. Configuration
application is idempotent but is not a cross-file transaction: a command failure
can leave a previously written hostname/key file in place. In that case the input
stays available and provisioning is not marked complete. Retry skips a successful
expansion phase. Once configuration application succeeds, a non-secret cleanup
phase is persisted before deleting the input; deletion failures retry cleanup
without reapplying the profile. A replaced input inode is not silently deleted.

Successful consumption unlinks the JSON and fsyncs the containing directory.
This is **not forensic secure erasure** of ext4 journal, flash remnants or backups.
Never ship an image that previously contained personal provisioning secrets.
The deployed Wi-Fi PSK and account password hash necessarily remain in their
normal protected system configuration files.

The service logs only fixed stage messages. Command stdout/stderr and parser
exception contents are not emitted. Public keys are checked for syntax and
encoding, not proof that the operator owns the corresponding private key.

## Host checks

```bash
rtk proxy python3 -B debian-a7s/tests/test-firstboot.py
rtk proxy python3 -B debian-a7s/tools/system/a7s-firstboot --root /path/to/rootfs --status
```

`--status` does not create state, lock files or directories. Alternate roots are
read-only from the CLI. Tests exercise the public `FirstBoot(root, runner,
trusted_uid, emit).run()`/`.status()` boundary with temporary directories and a
recording command runner. Only tests inject a nonzero trusted UID to model
root-owned inputs as an unprivileged host user. Production trusts UID 0 only.
The normal runner refuses alternate roots, and tests never invoke host
`chpasswd`, `hostname` or the expansion helper.

Before release, verify unit dependency ordering against the integrated rootfs,
then test a fresh SD and eMMC boot separately: correct root disk expanded, no
config preserves login/network, explicit config succeeds, JSON disappears, a
second boot does not reset changes, and failures remain retryable with serial
login available. Do not reset stage state on an existing board just to run these
acceptance checks.
