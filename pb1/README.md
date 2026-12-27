# Vatilon PB1 (Asecam) — IF56N / FH8856 V100 / GC4653

https://www.vatilon.com/productinfo/1634907.html

https://www.aliexpress.com/item/1005006826206612.html

Stock access: `telnet <ip> 2360` → `root` / `ipc@hs66` (the password depends on the firmware version, see
OpenIPC/firmware#1610 and the OpenIPC wiki `install-fullhan.md`).

## What is in this folder

| File | What it is |
| --- | --- |
| [`OPENIPC_PORT.md`](OPENIPC_PORT.md) | Board facts for OpenIPC: partitions, GPIO, day/night, majestic notes, MAC, **network flashing via the vendor U-Boot `bootupdate`** |
| [`flash_openipc_pb1.py`](flash_openipc_pb1.py) | **Network (UART-free) migration stock → OpenIPC**, run from a PC. Dry run by default; `--execute` flashes, verifies by read-back before the reboot, and can roll back |
| [`fw_setenv_livetest.py`](fw_setenv_livetest.py) | Live test that the OpenIPC `fw_setenv` can write the vendor U-Boot env (scratch variable only) |
| [`retrofit_bootcmd.sh`](retrofit_bootcmd.sh) | For a camera **already on OpenIPC**: makes `bootcmd` start with `bootupdate; sleep 3;` (network + UART recovery) and checks the factory product info |
| [`daynight_probe.sh`](daynight_probe.sh) | Read-only probe of GPIO/ADC sense lines (run lens covered / uncovered and compare) |
| [`MAC.md`](MAC.md) | Where the MAC lives and how to keep it (same DHCP IP) across the flash |
| [`../tools/fh_bootupdate.py`](../tools/fh_bootupdate.py) | PC side of the vendor U-Boot network flasher (`bootupdate`, UDP 10088) |
| `mtd_complete/`, `fillesystem/`, `PB1-1.8.89-20220801.zip`, `PB1-V2+SPEC.pdf` | Stock flash dump (2024), extracted filesystems, vendor update package, spec sheet |

Camera-specific backups (full flash dumps, env/partition backups) are **not** published: they
contain each camera's own configuration and factory data.

## Quick start (stock PB1 → OpenIPC, no UART)

> **Layout:** OpenIPC switched the FH8856V100 to the **split NOR layout** on 2026-12-17 — one
> `firmware.bin` at 0x50000, `mtdparts=…,-(firmware)`, no `factory` partition. Only this layout can
> `sysupgrade`. The old **fixed-slot** layout (build ≤ 12-16, separate kernel/rootfs + `factory`
> partition) is refused by the current `sysupgrade`; a camera already on it is moved with
> `tools/fh_bootupdate.py migrate-pb1` (see [`OPENIPC_PORT.md`](OPENIPC_PORT.md)). The worklog further
> down records the original fixed-slot install as history.

1. Get `openipc.fh8856v100-nor-lite-split.tgz` (OpenIPC/firmware release `latest`). Into one folder
   (`--openipc-dir`), put `firmware.bin.fh8856v100` (the image), plus the three flashing tools from the
   rootfs squashfs: **`bin/busybox` saved as `flashcp`**, `usr/sbin/fw_printenv` and `lib/libc.so` (the
   musl loader). In the rootfs, `usr/sbin/flashcp` is only a symlink to busybox; extracted on Windows it
   becomes an empty file. Busybox picks the applet from the file name. Install `ncat` (Nmap) on the PC.
   The layout (also in the script header):
   ```
   <dir>/
     firmware.bin.fh8856v100      <- from the split tgz (the uImage + squashfs image @0x50000)
     flashcp                      <- rootfs bin/busybox, renamed
     fw_printenv                  <- rootfs usr/sbin/fw_printenv
     libc.so                      <- rootfs lib/libc.so
     fw_env.config                (written by the script)
   ```
   On Windows (`tar` is built in, 7-Zip reads squashfs). The three tools come from the rootfs squashfs:
   extract `rootfs.squashfs.fh8856v100` if the tgz ships it, otherwise carve the squashfs out of
   `firmware.bin.fh8856v100` (it starts at the `hsqs` magic after the uImage):
   ```powershell
   tar -xzf openipc.fh8856v100-nor-lite-split.tgz -C <dir>
   & "C:\Program Files\7-Zip\7z.exe" e <dir>\rootfs.squashfs.fh8856v100 -o<dir> bin/busybox usr/sbin/fw_printenv lib/libc.so
   Rename-Item <dir>\busybox flashcp
   ```
   On Linux: `unsquashfs` the rootfs and copy the same three files, renaming `bin/busybox` to
   `flashcp`.
2. Dry run (writes nothing; makes a verified 8 MB backup and stages the image):
   ```powershell
   py -3 pb1\flash_openipc_pb1.py --ip <camera-ip> --openipc-dir <dir> --backup-dir <backup-dir>
   ```
3. Live flash: add `--execute` (interactive) or `--execute --auto`. **Keep the backup**: it is the
   only copy of the camera's factory block, MAC included. (The split variant of the telnet script is
   verified offline but not yet re-run on hardware — treat the first unit as sacrificial.)

The script keeps the vendor U-Boot and writes
`bootcmd=bootupdate; sleep 3; sf probe 0; …` with `mtdparts=spi_flash:256k(boot),64k(env),-(firmware)`:
- `bootupdate` gives UART-free recovery through `tools/fh_bootupdate.py` — but only until the first
  boot's `rootfs_data` overwrites the factory block; after that it returns at once;
- `sleep 3` lets Ctrl-C over UART reach the `U-Boot>` prompt.

Because `rootfs_data` now runs to the end of the flash, the **first boot overwrites the factory block**.
The script copies the vendor MAC into env `ethaddr` so the camera keeps its address afterwards.

**Telnet password unknown (newer stock firmware)?** Install over the network with the vendor U-Boot's
`bootupdate` instead: `tools/fh_bootupdate.py build-pb1 --firmware …` + `flash`. See
[`OPENIPC_PORT.md`](OPENIPC_PORT.md) → "Install over stock without a telnet login".

---

# Install worklog (first network flash of a PB1, 2026-11 / 2026-12)

The history of how the UART-free path was found, reviewed and proven on one PB1. The numbers and
fixes below are why the script looks the way it does.

### 1. Device identification (verified live)

| Item | Value | Source |
|---|---|---|
| Product | **IF56N** | `/usr/app/product` (`ota_url=/fh8856/IF56N/IF56N.bin`) |
| Board | **Vatilon / Asecam PB1** | matches the stock dump in `mtd_complete/` |
| SoC | **FH8852** silicon, **ARM1176 / ARMv6KZ** + VFPv2 | `/proc/cpuinfo` (CPU part 0xb76) |
| Kernel | **Linux 3.0.8** (gcc 5.5.0, 2022-07-26) | `/proc/version` |
| Sensor | **GC4653** (mipi) | `/usr/app/sensor/gc4653_mipi_*.hex` |
| Flash | **8 MB SPI NOR**, 6 partitions | `/proc/mtd` |
| Vendor modules | vmm, isp, enc, hevc, jpeg, vpu, media_process, rtvbus, vbus_ac, bgm | `lsmod` |

**Match vs the reference PB1 dump (`mtd_complete/`): mtd0/mtd1/mtd2 BYTE-IDENTICAL** → same firmware.
Matches the OpenIPC target **"install-fullhan / PB1 / FH8856 V100 / GC4653 / 8 MB NOR"** (same kernel 3.0.8).

> Note: `Hardware: FH8852` is the actual silicon (ARMv6KZ = ARM1176), marketed as fh8856/IF56N.
> It is NOT the FH8852**V201** from pavliha's repo (that is Cortex-A7 / ARMv7 — a different, newer chip).

### 2. Flash layout (`/proc/mtd`, erasesize 0x1000)

| mtd | offset | size | name | note |
|---|---|---|---|---|
| mtd0 | 0x000000 | 320K (0x50000) | uboot | U-Boot + **env at 0x40000** |
| mtd1 | 0x050000 | 2560K (0x280000) | kernel | uImage |
| mtd2 | 0x2D0000 | 4096K (0x400000) | appfs | squashfs ro → `/usr/app` (`root=/dev/mtdblock2`) |
| mtd3 | 0x6D0000 | 832K (0xD0000) | custom | jffs2 rw → `/tmp/etc/custom` |
| mtd4 | 0x7A0000 | 320K (0x50000) | config | jffs2 rw → `/tmp/etc/config` |
| mtd5 | 0x7F0000 | 64K (0x10000) | data | |

**Active U-Boot env (read from mtd0):**
- `bootargs=mem=36M console=ttyS0,115200 root=/dev/mtdblock2 rootfstype=squashfs mtdparts=spi_flash:320K(uboot),2560K(kernel),4096K(appfs),832K(custom),320K(config),64K(data)`
- `bootcmd=bootupdate;sf probe 0;sf read 0xa1000000 0x50000 0x280000;bootm 0xa1000000`
- `ipaddr=10.81.81.81  serverip=10.81.0.1  bootdelay=1  baudrate=115200  ethaddr=10:20:30:40:50:60`

**U-Boot env block — exactly determined (CRC verified on the backup):**
- device `/dev/mtd0`, **offset `0x40000`**, **size `0x10000` (64K)**, **non-redundant** (1 copy, no flags byte)
- header = 4B CRC32 (little-endian, zlib) at 0x40000, data from 0x40004; stored CRC `0xF6BC0C1C` = match for size 0x10000
- → `fw_env.config`:  `/dev/mtd0  0x40000  0x10000  0x1000`

### 3. Flash backup (read-only, verified) — kept privately (camera-specific)

Method: `busybox inetd` on the camera (port 29000) → `ncat` pull to the PC. Only reads `/dev/mtd*`, **nothing was written to flash**; `/tmp/d.sh`, `/tmp/i.conf` and inetd were **cleaned up** after the pull.

Integrity: **2 independent 8 MB dumps = byte-identical** (same SHA-256). Partitions sliced locally, verified against the manifest.

| File | SHA-256 |
|---|---|
| `flash_8M.bin` (8,388,608 B) | `048b9fe4fbb2df17e4f5af584be7cf51f5ff8bf50cb00cca5e1c46542cd30b69` |
| `mtd0_uboot.bin` | `54c805ca685edd6810cae5497454345bf2a9aff40fb59b6aa3e75155a3bd9fe0` |
| `mtd1_kernel.bin` | `98748ff07cf46cd3b288ebf0ee7ab86f3c143dfdb62aef3b69b7628ef76539db` |
| `mtd2_appfs.bin` | `e318df1b3dfec8e19c1160ee4d56fd5acd6e9de6961bbca1293fbc6fbfc14cf4` |
| `mtd3_custom.bin` | `8b3e5a2fc6416b10c5e44359c184fa65fd411929661a514d2cc316e56fbb7e6f` |
| `mtd4_config.bin` | `91e4536bc1c34ad3a536e416f144951b3f707db19316025d4bc8abb106a4653b` |
| `mtd5_data.bin` | `8a710a04cfae1175827efdbb53560708faa36d3a04d99cc4b85a45a3db7130a5` |

### 4. OpenIPC firmware — downloaded, verified (`--openipc-dir`)

Source: **GitHub OpenIPC/firmware, release `latest`**
`https://github.com/OpenIPC/firmware/releases/download/latest/openipc.fh8856v100-nor-lite.tgz`
(+ `u-boot-fh8856v100-nor.bin`). NOR "lite" variant only.

| File | size | MD5 (verified against .md5sum in the tgz) | vs partition |
|---|---|---|---|
| `uImage.fh8856v100` | 1,750,744 B (1.67 MB) | `f9e297f02319ebaaf171612bfd825557` | OK ≤ 2560K kernel |
| `rootfs.squashfs.fh8856v100` | 4,636,672 B (4.42 MB) | `f16ecb5f992bb45b29c02217d7595525` | > 4096K vendor appfs |
| `u-boot-fh8856v100-nor.bin` | 244,480 B | — | (U-Boot replacement, optional) |

**Consequence:** the OpenIPC rootfs (4.42 MB) does not fit in the vendor appfs (4 MB) → the vendor layout cannot be kept → **`mtdparts` + `root=` in the U-Boot env must change**. OpenIPC expects: `root=/dev/mtdblock3`, `mtdparts=…256k(boot),64k(env),2048k(kernel),5120k(rootfs),-(rootfs_data)`, rootfs at 0x250000.

### 5. Bypassing UART via an uploaded fw_setenv — CONFIRMED working

The OpenIPC rootfs (`rootfs.squashfs.fh8856v100`) contains in `/usr/sbin/`:
- **`fw_setenv` → symlink to `fw_printenv`** (one binary, 30,428 B, behaviour per argv[0])
- plus: `flashcp`, `flash_eraseall`, `flash_unlock`, `nandwrite`, `nanddump`

Properties of `fw_printenv`/`fw_setenv`:
- **Tag_CPU_arch: v6KZ** (ARM1176JZF) = **exactly this camera's CPU** → will run
- NEEDED: only `libc.so` (musl); interpreter `/lib/ld-musl-arm.so.1` (→ `libc.so`, 620,240 B)
- musl is self-contained → it can run even on the vendor rootfs (different libc) via an **explicit loader**:
  `/tmp/libc.so /tmp/fw_printenv -c /tmp/fw_env.config`

**Recipe (read-only check + live change), during the flash session:**
1. Upload to `/tmp`: `fw_printenv` (= fw_setenv), `libc.so` (musl loader), `fw_env.config` (`/dev/mtd0 0x40000 0x10000 0x1000`); `mkdir -p /var/lock`.
2. **Read-only test:** `/tmp/libc.so /tmp/fw_printenv -c /tmp/fw_env.config` → prints the current bootargs/bootcmd (confirms the right offset + that the binary runs). Writes nothing.
3. **Live change (flash time):** `/tmp/libc.so /tmp/fw_setenv -c /tmp/fw_env.config bootargs '…OpenIPC…'` etc.

#### VERIFIED LIVE on 10.0.1.49 (2026-11-28) — read-only, no writes

- Upload to the camera done via **`inetd` receive + `ncat --send-only` from the PC** (the PC initiates the connection; bypasses the blocked inbound UDP/firewall — the TFTP server on the PC never received the RRQ). Uploaded: `libc.so` (620,240 B), `fw_printenv` (30,428 B), `fw_env.config` — sizes on the camera match.
- Ran: `/tmp/libc.so /tmp/fw_printenv -c /tmp/fw_env.config` (after `mkdir -p /var/lock`).
- **Result: the binary runs on the vendor system and correctly read the whole U-Boot env from flash** — matching the backup (bootargs, bootcmd, product=IF56N, ethaddr) + additionally `phymode=RMII`, `stdin/out/err=serial`, `ethact=FH EMAC`.
- → **Our `fw_env.config` is correct and `fw_setenv` would write the env too. The UART-free bypass is proven.**
- Cleanup: `/tmp` files removed, `inetd` stopped, **nothing was written to flash**.

> **Binary-free alternative:** we can build the env block offline (we know offset/size/CRC) and write it with `flash_erase` (already on the camera) + `dd`. But fw_setenv is more convenient (incremental, computes the CRC).

**The only remaining persistent risk:** without a serial console there is no recovery if the new env/kernel/rootfs doesn't come up → **first unit on a sacrificial camera**, change env+kernel+rootfs in one session (env-only = unbootable state).

### 6. Communication history / approach

- Initial question: can firmware be flashed over the network without opening the camera and without UART? (replace the Chinese backdoor FW with OpenIPC)
- Clarified: the user's camera = Fullhan **FH8856V200 / PB1/PB4** (not the FH8852V201 from pavliha's repo — that was only the source of a complete analysis + the SuperUser password algorithm).
- Analysis of issue **OpenIPC/firmware#1610**: telnet root exists, yet people flashed via UART. Reason (wiki `install-fullhan.md`): the OEM only accepts signed images → installing OpenIPC changes the U-Boot env (bootargs/mtdparts) at the U-Boot prompt. A root shell gives Linux, not a U-Boot prompt.
- This camera (10.0.1.49): verified as PB1/IF56N, full backup done, OpenIPC image downloaded, **fw_setenv bypass confirmed feasible** (see §5).

### 7. Flash script — `flash_openipc_pb1.py`

A ready orchestration script (PC-side, Python), **parameterized by IP**. **Default = DRY RUN**
(recon + backup + build slices + read-only tool test, **no writes**). Live flash with `--execute`.

```
# DRY RUN (writes nothing):
python flash_openipc_pb1.py --ip <IP> --openipc-dir ./openipc --backup-dir ./bk_<IP>
# LIVE flash:
python flash_openipc_pb1.py --ip <IP> --openipc-dir ./openipc --backup-dir ./bk_<IP> --execute
```

**What the script does:** telnet login → verify PB1/IF56N → full backup (2x match) → build a tiled
8 MB image (vendor U-Boot from mtd0 + uImage@0x50000 + rootfs@0x250000) → upload
`flashcp`+`libc.so`+`fw_printenv`(+symlink `fw_setenv`) into /tmp → read-only env test →
remember the **original bootargs/bootcmd for rollback**. **(with --execute):** `flashcp -v`
mtd1–mtd4 (mtd3/mtd4 = rootfs tail + erased `rootfs_data`), `fw_setenv` the new bootargs+bootcmd.
**mtd5** (stock `data` = the factory block, kept as-is since 2026-12-03) is identical to the
backup, so it is **not written at all** (skipped since 2026-12-07, so the factory data is never erased).

**Then BEFORE rebooting it pulls the whole flash back to the PC and VERIFIES** (U-Boot code
preserved, env CRC OK + contains the new bootargs/bootcmd, kernel and rootfs byte-identical,
rootfs_data erased). Only then does it **ask interactively:** `[r]eboot into OpenIPC` /
`roll[b]ack to original` / `[n] leave`. If verification FAILS it offers rollback automatically
(the camera is still running vendor Linux — the reboot is the only point of no return, so a
network rollback is possible up until then).

**Rollback** = `flashcp` the original mtd1–mtd4 from the backup (any partition that was not changed,
i.e. mtd5, is skipped) + `fw_setenv` back to the original bootargs/bootcmd + verify → optionally
reboot into the vendor FW.

**Tools in `openipc/`** (extracted from the OpenIPC rootfs, all ARMv6KZ+musl): `flashcp` (= the
rootfs's `bin/busybox`; `usr/sbin/flashcp` is a symlink to it),
`fw_printenv`, `libc.so` (loader), `uImage.fh8856v100`, `rootfs.squashfs.fh8856v100`.

**Literal env written to the camera (vendor U-Boot has no OpenIPC variables):**
- `bootargs=mem=29M console=ttyS0,115200 panic=20 root=/dev/mtdblock3 rootfstype=squashfs init=/init mtdparts=spi_flash:256k(boot),64k(env),2048k(kernel),5120k(rootfs),-(rootfs_data)`
- `bootcmd=sleep 3; sf probe 0; sf read 0xA1000000 0x50000 0x200000; bootm 0xA1000000` (the leading `sleep 3` is the UART recovery pause — see §7i)
- (values = OpenIPC defaults from `u-boot-fh8856v100-nor.bin`: osmem=29M, kernaddr=0x50000, rootaddr=0x250000, rootsize=0x500000; uImage Load/Entry=0xA0008000)

#### Status and risks
- The script is **syntax-checked and the tiled-image + read-back verify logic is verified
  locally**. The end of the path (that vendor U-Boot boots the OpenIPC uImage) is the same as the
  proven UART method from the wiki, only the write goes via Linux `flashcp` instead of U-Boot
  `sf write`.
- **A network rollback is possible up until the reboot** (vendor Linux still running). The
  read-back verify before the reboot catches a bad write and offers a return to the original.
- **Without UART there is no recovery once it has rebooted into a non-working system.** Residual
  risk: "the bytes match, but OpenIPC doesn't boot on this HW" — the first (sacrificial) unit
  verifies that. mtd0 (U-Boot) is not overwritten → the riskiest write is avoided.
- OpenIPC U-Boot (`u-boot-fh8856v100-nor.bin`) is deliberately NOT flashed (its failsafe
  network-recovery would help, but writing the bootloader is the riskiest). An optional extension
  once the basic path is proven.

### 7b. Script validation (code review, 2026-11-29) — 3 findings fixed

A static review + checking the actual `flashcp` messages (`strings` on the binary) revealed:

1. **[SERIOUS] The verify check was a no-op.** `flashcp -v` prints `"Verifying kb"` as a normal
   PROGRESS message (always, even on success) and on error `"verification mismatch at 0x…"` —
   both contain the substring `"verif"`. The script only checked `"verif" in out`, which was
   **practically always true regardless of the outcome** — a real mismatch would pass undetected
   (it would be caught by the final `verify_readback`, but the per-partition check was
   useless/misleading).
   **Fix:** check the real exit code (`; echo FLASHCP_RC=$?`) + explicitly look for
   `"mismatch"/"fail"/"error"` in the text.
2. **[SERIOUS] An error mid-flash = crash with no rollback offer.** An exception from
   `do_flash`/`set_env`/`verify_readback` (e.g. `dump_flash` failing on an inconsistency during
   read-back) fell through `try/finally` into a script crash — the camera was left in an unknown
   state WITHOUT a rollback offer, even though it had not rebooted and rollback was still possible.
   **Fix:** the whole live write is wrapped in `try/except` which, on ANY exception, offers
   rollback just like a failed `verify_readback`.
3. **[MEDIUM] Silent truncated upload.** None of the functions checked that the file was uploaded
   to the camera in full (`ncat` timeout/race → `flashcp` would get truncated data).
   **Fix:** `flashcp_part` and `upload_tools` now compare `wc -c` on the camera with the local
   size BEFORE calling flashcp/chmod and fail immediately on a mismatch (without writing to flash).
4. **[LOW] A fixed 240 s timeout for all partitions** — appfs (mtd2, 4 MB) on
   ARM1176 @ ~600 BogoMIPS can be on the edge. Fix: timeout scaled by partition size.

**What the review confirmed as CORRECT (not a bug):**
- The "tiled" slicing along vendor mtd boundaries is mathematically correct, because mtd0–mtd5
  are contiguous in flash with no gaps (verified from `/proc/mtd`) — even though the OpenIPC rootfs
  (0x250000–0x750000) crosses the vendor boundaries mtd1/mtd2/mtd3, the joined slices after writing
  yield a byte-identical result to one contiguous write.
- The offset/size/CRC format of the U-Boot env (0x40000/0x10000/non-redundant) — verified live in
  the previous session (fw_printenv read the env successfully).
- mtd0 (U-Boot) is never edited by the flash write, only the env sub-region via fw_setenv.
- Rollback uses the original backups (not the derived slices) — correct.

**What the review COULD NOT verify statically — ADDED by a live test (see §7c):**
- ~~The `fw_setenv` write path was never tested live~~ → **VERIFIED LIVE, it works.**
- The real `flashcp` exit code on mismatch still didn't need testing (the live flash hadn't run
  yet) — remains an open item for the first flash on a sacrificial camera.

### 7c. LIVE TEST of the `fw_setenv` write — PASSED (10.0.1.49, 2026-11-29)

A new script **`fw_setenv_livetest.py`** (reusing functions from `flash_openipc_pb1.py`) tests on
the real camera **only a harmless scratch variable** (never bootargs/bootcmd):

```
python fw_setenv_livetest.py --ip <camera-ip> --openipc-dir ./openipc
```

**Procedure:** backup mtd0 → upload tools → `fw_setenv zz_livetest=hello_…` →
readback → CRC + U-Boot code check → `fw_setenv zz_livetest` (unset) →
readback → final mtd0 backup → cleanup.

**Result: ALL 15 checks OK:**
- `fw_setenv` SET and UNSET → exit code 0
- the new variable appeared in env after SET, disappeared after UNSET
- **`bootargs` and `bootcmd` stayed unchanged the whole time** (SET and UNSET)
- env CRC valid after every step (SET, UNSET, final)
- **U-Boot code (0x0–0x40000) unchanged** throughout
- `mtd0` is NOT 100% byte-identical to the original (40 bytes differ out of 65536 in the env
  region) — expected and harmless: when writing, fw_setenv typically changes the order/padding of
  env entries, not just the target variable; **the content is verified identical** via `fw_printenv`
  (bootargs/bootcmd/other keys match).
- Camera cleaned up after the test (`cleanup_tmp`), telnet session closed.

→ **This resolves the last major unknown from the code review: the write path works on this
specific HW.** Only the live flash itself (kernel/rootfs) remains for the first verification on a
sacrificial camera.

(The script crashing on the very last line during the first run was cosmetic — the Windows cp1250
console could not render the emoji in the print message; all checks ran and the camera was cleaned
up BEFORE that error. Fixed by forcing UTF-8 stdout.)

### 7d. Independent review (Opus, 2026-11-29) — 3 CRITICAL findings fixed

An adversarial review ("how would I brick the camera with this?") + live read-only probes of the
running system revealed that the script **did not account for the running vendor system during the
flash at all**:

1. **[BRICK] Reboot mid-flash.** `/usr/app/run.sh` (PID 574) is the supervisor:
   it runs `/tmp/ipcam` and after it exits runs **`reboot`**. Erasing mtd2 (appfs) kills ipcam →
   run.sh reboots the camera **mid-write** = brick.
   **Fix:** `quiesce()` uses the vendor safeguard — `run.sh` has
   `if [ -f /tmp/upgrade.flag ]; then exit; fi` before `reboot`. So the script does
   `touch /tmp/upgrade.flag` → run.sh exits after ipcam dies, no reboot.
2. **[BRICK] HW watchdog.** `ipcam` (PID 682) holds `/dev/watchdog` (fd 26) and feeds it.
   After killing it the watchdog stops being fed → **HW watchdog reboots (~30 s)** mid-write of
   the 4 MB. **Fix:** `start_watchdog_feeder()` — after killing ipcam the script feeds the
   watchdog itself (originally `echo 1 > /dev/watchdog` every 3 s in a subshell — later proven
   wrong, see §7e).
3. **[FAILS] Dependency on `/usr/app/bin/flash_erase`.** `do_flash` erased mtd4/mtd5 with this
   tool — but `/usr/app` is on mtd2, which was just overwritten → the tool is gone.
   **Fix:** flashcp ALL of mtd1–mtd5 from the tiled slices (mtd3/4/5 are 0xFF →
   flashcp erases and VERIFIES them); no dependency on /usr/app. flash_erase removed entirely.

**Verified live (read-only, without disturbing the production camera):**
- `/` is **`rootfs` in RAM** → `/bin/sh`, busybox, `rm/wc/ps/kill/cat/inetd` survive erasing
  mtd2 (the only /usr/app dependency = flash_erase, removed).
- PID detection (`ps|grep|awk`) returns correctly: ipcam=682, thttpd=780, run.sh=574.
- The watchdog feeder syntax works on busybox ash.
- **The feeder subshell SURVIVES the telnet session closing** (reparented to init) — a safety
  plus: if the script dies / the network drops, the camera does NOT reboot into a half-written
  state, it just waits stopped (you can reconnect and finish/rollback).
  The feeder can only be killed via its PID (killing `sleep` just respawns it) → the PID is stored
  in `/tmp/wd.pid`.

**Own bugs fixed during the review:**
- `quiesced=True` was set only after the whole `do_flash` → on a flashcp failure mid-way the
  handler would wrongly conclude "flash didn't start". Fixed: `quiesce()` is split out, the flag is
  set right after it.
- The "feeder running" check via `ps | grep /dev/watchdog` would not work (the redirect isn't in
  `ps`). Fixed to a PID check.
- The warning "closing the script = instant brick" was inaccurate (the feeder survives) → clarified.

**Flow model after the fixes (every path ends in a known state):**
- quiesce fails before killing ipcam → camera untouched, done.
- exception after quiesce → auto-rollback to vendor + reboot.
- verify FAILED → offer rollback+reboot; if declined, NOT rebooting (safe limbo).
- verify OK → choose reboot into OpenIPC / rollback to vendor.

**Still unverified (only on a sacrificial camera):** the actual watchdog takeover after ipcam
dies, that `upgrade.flag` really prevents the reboot, that flashcp succeeds into the mounted mtd2,
and that OpenIPC boots. Recommendation: DRY RUN, then `--execute` on a sacrificial unit with UART
prepared as a recovery.

### 7e. LIVE watchdog testing (2026-11-29) — the original quiesce was WRONG, fixed and VERIFIED

On request to test `upgrade.flag` live (without a flash, with permission to reboot the camera) I
ran a series of tests which revealed that **the quiesce from §7d would brick the camera** — and
found and VERIFIED live the correct solution. (The camera recovered on its own by reboot after
every test.)

**What the tests showed (step by step):**
1. `touch /tmp/upgrade.flag` + `kill -9 ipcam` → **the camera REBOOTED anyway ~7 s** (uptime
   2006454→129 s). So upgrade.flag did NOT prevent the reboot — the reboot isn't done by run.sh.
2. Kill ipcam + system_wapper + run.sh at once → **still reboots ~1–2 s**. So neither run.sh nor
   system_wapper does the reboot → **it's the HW watchdog** (`/dev/watchdog`, held by `ipcam`
   fd 26).
3. Streaming test: after killing ipcam, `/dev/watchdog` is **BUSY for ~4–5 s** (ipcam process
   teardown), then free; `echo 1 > /dev/watchdog` does **NOT feed the watchdog** (the writes
   succeeded but it rebooted at ~7 s anyway). → the FH driver wants **ioctl(WDIOC_KEEPALIVE)**,
   not a write.
4. **SIGTERM** instead of -9: ipcam runs a graceful shutdown ~15 s (and FEEDS the watchdog), then
   exits cleanly; reboot ~2 s after its exit. Key: a clean exit = fast fd release (not a teardown).
5. **SOLUTION (verified):** OpenIPC `/tmp/flashcp` is a busybox multicall and contains the applet
   **`watchdog`** (ioctl keepalive + SETTIMEOUT). Symlink `/tmp/watchdog`→`/tmp/flashcp`,
   run in a tight retry loop `( while true; do /tmp/libc.so /tmp/watchdog -F -T 60 -t 2
   /dev/watchdog && break; usleep 200000; done )`. After `kill -TERM ipcam` the applet grabbed the
   fd at the moment of release (~T=16 s), set a 60 s timeout, feeds every 2 s →
   **the camera survived 45 s+ (far past the reboot window). PROVEN.**

**Script fixes (quiesce):**
- `kill -9` → **`kill -TERM`** (graceful; clean fd release), + wait up to 25 s for ipcam to exit.
- `echo > /dev/watchdog` feeder → **OpenIPC `watchdog` applet** (ioctl) in a retry loop,
  started BEFORE the kill, grabs the fd right after release.
- **Takeover verification**: after ipcam exits, quiesce checks that the applet `/tmp/watchdog -F`
  is running; if not → ABORT (the flash doesn't start, the camera reboots into the vendor).
- `upgrade.flag` kept (prevents the run.sh reboot loop, independent of the HW watchdog).
- Confirmed live: the applet feeder **survives the telnet session closing** (held the camera ~96 s
  after closing) → safe limbo if the script dies.

**Still NOT verified (only on a sacrificial camera):** that flashcp succeeds into mtd2 while the
system is (gracefully) stopped, and that OpenIPC boots. But **the biggest blocker (watchdog) is
solved and verified.**

### 7f. End-to-end verification of the script WITHOUT flash/env (2026-11-29) — ALL PASSED

Ran the whole script (real functions) up to the write phase, on the live camera 10.0.1.49:
recon → backup(2x) → build slices → upload tools → **quiesce** → test uploading all
slices into /tmp → reboot. Only `flashcp` (flash write) and `fw_setenv` (env) were skipped.

**Memory — the main question — ANSWERED: it fits comfortably.**
- Total Linux RAM **32 MB**, ~12 MB free (with ipcam), ~14 MB after quiesce.
- **tmpfs `/tmp` = 16 MB** (16152 kB), ~10–11 MB available.
- Tools in /tmp (flashcp+libc+fw_printenv) = ~1.4 MB.
- Slices are uploaded **one at a time** and deleted immediately → peak /tmp = tools + the largest
  slice.
- **The test uploaded all slices OK:** mtd1 (2.5 MB), **mtd2 (4 MB) OK — free RAM afterwards
  10,348 kB**, mtd3/4/5 OK. Peak /tmp ~5.4 MB out of 16 MB → large margin.
- → **No risk of running out of memory.**

**What else the test confirmed:**
- backup 2x (SHA match); fw_printenv reads env (read-only).
- **quiesce ran and the camera did NOT reboot** during the whole destructive-prep phase
  (~40 s+ after ipcam died): `kill -TERM` → ipcam exited in ~6 s → **the watchdog applet
  (PID 3325) took over and held the system**. The takeover check in the script works.
- After the test the script rebooted the camera → the vendor came up normally (ipcam running).

**Bug found and fixed during this test:**
- PID parsing in `quiesce` (`ps|grep|awk` → python `.split()`) occasionally caught a telnet
  sentinel fragment (`ipcam=['_C""E_816649___','682']`). It worked (kill ignores an invalid PID),
  but a junk token could theoretically be a valid foreign PID. **Fixed** with a helper `_pids()`
  — it filters to numeric tokens only, so nothing but a real PID ever reaches `kill`.

**Status:** the script is functional and complete all the way to the write point. The only thing
that can't be verified without a real write: the `flashcp` into mtd + `fw_setenv` env + OpenIPC
boot — that is for a sacrificial camera.

### 7g. 🎉 LIVE FLASH SUCCESSFUL — OpenIPC IS RUNNING (2026-11-29)

The network flash (`--execute --auto`) on 10.0.1.49 **PASSED** — the vendor backdoor FW was
replaced with OpenIPC, **entirely over the network, without UART, without disassembly**.

**Course (2nd attempt, after fixing the emoji bug):**
- recon ✓ → backup 2x (SHA da6ef93d…) ✓ → build slices ✓ → upload tools ✓
- **quiesce** ✓ — `kill -TERM` ipcam, exited in 16 s, **watchdog applet (PID 1419) took over**,
  the camera did NOT reboot during the whole flash
- **flashcp mtd1–mtd5 all RC=0** ✓ → **fw_setenv** (OpenIPC bootargs/bootcmd) ✓
- **`[verify] ✅ ALL GOOD`** — the read-back confirmed U-Boot preserved, env new (CRC OK),
  kernel+rootfs byte-identical, rootfs_data erased
- `--auto` → **reboot into OpenIPC**

**The camera now runs OpenIPC at `10.0.1.18`:**
- SSH (dropbear) :22 OPEN · RTSP (majestic) :554 OPEN · web :80 → `/setup.html` (OpenIPC UI)
- vendor telnet backdoor :2360 **CLOSED** (the vendor is gone)
- login: **root / 12345** (default — CHANGE IT IMMEDIATELY via /setup.html!)

**Why .18 and not .49 (the IP changed):**
- The vendor had its MAC stored in the **config partition (mtd4)** = `F6:3A:80:AA:AA:AA`, which
  the flash erased (it is in the OpenIPC rootfs_data region).
- OpenIPC `get_mac` takes the MAC from the **U-Boot env `ethaddr`** = placeholder
  `10:20:30:40:50:60` (which we kept) → different MAC → different DHCP lease → **10.0.1.18**.
- It is stable (the MAC in env is persistent → the same lease). If .49 is needed back:
  `fw_setenv ethaddr F6:3A:80:AA:AA:AA` + reboot (or a DHCP reservation for the new MAC).
- The script's postcheck therefore reported "SSH :22 did not come up" (it looked at .49) —
  a **false negative**, the camera is alive at .18.

**Note on the env placeholder MAC:** `10:20:30:40:50:60` is non-unique — if several units were
flashed, they would all want the same MAC → collision. For a fleet: after the flash set a unique
`ethaddr` (ideally the original vendor MAC from mtd4 BEFORE erasing, or a random 02:…).

### 7h. MAC address source — confirmed + MAC preservation in the script (2026-12-01)

**Question: does the vendor read the MAC from mtd5 (data)? → NO. It is in mtd4 (config).**

Unsquashfs'd the vendor appfs (mtd2) from the backup → `/usr/app/setmac.sh`:
```sh
maccfg=/tmp/etc/config/mac.conf      # = mtdblock4 (config partition)
. $maccfg
[ -n "$mac" ] && ifconfig eth0 hw ether $mac
```
- **`mtd4` (config) contains `mac.conf` → `mac=F6:3A:80:15:E5:84`** (verified in both backups).
- ~~`mtd5` (data) contains NO MAC~~ — **wrong, corrected 2026-12-03:** mtd5 holds the factory
  product info at 0x7FF000 with the **factory MAC at +0x0C** in binary (see `MAC.md`, §7j).
- The env holds only the placeholder `ethaddr=10:20:30:40:50:60` (Fullhan U-Boot default).
- Confirmed in issue #1610 (attila-lendvai, comment 26): "real address is set from Linux,
  from /tmp/etc/config/mac.conf on the config partition".

**How OpenIPC handles it** (openipc-ai, issue #1610, comments 21/23):
- Since PR #3002, `check_mac` replaces the placeholder `10:20:30:40:50:60` with a stable
  per-camera `02:…` address. **BUT if `ethaddr` is NOT the placeholder, `check_mac` leaves it alone.**

**Script fix (MAC preservation) — keeps the original IP:**
- New function `read_vendor_mac(cam)`: BEFORE `quiesce` it reads the MAC from
  `/tmp/etc/config/mac.conf` (fallback `/sys/class/net/eth0/address`); ignores the placeholder
  `10:20:30:40:50:60`.
- After `set_env` it writes `fw_setenv ethaddr <vendor_mac>` → OpenIPC's `check_mac` leaves it →
  **the camera keeps the original MAC → the same DHCP lease/IP as the vendor.**
- If the MAC = placeholder / not found → ethaddr is not set and OpenIPC makes a stable `02:`
  (still a stable IP, just different from the vendor one).

→ **This camera (10.0.1.18)** was flashed BEFORE this fix, so it got the placeholder MAC and a
different IP. It can be moved back to .49: on OpenIPC `fw_setenv ethaddr F6:3A:80:15:E5:84` + reboot.

### 7i. U-Boot recovery pause (`sleep 3` in bootcmd) — brick-safety (2026-12-01)

**Problem (OpenIPC/firmware#1610):** on this U-Boot *no key stops autoboot*. The
`Hit any key to stop autoboot: 5 … 0` countdown runs and boots regardless — Ctrl-C, Shift+H,
every key is ignored (captured on serial by @darrylb123). So if a flashed camera doesn't come up
there is normally **no way to reach the `U-Boot>` prompt** over UART to fix the env; only shorting
the SPI-flash pins recovers it.

**Fix (proven on a real PB1 by @darrylb123; OpenIPC wiki PR #673):** start `bootcmd` with a
`sleep`. U-Boot's `sleep` polls for Ctrl-C while it waits, and aborting it stops the rest of
`bootcmd` → you drop straight to `U-Boot>`. A normal boot (no Ctrl-C) is unaffected, only ~3 s
slower. If this U-Boot had no `sleep` it would print an unknown-command error and boot anyway, so
the camera still starts either way. (`bootdelay` is left as the vendor value — it only lengthens
the boot and does not create a stoppable window; the `sleep` is what matters.)

**In the script (`flash_openipc_pb1.py`):**
- `BOOT_SLEEP = 3` constant → `BOOTCMD` = `sleep 3; sf probe 0; sf read 0xA1000000 0x50000 0x200000; bootm 0xA1000000` (set `BOOT_SLEEP = 0` to disable the pause).
- `verify_readback` now also checks the read-back env **contains `bootcmd=sleep `**. If the pause
  is missing it is reported as a failure, which blocks the reboot prompt — so you cannot flash a
  camera that would have no UART recovery window.

**Recovery in practice:** connect UART, power on, hold Ctrl-C; at `U-Boot>` fix the env
(`setenv bootcmd …; setenv bootargs …; saveenv`) or TFTP-boot a known-good image.

### 7j. Vendor U-Boot `bootupdate` network flasher + the factory block (2026-12-03)

The vendor U-Boot's `bootupdate` (first in the stock `bootcmd`) is a **network flasher**. At boot it
broadcasts to UDP 10088. If `tools/fh_bootupdate.py` answers from the same L2 segment, it takes a
raw flash image (CRC32-checked; identical 64 KiB blocks are skipped). That is **UART-free
recovery**, even when OpenIPC does not boot. Protocol and risks: `OPENIPC_PORT.md` and
`../pb4/OPENIPC_PORT.md`.

Two things the first install got wrong, both fixed on this camera:
- `bootcmd` had dropped `bootupdate`. It is now `bootupdate; sleep 3; …` (`retrofit_bootcmd.sh`
  does this on a running OpenIPC camera).
- `rootfs_data` ran to the end of the flash and erased the **factory product info at 0x7FF000**
  (magic `0x12345678`, factory MAC). Without it `bootupdate` returns at once. Fix:
  - `mtdparts=…,640k(rootfs_data),64k(factory)`;
  - restore 0x7F0000–0x7FFFFF from the camera's own stock backup into the new `factory` mtd5.

  Afterwards a listener on the same /24 received the three `try` broadcasts at boot, and OpenIPC
  came up normally.

The migration script now does both from the start.

### 8. Status
- Camera on OpenIPC at its original IP (original MAC via `ethaddr`). `bootcmd` has `bootupdate;
  sleep 3;`, and the factory block is restored.
- `fh_bootupdate.py flash` no-op test on this camera (2026-12-04): **passed**. The whole protocol
  ran on hardware, nothing was written (identical block), and OpenIPC booted on. Still open:
  a transfer that really changes blocks.

---

# Stock firmware recon (2024-11, firmware 1.8.89)

Raw command output from a stock PB1 over the root telnet.

```
telnet 10.0.0.35 2360
root:ipc@hs66
```

```
# cat /usr/app/product
product=IF56N
uboot=8
kernel=4
appfs=10889
ota_url=/fh8856/IF56N/IF56N.bin
```

```
# cat /usr/app/product
product=IF56N
uboot=8
kernel=4
appfs=10889
ota_url=/fh8856/IF56N/IF56N.bin
```

```
# ftpput 10.0.0.7 mtd0 /dev/mtd0
# ftpput 10.0.0.7 mtd1 /dev/mtd1
# ftpput 10.0.0.7 mtd2 /dev/mtd2
# ftpput 10.0.0.7 mtd3 /dev/mtd3
# ftpput 10.0.0.7 mtd4 /dev/mtd4
# ftpput 10.0.0.7 mtd5 /dev/mtd5
```

```
# mount
rootfs on / type rootfs (rw)
proc on /proc type proc (rw,nosuid,nodev,relatime)
sysfs on /sys type sysfs (rw,nosuid,nodev,relatime)
tmpfs on /dev type tmpfs (rw,relatime)
tmpfs on /tmp type tmpfs (rw,relatime)
tmpfs on /var type tmpfs (rw,relatime)
udev on /dev type tmpfs (rw,relatime)
devpts on /dev/pts type devpts (rw,relatime,mode=600)
/dev/mtdblock2 on /usr/app type squashfs (ro,relatime)
/dev/mtdblock3 on /tmp/etc/custom type jffs2 (rw,relatime)
/dev/mtdblock4 on /tmp/etc/config type jffs2 (rw,relatime)
```

```
# busybox
BusyBox v1.19.3 (2020-08-19 14:57:36 CST) multi-call binary.
Copyright (C) 1998-2011 Erik Andersen, Rob Landley, Denys Vlasenko
and others. Licensed under GPLv2.
See source distribution for full notice.

Usage: busybox [function] [arguments]...
   or: busybox --list[-full]
   or: function [arguments]...

        BusyBox is a multi-call binary that combines many common Unix
        utilities into a single executable.  Most people will create a
        link to busybox for each function they wish to use and BusyBox
        will act like whatever it was invoked as.

Currently defined functions:
        [, [[, ash, awk, bash, cat, chmod, cp, date, dd, df, dhcprelay, dmesg,
        dnsdomainname, du, dumpleases, echo, egrep, env, false, fdisk, fgrep,
        free, fsync, ftpget, ftpput, grep, gunzip, gzip, halt, hostname,
        hwclock, ifconfig, inetd, init, insmod, iostat, kill, killall, linuxrc,
        ln, login, ls, lsmod, lsusb, lzcat, lzma, mdev, mkdir, mkdosfs,
        mkfs.vfat, mknod, modprobe, mount, mpstat, mv, nanddump, nandwrite,
        netstat, ping, ping6, poweroff, ps, pwd, reboot, rm, rmmod, route, sed,
        sh, sleep, sync, tail, tar, telnetd, test, tftp, top, touch, true,
        udhcpc, udhcpd, umount, unlzma, usleep, wc, zcat
```

```
# cat /proc/filesystems
nodev   sysfs
nodev   rootfs
nodev   bdev
nodev   proc
nodev   tmpfs
nodev   devtmpfs
nodev   debugfs
nodev   sockfs
nodev   usbfs
nodev   pipefs
nodev   anon_inodefs
nodev   rpc_pipefs
nodev   devpts
        squashfs
nodev   ramfs
        vfat
        msdos
nodev   nfs
nodev   nfs4
nodev   jffs2
nodev   mqueue
nodev   mtd_inodefs
```

```
# cat /proc/cpuinfo
Processor       : ARMv6-compatible processor rev 7 (v6l)
```

```
# cat /proc/devices
Character devices:
  1 mem
  4 /dev/vc/0
  4 tty
  4 ttyS
  5 /dev/tty
  5 /dev/console
  5 /dev/ptmx
  7 vcs
 10 misc
 13 input
 89 i2c
 90 mtd
128 ptm
136 pts
153 spi
180 usb
189 usb_device
252 vbus_ctl
253 fh_spi_slave_0
254 rtc

Block devices:
  1 ramdisk
259 blkext
 31 mtdblock
179 mmc
```

```
# cat /proc/kmsg
<5>[    0.000000] Linux version 3.0.8 (appollo@Trusty) (gcc version 5.5.0 (b220190606) ) #1 Tue Jul 26 18:06:43 CST 2022
<4>[    0.000000] CPU: ARMv6-compatible processor [410fb767] revision 7 (ARMv7), cr=00c5387d
<4>[    0.000000] CPU: VIPT nonaliasing data cache, VIPT nonaliasing instruction cache
<4>[    0.000000] Machine: FH8852
<4>[    0.000000] Memory policy: ECC disabled, Data cache writeback
<7>[    0.000000] On node 0 totalpages: 9216
<7>[    0.000000] free_area_init_node: node 0, pgdat c04d1f7c, node_mem_map c04f1000
<7>[    0.000000]   Normal zone: 72 pages used for memmap
<7>[    0.000000]   Normal zone: 0 pages reserved
<7>[    0.000000]   Normal zone: 9144 pages, LIFO batch:1
<7>[    0.000000] pcpu-alloc: s0 r0 d32768 u32768 alloc=1*32768
<7>[    0.000000] pcpu-alloc: [0] 0
<4>[    0.000000] Built 1 zonelists in Zone order, mobility grouping on.  Total pages: 9144
<5>[    0.000000] Kernel command line: mem=36M console=ttyS0,115200 root=/dev/mtdblock2 rootfstype=squashfs mtdparts=spi_flash:320K(uboot),2560K(kernel),4096K(appfs),832K(custom),320K(config),64K(data)
<6>[    0.000000] PID hash table entries: 256 (order: -2, 1024 bytes)
<6>[    0.000000] Dentry cache hash table entries: 8192 (order: 3, 32768 bytes)
<6>[    0.000000] Inode-cache hash table entries: 4096 (order: 2, 16384 bytes)
<6>[    0.000000] Memory: 36MB = 36MB total
<5>[    0.000000] Memory: 31424k/31424k available, 5440k reserved, 0K highmem
<5>[    0.000000] Virtual kernel memory layout:
<5>[    0.000000]     vector  : 0xffff0000 - 0xffff1000   (   4 kB)
<5>[    0.000000]     fixmap  : 0xfff00000 - 0xfffe0000   ( 896 kB)
<5>[    0.000000]     DMA     : 0xffc00000 - 0xffe00000   (   2 MB)
<5>[    0.000000]     vmalloc : 0xc2800000 - 0xfe000000   ( 952 MB)
<5>[    0.000000]     lowmem  : 0xc0000000 - 0xc2400000   (  36 MB)
<5>[    0.000000]     modules : 0xbf000000 - 0xc0000000   (  16 MB)
<5>[    0.000000]       .init : 0xc0008000 - 0xc00e5000   ( 884 kB)
<5>[    0.000000]       .text : 0xc00e5000 - 0xc04ae000   (3876 kB)
<5>[    0.000000]       .data : 0xc04ae000 - 0xc04d2600   ( 146 kB)
<5>[    0.000000]        .bss : 0xc04d2624 - 0xc04f07f8   ( 121 kB)
<6>[    0.000000] SLUB: Genslabs=13, HWalign=32, Order=0-3, MinObjects=0, CPUs=1, Nodes=1
<6>[    0.000000] NR_IRQS:128
<6>[    0.000000] timer mult: 0xa0000000, timer shift: 0x1b
<6>[    0.000000] sched_clock: 32 bits at 50MHz, resolution 20ns, wraps every 85899ms
<6>[    0.000000] Console: colour dummy device 80x30
<6>[    0.000000] console [ttyS0] enabled
<6>[    0.176985] Calibrating delay loop... 597.60 BogoMIPS (lpj=2988032)
<6>[    0.240009] pid_max: default: 32768 minimum: 301
<6>[    0.244624] Mount-cache hash table entries: 512
<6>[    0.249343] CPU: Testing write buffer coherency: ok
<6>[    0.254486] devtmpfs: initialized
<6>[    0.259713] NET: Registered protocol family 16
<6>[    0.264219] FH8856 board init
<6>[    0.331929] bio: create slab <bio-0> at 0
<6>[    0.333730] cannot get dmac0_hclk
<6>[    0.338507] fh_dmac fh_dmac.0: FH DMA Controller, 6 channels
<6>[    0.344291] usbcore: registered new interface driver usbfs
<6>[    0.348049] usbcore: registered new interface driver hub
<6>[    0.353243] usbcore: registered new device driver usb
<6>[    0.361209] cfg80211: Calling CRDA to update world regulatory domain
<6>[    0.366632] Switching to clocksource fh_clocksource
<6>[    0.370064] Switched to NOHz mode on CPU #0
<6>[    0.408404] NET: Registered protocol family 2
<6>[    0.410100] IP route cache hash table entries: 1024 (order: 0, 4096 bytes)
<6>[    0.417132] TCP established hash table entries: 2048 (order: 2, 16384 bytes)
<6>[    0.423850] TCP bind hash table entries: 2048 (order: 1, 8192 bytes)
<6>[    0.430118] TCP: Hash tables configured (established 2048 bind 2048)
<6>[    0.436343] TCP reno registered
<6>[    0.439464] UDP hash table entries: 256 (order: 0, 4096 bytes)
<6>[    0.445297] UDP-Lite hash table entries: 256 (order: 0, 4096 bytes)
<6>[    0.451847] NET: Registered protocol family 1
<6>[    0.456294] RPC: Registered named UNIX socket transport module.
<6>[    0.461715] RPC: Registered udp transport module.
<6>[    0.466322] RPC: Registered tcp transport module.
<6>[    0.471020] RPC: Registered tcp NFSv4.1 backchannel transport module.
<6>[    1.895922] squashfs: version 4.0 (2009/01/31) Phillip Lougher
<6>[    1.917614] JFFS2 version 2.2. (NAND) © 2001-2006 Red Hat, Inc.
<6>[    1.930206] msgmni has been set to 61
<6>[    1.940993] NET: Registered protocol family 38
<6>[    1.942625] io scheduler noop registered (default)
<4>[    1.957132] fh_pwm_probe: clk_rate: 50000000
<6>[    1.963176] PWM driver, Number: 8, IO base addr: 0xc3070000
<6>[    1.975211] ttyS.0: ttyS0 at MMIO 0xf0700000 (irq = 30) is a ttyS
<7>[    1.983427] fh serial probe done
<6>[    1.983515] ttyS.1: ttyS1 at MMIO 0xf0800000 (irq = 31) is a ttyS
<7>[    1.995569] fh serial probe done
<6>[    2.005588] brd: module loaded
<6>[    2.042260] CLK misc driver init successfully
<4>[    2.075515] m25p80 spi0.0: found BY25Q64AS, expected m25p80
<3>[    2.078508] m25p80 spi0.0: set_qe : 235  default not support multi wire..
<6>[    2.085966] m25p80 spi0.0: BY25Q64AS (8192 Kbytes)
<4>[    2.091167] DEBUG-CMDLINE-PART: parsing <320K(uboot),2560K(kernel),4096K(appfs),832K(custom),320K(config),64K(data)>
<4>[    2.102669] DEBUG-CMDLINE-PART: partition 5: name <data>, offset ffffffff, size 10000, mask flags 0
<4>[    2.112548] DEBUG-CMDLINE-PART: partition 4: name <config>, offset ffffffff, size 50000, mask flags 0
<4>[    2.122618] DEBUG-CMDLINE-PART: partition 3: name <custom>, offset ffffffff, size d0000, mask flags 0
<4>[    2.132690] DEBUG-CMDLINE-PART: partition 2: name <appfs>, offset ffffffff, size 400000, mask flags 0
<4>[    2.142765] DEBUG-CMDLINE-PART: partition 1: name <kernel>, offset ffffffff, size 280000, mask flags 0
<4>[    2.152934] DEBUG-CMDLINE-PART: partition 0: name <uboot>, offset ffffffff, size 50000, mask flags 0
<4>[    2.162913] DEBUG-CMDLINE-PART: mtdid=<spi_flash> num_parts=<6>
<5>[    2.169360] 6 cmdlinepart partitions found on MTD device spi_flash
<5>[    2.176137] Creating 6 MTD partitions on "spi_flash":
<5>[    2.181660] 0x000000000000-0x000000050000 : "uboot"
<5>[    2.206846] 0x000000050000-0x0000002d0000 : "kernel"
<5>[    2.227795] 0x0000002d0000-0x0000006d0000 : "appfs"
<5>[    2.248690] 0x0000006d0000-0x0000007a0000 : "custom"
<5>[    2.269910] 0x0000007a0000-0x0000007f0000 : "config"
<5>[    2.290223] 0x0000007f0000-0x000000800000 : "data"
<6>[    2.343404] console [netcon0] enabled
<6>[    2.344288] netconsole: network logging started
<7>[    2.349229] Module fh_common_port init
<3>[    2.381596] resource: start=e0700000, len=00100000
<3>[    2.383779] base=0xc3200000 (after adjust)
<6>[    2.388286] fh_otg_driver_probe: mapped PA 0xe0700000 to VA 0xc3200000
<4>[    2.495294] Core Release: 4.00a
<4>[    2.495615] Setting default values for core params
<3>[    2.700393] dma_enable :1
<3>[    2.700416] dma_desc_enable :1
<4>[    2.903041] Using Descriptor DMA mode
<4>[    2.903929] Periodic Transfer Interrupt Enhancement - disabled
<4>[    2.910322] Multiprocessor Interrupt Enhancement - disabled
<4>[    2.916380] OTG VER PARAM: 0, OTG VER FLAG: 0
<3>[    2.921158] FH OTG HCD INIT (c1059780)
<3>[    2.925222] hcd regs before base(c3200000)
<6>[    2.929747] fh_otg fh_otg: FH OTG Controller
<7>[    2.934408] drivers/usb/core/inode.c: creating file 'devices'
<7>[    2.934444] drivers/usb/core/inode.c: creating file '001'
<6>[    2.934474] fh_otg fh_otg: new USB bus registered, assigned bus number 1
<6>[    2.941755] fh_otg fh_otg: irq 27, io mem 0x00000000
<4>[    2.947106] Init: Power Port (0)
<7>[    2.950698] usb usb1: default language 0x0409
<7>[    2.950753] usb usb1: udev 1, busnum 1, minor = 0
<6>[    2.950773] usb usb1: New USB device found, idVendor=1d6b, idProduct=0002
<6>[    2.958010] usb usb1: New USB device strings: Mfr=3, Product=2, SerialNumber=1
<6>[    2.965938] usb usb1: Product: FH OTG Controller
<6>[    2.970965] usb usb1: Manufacturer: Linux 3.0.8 fh_otg_hcd
<6>[    2.976920] usb usb1: SerialNumber: fh_otg
<7>[    2.986296] usb usb1: usb_probe_device
<7>[    2.986327] usb usb1: configuration #1 chosen from 1 choice
<7>[    2.986390] usb usb1: adding 1-0:1.0 (config #1, interface 0)
<7>[    2.987086] hub 1-0:1.0: usb_probe_interface
<7>[    2.987113] hub 1-0:1.0: usb_probe_interface - got id
<6>[    2.987130] hub 1-0:1.0: USB hub found
<6>[    2.988134] hub 1-0:1.0: 1 port detected
<7>[    2.992442] hub 1-0:1.0: standalone hub
<7>[    2.992460] hub 1-0:1.0: ganged power switching
<7>[    2.992475] hub 1-0:1.0: individual port over-current protection
<7>[    2.992492] hub 1-0:1.0: Single TT
<7>[    2.992508] hub 1-0:1.0: TT requires at most 8 FS bit times (666 ns)
<7>[    2.992527] hub 1-0:1.0: power on to power good time: 2ms
<7>[    2.992568] hub 1-0:1.0: local power source is good
<7>[    2.992589] hub 1-0:1.0: enabling power on all ports
<7>[    2.999693] drivers/usb/core/inode.c: creating file '001'
<6>[    3.001872] i2c /dev entries driver
<6>[    3.006986] I2C driver:
<6>[    3.007000]       platform registration...
<6>[    3.010552]       Clock: 50000khz, Standard-mode HCNT:LCNT = 212:249
<6>[    3.017101]       tx fifo depth: 16, rx fifo depth: 16
<6>[    3.030053]       I2C - (dev. name: fh_i2c - id: 0, IRQ #11
<6>[    3.030065]               IO base addr: 0xc30a0000)
<6>[    3.036769] I2C driver:
<6>[    3.036777]       platform registration...
<6>[    3.043409]       Clock: 50000khz, Standard-mode HCNT:LCNT = 212:249
<6>[    3.049994]       tx fifo depth: 16, rx fifo depth: 16
<6>[    3.074592]       I2C - (dev. name: fh_i2c - id: 1, IRQ #12
<6>[    3.074604]               IO base addr: 0xc30a8000)
<7>[    3.089737] hub 1-0:1.0: state 7 ports 1 chg 0000 evt 0000
<6>[    3.108758] card0 disconnected!
<6>[    3.123820] TCP cubic registered
<6>[    3.124238] NET: Registered protocol family 17
<6>[    3.129141] lib80211: common routines for IEEE802.11 drivers
<7>[    3.135321] lib80211_crypt: registered algorithm 'NULL'
<5>[    3.135344] Registering the dns_resolver key type
<6>[    3.140473] VFP support v0.3: implementor 41 architecture 1 part 20 variant b rev 5
<6>[    3.188209] GMAC driver:
<6>[    3.188223]       platform registration...
<4>[    3.191903]       using random MAC address: 6a:63:6f:8a:b4:b8
<4>[    3.200928] fh_gmac fh_gmac.0: eth0: mixed HW and IP checksum settings.
<4>[    3.205056] fh_gmac fh_gmac.0: eth0: mixed no checksumming and other settings.
<6>[    3.213170]       eth0 - (dev. name: fh_gmac - id: 0, IRQ #15
<6>[    3.213183]               IO base addr: 0xc30c8000)
<3>[    3.250922] drivers/rtc/hctosys.c: unable to open rtc device (rtc0)
<6>[    3.286469] aes driver registered
<6>[    3.290551] Freeing init memory: 884K
<6>[    4.527351] Video Memory Manager
<7>[    4.527397] media_mem_parse_cmdline: s=anonymous,0,0xa2400000,90M.
<7>[    4.527418] media_mem_parse_cmdline: i=4.
<7>[    4.527438] vmm:anonymous,a2400000,5a00000.
<4>[    4.609203] load rtthread_arc_human_detect.bin at 0xa7f00000, set ring buffer at 0xa7e00000 with size 0x10000
<6>[    4.609277] get irq offset: 0
<6>[    4.612293] chn0 dev nr: 252
<6>[    4.626494] VBus loaded: 255 in blocks, 255 out blocks
<6>[    4.626515] VBUS driver loaded.
<6>[    4.626532] VBUS load rtthread_arc_human_detect.bin for rtvbus
<4>[    5.043130] firmware: rtthread_arc_human_detect.bin loaded
<4>[    5.043257] firmware: rtthread_arc_human_detect.bin started
<6>[    5.043271] ARC is running.
<4>[    5.105497] media_process: module license 'Proprietary' taints kernel.
<4>[    5.105524] Disabling lock debugging due to kernel taint
<5>[    5.143020] [MEDIA]media_process_module_init 276: media process init success!!
<4>[    5.180110] module->phys_addr=0xe8400000  module->virt_addr=0xc3400000

<6>[    5.180141]       isp - (dev. name: ispp - IRQ #7
<6>[    5.180149]               IO base addr: 0xc3400000)
<4>[    5.180213] module->phys_addr=0xe8500000  module->virt_addr=0xc3600000

<6>[    5.180235]       isp - (dev. name: ispf - IRQ #8
<6>[    5.180243]               IO base addr: 0xc3600000)
<4>[    5.180256]
<4>[    5.180261]       stat buffer size: 68KBytes
<5>[    5.277639] [VPU]vpu_module_init 727: vpu init success!!
<7>[    5.415049] [ENC]pae_cpu_reset 40: [PAE]---RESET PAE---
<7>[    5.449623] [ENC]pae_load_firmware 34: START LOAD ENC FIRMWARE V2 ...
<7>[    5.449727] [ENC]pae_load_firmware 37: LOAD ENC FIRMWARE FINISH!
<5>[    5.449746] [ENC]pae_module_init 327: PAE init success!
<5>[    5.847559] [HEVC]hevc_module_init 226: HEVC init success!
<5>[    5.916375] [JPEG]jpeg_module_init 190: JPEG init success!
<4>[    5.949427] ACW_VBUS version:             V1.2.0(g25ecbbe)
<7>[    5.961614] [VPU]vpu_parse_cmdline 349: VPU Revc Command: vi_2560_1440
<7>[    5.961655] [VPU]vpu_parse_cmdline 638: set command success! (vi)
<7>[    5.961953] [VPU]vpu_parse_cmdline 349: VPU Revc Command: cap_0_3840_2160
<7>[    5.961992] [VPU]vpu_parse_cmdline 638: set command success! (cap)
<7>[    5.962266] [VPU]vpu_parse_cmdline 349: VPU Revc Command: cap_1_800_576
<7>[    5.962304] [VPU]vpu_parse_cmdline 638: set command success! (cap)
<7>[    5.962571] [VPU]vpu_parse_cmdline 349: VPU Revc Command: support4k_on
<7>[    5.962610] [VPU]vpu_parse_cmdline 638: set command success! (support4k)
<7>[    5.962878] [VPU]vpu_parse_cmdline 349: VPU Revc Command: buf_0_2
<7>[    5.962915] [VPU]vpu_parse_cmdline 638: set command success! (buf)
<7>[    5.963206] [VPU]vpu_parse_cmdline 349: VPU Revc Command: buf_1_2
<7>[    5.963242] [VPU]vpu_parse_cmdline 638: set command success! (buf)
<7>[    5.963512] [VPU]vpu_parse_cmdline 349: VPU Revc Command: sublimit_off
<7>[    5.963553] [VPU]vpu_parse_cmdline 638: set command success! (sublimit)
<7>[    5.965081] [ENC]pae_parse_cmdline 217: ENC Revc Command: stm_2621440
<7>[    5.965129] [ENC]pae_parse_cmdline 635: set command success! (stm)
<7>[    5.965412] [HEVC]hevc_parse_cmdline 146: ENC Revc Command: stm_2621440
<7>[    5.965457] [HEVC]hevc_parse_cmdline 494: set command success! (stm)
<7>[    5.965734] [HEVC]hevc_parse_cmdline 146: ENC Revc Command: usebfrm_0
<7>[    5.965777] [HEVC]hevc_parse_cmdline 494: set command success! (usebfrm)
<7>[    5.966050] [JPEG]jpeg_parse_cmdline 183: JPEG Revc Command: mem_1_131072
<7>[    5.966086] [JPEG]jpeg_parse_cmdline 270: set command success! (mem)
<7>[    5.966352] [JPEG]jpeg_parse_cmdline 183: JPEG Revc Command: mjpg_0_0
<7>[    5.966383] [JPEG]jpeg_parse_cmdline 270: set command success! (mjpg)
<6>[    7.646960] gmac_rmii: probed
<6>[    7.647291] eth0: PHY ID 937c4024 at 0 IRQ -1 (0:00) active
<4>[    7.648264] fh_gmac fh_gmac.0: eth0: mixed HW and IP checksum settings.
<4>[    7.648290] fh_gmac fh_gmac.0: eth0: mixed no checksumming and other settings.
<6>[    9.640020] PHY: 0:00 - Link is Up - 100/Full
<4>[   11.741511] set period: 0x1f4
<4>[   11.741530] set duty: 0x0
<4>[   11.741540] set phase: 0x0
<4>[   11.741549] set delay: 0x0
<4>[   11.741559] set ctrl: 0x1
<4>[   11.741569] set pulses: 0x0
<4>[   11.741589] set pwm 7, enable: 0x88, duty cycle: 0 ns, period cycle: 10000,numofpulse: 0, delay: 0 ns, phase: 0 ns, stop: 0
<7>[   11.813885] [MEDIA]fh_media_open 111: media_process open success.
<7>[   11.814262] [ENC]pae_enc_isr 3285: [PAE]---PAE RUN!!---
<7>[   11.829911] [ENC]pae_open 69: pae open success!
<7>[   11.836868] [HEVC]hevc_open 42: hevc open success!
<7>[   11.838340] [JPEG]jpeg_open 35: jpeg open success.
<7>[   11.838565] [VPU]vpu_open 544: vpu open success.
<7>[   11.838859] remap_pfn_range start~end: 0x401ab000 0x401d8000, pyh:0xa2400 , nocached.
<7>[   11.852147] remap_pfn_range start~end: 0x40725000 0x41f86000, pyh:0xa242d , nocached.
<7>[   11.853188] remap_pfn_range start~end: 0x42030000 0x42182000, pyh:0xa3c8e , nocached.
<7>[   11.853666] remap_pfn_range start~end: 0x4219e000 0x42539000, pyh:0xa3de0 , nocached.
<7>[   11.855302] remap_pfn_range start~end: 0x40412000 0x40468000, pyh:0xa417b , nocached.
<7>[   11.909881] [MEDIA]check_dst_chan 455: [unlegality chan]:chan 1 0x0 0 0
<7>[   11.909913] [MEDIA]check_dst_chan 455: [unlegality chan]:chan 5 0x0 0 0
<7>[   11.909977] [MEDIA]check_dst_chan 455: [unlegality chan]:chan 2 0x0 0 0
<7>[   11.912595] remap_pfn_range start~end: 0x42539000 0x441d0000, pyh:0xa41e0 , nocached.
<7>[   11.942389] remap_pfn_range start~end: 0x441d0000 0x45cbc000, pyh:0xa5e77 , nocached.
<7>[   11.942748] remap_pfn_range start~end: 0x45db9000 0x45f62000, pyh:0xa7963 , nocached.
<4>[   12.148401] set period: 0x1f4
<4>[   12.148429] set duty: 0x0
<4>[   12.148439] set phase: 0x0
<4>[   12.148448] set delay: 0x0
<4>[   12.148459] set ctrl: 0x1
<4>[   12.148469] set pulses: 0x0
<4>[   12.148491] set pwm 3, enable: 0x88, duty cycle: 0 ns, period cycle: 10000,numofpulse: 0, delay: 0 ns, phase: 0 ns, stop: 0
<7>[   13.085223] [VPU]vpu_disable 2734: wait vpu stop...
<7>[   13.085248] [VPU]vpu_disable 2745: vpu stop!
<7>[   13.259746] [MEDIA]check_dst_chan 455: [unlegality chan]:chan 19 0x0 0 0
<7>[   13.260884] remap_pfn_range start~end: 0x400b1000 0x400b2000, pyh:0xa7b0c , nocached.
<7>[   13.261021] remap_pfn_range start~end: 0x401d9000 0x401df000, pyh:0xa7b0d , nocached.
<7>[   13.321835] remap_pfn_range start~end: 0x404ab000 0x404ac000, pyh:0xa7b13 , nocached.
<7>[   13.321989] remap_pfn_range start~end: 0x405f0000 0x405f8000, pyh:0xa7b14 , nocached.
<7>[   13.419809] [MEDIA]check_dst_chan 455: [unlegality chan]:chan 20 0x0 0 0
<7>[   13.420995] remap_pfn_range start~end: 0x400f1000 0x400f2000, pyh:0xa7b1c , nocached.
<7>[   13.421172] remap_pfn_range start~end: 0x401df000 0x401e5000, pyh:0xa7b1d , nocached.
<7>[   13.455228] remap_pfn_range start~end: 0x404ac000 0x404ad000, pyh:0xa7b23 , nocached.
<7>[   13.455401] remap_pfn_range start~end: 0x405f8000 0x40600000, pyh:0xa7b24 , nocached.
<6>[   13.462604] get fd: 23, prio: 20
<7>[   13.465867] remap_pfn_range start~end: 0x41f90000 0x41ff3000, pyh:0xa7b2c , nocached.
<7>[   13.466574] remap_pfn_range start~end: 0x404ad000 0x404df000, pyh:0xa7b8f , nocached.
<7>[   13.787135] remap_pfn_range start~end: 0x41ff3000 0x42025000, pyh:0xa7bc1 , nocached.
<7>[   14.061880] remap_pfn_range start~end: 0x45cbc000 0x45db4000, pyh:0xa7bf3 , nocached.
<4>[   14.127256] [wdt] set topval: 5set period: 0x1f4
<4>[   16.355536] set duty: 0x1a9
<4>[   16.355554] set phase: 0x0
<4>[   16.355563] set delay: 0x0
<4>[   16.355573] set ctrl: 0x1
<4>[   16.355583] set pulses: 0x0
<4>[   16.355605] set pwm 3, enable: 0x88, duty cycle: 8500 ns, period cycle: 10000,numofpulse: 0, delay: 0 ns, phase: 0 ns, stop: 0
<4>[   23.357328] set period: 0x1f4
<4>[   23.357351] set duty: 0x0
<4>[   23.357361] set phase: 0x0
<4>[   23.357370] set delay: 0x0
<4>[   23.357383] set ctrl: 0x1
<4>[   23.357393] set pulses: 0x0
<4>[   23.357419] set pwm 3, enable: 0x88, duty cycle: 0 ns, period cycle: 10000,numofpulse: 0, delay: 0 ns, phase: 0 ns, stop: 0
<4>[   27.560485] set period: 0x1f4
<4>[   27.560509] set duty: 0x1a9
<4>[   27.560519] set phase: 0x0
<4>[   27.560528] set delay: 0x0
<4>[   27.560538] set ctrl: 0x1
<4>[   27.560549] set pulses: 0x0
<4>[   27.560571] set pwm 3, enable: 0x88, duty cycle: 8500 ns, period cycle: 10000,numofpulse: 0, delay: 0 ns, phase: 0 ns, stop: 0
<4>[   34.562265] set period: 0x1f4
<4>[   34.562289] set duty: 0x0
<4>[   34.562301] set phase: 0x0
<4>[   34.562310] set delay: 0x0
<4>[   34.562320] set ctrl: 0x1
<4>[   34.562330] set pulses: 0x0
<4>[   34.562352] set pwm 3, enable: 0x88, duty cycle: 0 ns, period cycle: 10000,numofpulse: 0, delay: 0 ns, phase: 0 ns, stop: 0
<4>[   38.765219] set period: 0x1f4
<4>[   38.765243] set duty: 0x1a9
<4>[   38.765253] set phase: 0x0
<4>[   38.765261] set delay: 0x0
<4>[   38.765271] set ctrl: 0x1
<4>[   38.765282] set pulses: 0x0
<4>[   38.765304] set pwm 3, enable: 0x88, duty cycle: 8500 ns, period cycle: 10000,numofpulse: 0, delay: 0 ns, phase: 0 ns, stop: 0
<4>[   45.767063] set period: 0x1f4
<4>[   45.767090] set duty: 0x0
<4>[   45.767100] set phase: 0x0
<4>[   45.767109] set delay: 0x0
<4>[   45.767120] set ctrl: 0x1
<4>[   45.767131] set pulses: 0x0
<4>[   45.767156] set pwm 3, enable: 0x88, duty cycle: 0 ns, period cycle: 10000,numofpulse: 0, delay: 0 ns, phase: 0 ns, stop: 0
<4>[   49.970099] set period: 0x1f4
<4>[   49.970122] set duty: 0x1a9
<4>[   49.970132] set phase: 0x0
<4>[   49.970141] set delay: 0x0
<4>[   49.970151] set ctrl: 0x1
<4>[   49.970161] set pulses: 0x0
<4>[   49.970184] set pwm 3, enable: 0x88, duty cycle: 8500 ns, period cycle: 10000,numofpulse: 0, delay: 0 ns, phase: 0 ns, stop: 0
<4>[ 1496.191978] set period: 0x1f4
<4>[ 1496.192001] set duty: 0x0
<4>[ 1496.192010] set phase: 0x0
<4>[ 1496.192019] set delay: 0x0
<4>[ 1496.192029] set ctrl: 0x1
<4>[ 1496.192040] set pulses: 0x0
<4>[ 1496.192061] set pwm 3, enable: 0x88, duty cycle: 0 ns, period cycle: 10000,numofpulse: 0, delay: 0 ns, phase: 0 ns, stop: 0
<4>[ 1500.394961] set period: 0x1f4
<4>[ 1500.394982] set duty: 0x1a9
<4>[ 1500.394992] set phase: 0x0
<4>[ 1500.395000] set delay: 0x0
<4>[ 1500.395011] set ctrl: 0x1
<4>[ 1500.395021] set pulses: 0x0
<4>[ 1500.395041] set pwm 3, enable: 0x88, duty cycle: 8500 ns, period cycle: 10000,numofpulse: 0, delay: 0 ns, phase: 0 ns, stop: 0
<4>[ 1506.396407] set period: 0x1f4
<4>[ 1506.396429] set duty: 0x0
<4>[ 1506.396438] set phase: 0x0
<4>[ 1506.396447] set delay: 0x0
<4>[ 1506.396457] set ctrl: 0x1
<4>[ 1506.396467] set pulses: 0x0
<4>[ 1506.396490] set pwm 3, enable: 0x88, duty cycle: 0 ns, period cycle: 10000,numofpulse: 0, delay: 0 ns, phase: 0 ns, stop: 0
<4>[ 1510.599298] set period: 0x1f4
<4>[ 1510.599318] set duty: 0x1a9
<4>[ 1510.599328] set phase: 0x0
<4>[ 1510.599337] set delay: 0x0
<4>[ 1510.599347] set ctrl: 0x1
<4>[ 1510.599357] set pulses: 0x0
<4>[ 1510.599379] set pwm 3, enable: 0x88, duty cycle: 8500 ns, period cycle: 10000,numofpulse: 0, delay: 0 ns, phase: 0 ns, stop: 0
<4>[ 1517.600758] set period: 0x1f4
<4>[ 1517.600779] set duty: 0x0
<4>[ 1517.600789] set phase: 0x0
<4>[ 1517.600798] set delay: 0x0
<4>[ 1517.600808] set ctrl: 0x1
<4>[ 1517.600818] set pulses: 0x0
<4>[ 1517.600839] set pwm 3, enable: 0x88, duty cycle: 0 ns, period cycle: 10000,numofpulse: 0, delay: 0 ns, phase: 0 ns, stop: 0
<4>[ 1521.804697] set period: 0x1f4
<4>[ 1521.804719] set duty: 0x1a9
<4>[ 1521.804729] set phase: 0x0
<4>[ 1521.804737] set delay: 0x0
<4>[ 1521.804748] set ctrl: 0x1
<4>[ 1521.804758] set pulses: 0x0
<4>[ 1521.804780] set pwm 3, enable: 0x88, duty cycle: 8500 ns, period cycle: 10000,numofpulse: 0, delay: 0 ns, phase: 0 ns, stop: 0
<4>[ 1527.809295] set period: 0x1f4
<4>[ 1527.809316] set duty: 0x0
<4>[ 1527.809326] set phase: 0x0
<4>[ 1527.809334] set delay: 0x0
<4>[ 1527.809344] set ctrl: 0x1
<4>[ 1527.809354] set pulses: 0x0
<4>[ 1527.809376] set pwm 3, enable: 0x88, duty cycle: 0 ns, period cycle: 10000,numofpulse: 0, delay: 0 ns, phase: 0 ns, stop: 0
<4>[ 1532.012383] set period: 0x1f4
<4>[ 1532.012407] set duty: 0x1a9
<4>[ 1532.012417] set phase: 0x0
<4>[ 1532.012425] set delay: 0x0
<4>[ 1532.012436] set ctrl: 0x1
<4>[ 1532.012447] set pulses: 0x0
<4>[ 1532.012469] set pwm 3, enable: 0x88, duty cycle: 8500 ns, period cycle: 10000,numofpulse: 0, delay: 0 ns, phase: 0 ns, stop: 0
<4>[ 2979.221291] set period: 0x1f4
<4>[ 2979.221318] set duty: 0x0
<4>[ 2979.221329] set phase: 0x0
<4>[ 2979.221339] set delay: 0x0
<4>[ 2979.221350] set ctrl: 0x1
<4>[ 2979.221361] set pulses: 0x0
<4>[ 2979.221386] set pwm 3, enable: 0x88, duty cycle: 0 ns, period cycle: 10000,numofpulse: 0, delay: 0 ns, phase: 0 ns, stop: 0
<4>[ 2983.424206] set period: 0x1f4
<4>[ 2983.424229] set duty: 0x1a9
<4>[ 2983.424239] set phase: 0x0
<4>[ 2983.424248] set delay: 0x0
<4>[ 2983.424258] set ctrl: 0x1
<4>[ 2983.424268] set pulses: 0x0
<4>[ 2983.424290] set pwm 3, enable: 0x88, duty cycle: 8500 ns, period cycle: 10000,numofpulse: 0, delay: 0 ns, phase: 0 ns, stop: 0
<4>[ 2989.425842] set period: 0x1f4
<4>[ 2989.425873] set duty: 0x0
<4>[ 2989.425885] set phase: 0x0
<4>[ 2989.425894] set delay: 0x0
<4>[ 2989.425906] set ctrl: 0x1
<4>[ 2989.425917] set pulses: 0x0
<4>[ 2989.425939] set pwm 3, enable: 0x88, duty cycle: 0 ns, period cycle: 10000,numofpulse: 0, delay: 0 ns, phase: 0 ns, stop: 0
<4>[ 2993.629161] set period: 0x1f4
<4>[ 2993.629184] set duty: 0x1a9
<4>[ 2993.629195] set phase: 0x0
<4>[ 2993.629204] set delay: 0x0
<4>[ 2993.629214] set ctrl: 0x1
<4>[ 2993.629225] set pulses: 0x0
<4>[ 2993.629249] set pwm 3, enable: 0x88, duty cycle: 8500 ns, period cycle: 10000,numofpulse: 0, delay: 0 ns, phase: 0 ns, stop: 0
<4>[ 3000.631021] set period: 0x1f4
<4>[ 3000.631044] set duty: 0x0
<4>[ 3000.631054] set phase: 0x0
<4>[ 3000.631063] set delay: 0x0
<4>[ 3000.631074] set ctrl: 0x1
<4>[ 3000.631084] set pulses: 0x0
<4>[ 3000.631106] set pwm 3, enable: 0x88, duty cycle: 0 ns, period cycle: 10000,numofpulse: 0, delay: 0 ns, phase: 0 ns, stop: 0
<4>[ 3004.834007] set period: 0x1f4
<4>[ 3004.834031] set duty: 0x1a9
<4>[ 3004.834041] set phase: 0x0
<4>[ 3004.834050] set delay: 0x0
<4>[ 3004.834060] set ctrl: 0x1
<4>[ 3004.834070] set pulses: 0x0
<4>[ 3004.834093] set pwm 3, enable: 0x88, duty cycle: 8500 ns, period cycle: 10000,numofpulse: 0, delay: 0 ns, phase: 0 ns, stop: 0
<4>[ 3010.835830] set period: 0x1f4
<4>[ 3010.835858] set duty: 0x0
<4>[ 3010.835867] set phase: 0x0
<4>[ 3010.835876] set delay: 0x0
<4>[ 3010.835886] set ctrl: 0x1
<4>[ 3010.835897] set pulses: 0x0
<4>[ 3010.835921] set pwm 3, enable: 0x88, duty cycle: 0 ns, period cycle: 10000,numofpulse: 0, delay: 0 ns, phase: 0 ns, stop: 0
<4>[ 3015.038842] set period: 0x1f4
<4>[ 3015.038865] set duty: 0x1a9
<4>[ 3015.038875] set phase: 0x0
<4>[ 3015.038884] set delay: 0x0
<4>[ 3015.038895] set ctrl: 0x1
<4>[ 3015.038905] set pulses: 0x0
<4>[ 3015.038928] set pwm 3, enable: 0x88, duty cycle: 8500 ns, period cycle: 10000,numofpulse: 0, delay: 0 ns, phase: 0 ns, stop: 0
<4>[ 4461.242943] set period: 0x1f4
<4>[ 4461.242970] set duty: 0x0
<4>[ 4461.242980] set phase: 0x0
<4>[ 4461.242989] set delay: 0x0
<4>[ 4461.243000] set ctrl: 0x1
<4>[ 4461.243011] set pulses: 0x0
<4>[ 4461.243034] set pwm 3, enable: 0x88, duty cycle: 0 ns, period cycle: 10000,numofpulse: 0, delay: 0 ns, phase: 0 ns, stop: 0
<4>[ 4465.445918] set period: 0x1f4
<4>[ 4465.445942] set duty: 0x1a9
<4>[ 4465.445953] set phase: 0x0
<4>[ 4465.445962] set delay: 0x0
<4>[ 4465.445972] set ctrl: 0x1
<4>[ 4465.445983] set pulses: 0x0
<4>[ 4465.446007] set pwm 3, enable: 0x88, duty cycle: 8500 ns, period cycle: 10000,numofpulse: 0, delay: 0 ns, phase: 0 ns, stop: 0
<4>[ 4472.448212] set period: 0x1f4
<4>[ 4472.448236] set duty: 0x0
<4>[ 4472.448245] set phase: 0x0
<4>[ 4472.448254] set delay: 0x0
<4>[ 4472.448265] set ctrl: 0x1
<4>[ 4472.448275] set pulses: 0x0
<4>[ 4472.448298] set pwm 3, enable: 0x88, duty cycle: 0 ns, period cycle: 10000,numofpulse: 0, delay: 0 ns, phase: 0 ns, stop: 0
<4>[ 4476.652340] set period: 0x1f4
<4>[ 4476.652359] set duty: 0x1a9
<4>[ 4476.652369] set phase: 0x0
<4>[ 4476.652378] set delay: 0x0
<4>[ 4476.652388] set ctrl: 0x1
<4>[ 4476.652398] set pulses: 0x0
<4>[ 4476.652418] set pwm 3, enable: 0x88, duty cycle: 8500 ns, period cycle: 10000,numofpulse: 0, delay: 0 ns, phase: 0 ns, stop: 0
<4>[ 4482.655166] set period: 0x1f4
<4>[ 4482.655189] set duty: 0x0
<4>[ 4482.655198] set phase: 0x0
<4>[ 4482.655207] set delay: 0x0
<4>[ 4482.655218] set ctrl: 0x1
<4>[ 4482.655228] set pulses: 0x0
<4>[ 4482.655250] set pwm 3, enable: 0x88, duty cycle: 0 ns, period cycle: 10000,numofpulse: 0, delay: 0 ns, phase: 0 ns, stop: 0
<4>[ 4486.860052] set period: 0x1f4
<4>[ 4486.860071] set duty: 0x1a9
<4>[ 4486.860080] set phase: 0x0
<4>[ 4486.860089] set delay: 0x0
<4>[ 4486.860099] set ctrl: 0x1
<4>[ 4486.860109] set pulses: 0x0
<4>[ 4486.860130] set pwm 3, enable: 0x88, duty cycle: 8500 ns, period cycle: 10000,numofpulse: 0, delay: 0 ns, phase: 0 ns, stop: 0
<4>[ 4493.861548] set period: 0x1f4
<4>[ 4493.861570] set duty: 0x0
<4>[ 4493.861580] set phase: 0x0
<4>[ 4493.861588] set delay: 0x0
<4>[ 4493.861599] set ctrl: 0x1
<4>[ 4493.861609] set pulses: 0x0
<4>[ 4493.861630] set pwm 3, enable: 0x88, duty cycle: 0 ns, period cycle: 10000,numofpulse: 0, delay: 0 ns, phase: 0 ns, stop: 0
<4>[ 4498.064370] set period: 0x1f4
<4>[ 4498.064389] set duty: 0x1a9
<4>[ 4498.064398] set phase: 0x0
<4>[ 4498.064407] set delay: 0x0
<4>[ 4498.064417] set ctrl: 0x1
<4>[ 4498.064426] set pulses: 0x0
<4>[ 4498.064447] set pwm 3, enable: 0x88, duty cycle: 8500 ns, period cycle: 10000,numofpulse: 0, delay: 0 ns, phase: 0 ns, stop: 0
<4>[ 5944.287146] set period: 0x1f4
<4>[ 5944.287172] set duty: 0x0
<4>[ 5944.287182] set phase: 0x0
<4>[ 5944.287192] set delay: 0x0
<4>[ 5944.287202] set ctrl: 0x1
<4>[ 5944.287214] set pulses: 0x0
<4>[ 5944.287238] set pwm 3, enable: 0x88, duty cycle: 0 ns, period cycle: 10000,numofpulse: 0, delay: 0 ns, phase: 0 ns, stop: 0
<4>[ 5948.490178] set period: 0x1f4
<4>[ 5948.490200] set duty: 0x1a9
<4>[ 5948.490211] set phase: 0x0
<4>[ 5948.490220] set delay: 0x0
<4>[ 5948.490230] set ctrl: 0x1
<4>[ 5948.490241] set pulses: 0x0
<4>[ 5948.490264] set pwm 3, enable: 0x88, duty cycle: 8500 ns, period cycle: 10000,numofpulse: 0, delay: 0 ns, phase: 0 ns, stop: 0
<4>[ 5955.492744] set period: 0x1f4
<4>[ 5955.492770] set duty: 0x0
<4>[ 5955.492780] set phase: 0x0
<4>[ 5955.492789] set delay: 0x0
<4>[ 5955.492801] set ctrl: 0x1
<4>[ 5955.492812] set pulses: 0x0
<4>[ 5955.492835] set pwm 3, enable: 0x88, duty cycle: 0 ns, period cycle: 10000,numofpulse: 0, delay: 0 ns, phase: 0 ns, stop: 0
<4>[ 5959.695853] set period: 0x1f4
<4>[ 5959.695880] set duty: 0x1a9
<4>[ 5959.695890] set phase: 0x0
<4>[ 5959.695899] set delay: 0x0
<4>[ 5959.695909] set ctrl: 0x1
<4>[ 5959.695920] set pulses: 0x0
<4>[ 5959.695943] set pwm 3, enable: 0x88, duty cycle: 8500 ns, period cycle: 10000,numofpulse: 0, delay: 0 ns, phase: 0 ns, stop: 0
<4>[ 5965.697513] set period: 0x1f4
<4>[ 5965.697536] set duty: 0x0
<4>[ 5965.697547] set phase: 0x0
<4>[ 5965.697556] set delay: 0x0
<4>[ 5965.697568] set ctrl: 0x1
<4>[ 5965.697579] set pulses: 0x0
<4>[ 5965.697604] set pwm 3, enable: 0x88, duty cycle: 0 ns, period cycle: 10000,numofpulse: 0, delay: 0 ns, phase: 0 ns, stop: 0
<4>[ 5969.900617] set period: 0x1f4
<4>[ 5969.900639] set duty: 0x1a9
<4>[ 5969.900651] set phase: 0x0
<4>[ 5969.900659] set delay: 0x0
<4>[ 5969.900670] set ctrl: 0x1
<4>[ 5969.900681] set pulses: 0x0
<4>[ 5969.900704] set pwm 3, enable: 0x88, duty cycle: 8500 ns, period cycle: 10000,numofpulse: 0, delay: 0 ns, phase: 0 ns, stop: 0
<4>[ 5976.902422] set period: 0x1f4
<4>[ 5976.902448] set duty: 0x0
<4>[ 5976.902459] set phase: 0x0
<4>[ 5976.902468] set delay: 0x0
<4>[ 5976.902479] set ctrl: 0x1
<4>[ 5976.902490] set pulses: 0x0
<4>[ 5976.902513] set pwm 3, enable: 0x88, duty cycle: 0 ns, period cycle: 10000,numofpulse: 0, delay: 0 ns, phase: 0 ns, stop: 0
<4>[ 5981.105552] set period: 0x1f4
<4>[ 5981.105577] set duty: 0x1a9
<4>[ 5981.105589] set phase: 0x0
<4>[ 5981.105598] set delay: 0x0
<4>[ 5981.105608] set ctrl: 0x1
<4>[ 5981.105618] set pulses: 0x0
<4>[ 5981.105640] set pwm 3, enable: 0x88, duty cycle: 8500 ns, period cycle: 10000,numofpulse: 0, delay: 0 ns, phase: 0 ns, stop: 0
```

```
# cat /proc/meminfo
MemTotal:          32308 kB
MemFree:           12832 kB
Buffers:             192 kB
Cached:             8232 kB
SwapCached:            0 kB
Active:             4624 kB
Inactive:           7684 kB
Active(anon):       3896 kB
Inactive(anon):     4644 kB
Active(file):        728 kB
Inactive(file):     3040 kB
Unevictable:           0 kB
Mlocked:               0 kB
SwapTotal:             0 kB
SwapFree:              0 kB
Dirty:                 0 kB
Writeback:             0 kB
AnonPages:          3904 kB
Mapped:             3000 kB
Shmem:              4656 kB
Slab:               3432 kB
SReclaimable:        412 kB
SUnreclaim:         3020 kB
KernelStack:         728 kB
PageTables:          456 kB
NFS_Unstable:          0 kB
Bounce:                0 kB
WritebackTmp:          0 kB
CommitLimit:       16152 kB
Committed_AS:      52964 kB
VmallocTotal:     974848 kB
VmallocUsed:       38476 kB
VmallocChunk:     916472 kB
```

```
# cat /proc/mounts
rootfs / rootfs rw 0 0
proc /proc proc rw,nosuid,nodev,relatime 0 0
sysfs /sys sysfs rw,nosuid,nodev,relatime 0 0
tmpfs /dev tmpfs rw,relatime 0 0
tmpfs /tmp tmpfs rw,relatime 0 0
tmpfs /var tmpfs rw,relatime 0 0
udev /dev tmpfs rw,relatime 0 0
devpts /dev/pts devpts rw,relatime,mode=600 0 0
/dev/mtdblock2 /usr/app squashfs ro,relatime 0 0
/dev/mtdblock3 /tmp/etc/custom jffs2 rw,relatime 0 0
/dev/mtdblock4 /tmp/etc/config jffs2 rw,relatime 0 0
```

```
# cat /proc/mtd
dev:    size   erasesize  name
mtd0: 00050000 00001000 "uboot"
mtd1: 00280000 00001000 "kernel"
mtd2: 00400000 00001000 "appfs"
mtd3: 000d0000 00001000 "custom"
mtd4: 00050000 00001000 "config"
mtd5: 00010000 00001000 "data"
```

```
# cat /proc/partitions
major minor  #blocks  name

  31        0        320 mtdblock0
  31        1       2560 mtdblock1
  31        2       4096 mtdblock2
  31        3        832 mtdblock3
  31        4        320 mtdblock4
  31        5         64 mtdblock5
```

```
# cat /proc/version
Linux version 3.0.8 (appollo@Trusty) (gcc version 5.5.0 (b220190606) ) #1 Tue Jul 26 18:06:43 CST 2022
```

```
# cat /proc/vmallocinfo
0xbf000000-0xbf003000   12288 module_alloc_update_bounds+0x14/0x64 pages=2 vmalloc
0xbf006000-0xbf00e000   32768 module_alloc_update_bounds+0x14/0x64 pages=7 vmalloc
0xbf013000-0xbf038000  151552 module_alloc_update_bounds+0x14/0x64 pages=36 vmalloc
0xbf041000-0xbf04d000   49152 module_alloc_update_bounds+0x14/0x64 pages=11 vmalloc
0xbf051000-0xbf069000   98304 module_alloc_update_bounds+0x14/0x64 pages=23 vmalloc
0xbf06f000-0xbf08c000  118784 module_alloc_update_bounds+0x14/0x64 pages=28 vmalloc
0xbf092000-0xbf0f4000  401408 module_alloc_update_bounds+0x14/0x64 pages=97 vmalloc
0xbf0fe000-0xbf10e000   65536 module_alloc_update_bounds+0x14/0x64 pages=15 vmalloc
0xbf112000-0xbf114000    8192 module_alloc_update_bounds+0x14/0x64 pages=1 vmalloc
0xc2804000-0xc2806000    8192 fh_dma_probe+0x78/0x604 ioremap
0xc300f000-0xc3052000  274432 jffs2_zlib_init+0x1c/0xb4 pages=66 vmalloc
0xc3052000-0xc305e000   49152 jffs2_zlib_init+0x50/0xb4 pages=11 vmalloc
0xc305e000-0xc3060000    8192 0xbf00e11c ioremap
0xc3060000-0xc3065000   20480 fh_gpio_probe+0xc0/0x214 ioremap
0xc3066000-0xc3068000    8192 0xbf0380a0 ioremap
0xc3068000-0xc306d000   20480 fh_gpio_probe+0xc0/0x214 ioremap
0xc306e000-0xc3070000    8192 0xbf0380c0 ioremap
0xc3070000-0xc3075000   20480 fh_pwm_probe+0x9c/0x34c ioremap
0xc3078000-0xc307d000   20480 fh_sadc_probe+0xc8/0x1f8 ioremap
0xc307e000-0xc3080000    8192 0xbf08c190 ioremap
0xc3080000-0xc3085000   20480 fh_efuse_probe+0xac/0x148 ioremap
0xc3086000-0xc3088000    8192 0xbf08c218 ioremap
0xc3088000-0xc308d000   20480 fh_spi_probe+0x130/0x684 ioremap
0xc3090000-0xc3095000   20480 fh_spi_probe+0x130/0x684 ioremap
0xc3096000-0xc3098000    8192 0xbf10e07c ioremap
0xc3098000-0xc309d000   20480 fh_spi_slave_probe+0x16c/0x500 ioremap
0xc30a0000-0xc30a5000   20480 fh_i2c_probe+0x16c/0x364 ioremap
0xc30a8000-0xc30ad000   20480 fh_i2c_probe+0x16c/0x364 ioremap
0xc30ae000-0xc30b0000    8192 pae_sys_mem_init+0x78/0x324 [enc] ioremap
0xc30b0000-0xc30b5000   20480 devm_ioremap_nocache+0x40/0x7c ioremap
0xc30b6000-0xc30b8000    8192 pae_sys_mem_init+0xd8/0x324 [enc] ioremap
0xc30b8000-0xc30bd000   20480 fh_mci_probe+0x214/0x470 ioremap
0xc30be000-0xc30c0000    8192 pae_sys_mem_init+0x11c/0x324 [enc] ioremap
0xc30c0000-0xc30c5000   20480 fh_mci_probe+0x214/0x470 ioremap
0xc30c8000-0xc30cd000   20480 fh_gmac_probe+0x100/0x370 ioremap
0xc30d0000-0xc30d5000   20480 fh_aes_probe+0xdc/0x2fc ioremap
0xc30d5000-0xc30e6000   69632 xz_dec_lzma2_create+0x64/0x8c pages=16 vmalloc
0xc30f8000-0xc30fc000   16384 0xbf0690a8 ioremap
0xc3100000-0xc3111000   69632 0xbf00e0e4 ioremap
0xc3111000-0xc318c000  503808 firmware_loading_store+0x150/0x1c4
0xc31f6000-0xc31f8000    8192 fh_ioremap+0x30/0x58 [isp] ioremap
0xc31f8000-0xc31fd000   20480 fullhan_init_vdi+0x24/0xdc [hevc] ioremap
0xc31fe000-0xc3200000    8192 fh_ioremap+0x30/0x58 [isp] ioremap
0xc3200000-0xc3301000 1052672 fh_otg_driver_probe+0x178/0x8c8 ioremap
0xc3302000-0xc3304000    8192 hevc_chn_mem_init+0x6ac/0xb7c [hevc] ioremap
0xc3310000-0xc3319000   36864 0xbf08c130 ioremap
0xc332c000-0xc332f000   12288 fh_ioremap+0x30/0x58 [isp] ioremap
0xc3330000-0xc3338000   32768 fh_ioremap+0x30/0x58 [isp] ioremap
0xc3340000-0xc3361000  135168 0xbf08c1d4 ioremap
0xc3362000-0xc3364000    8192 hevc_chn_mem_init+0x6ac/0xb7c [hevc] ioremap
0xc3364000-0xc3367000   12288 hevc_chn_mem_init+0x704/0xb7c [hevc] ioremap
0xc3368000-0xc336f000   28672 vdi_allocate_dma_memory_ex+0x68/0xd8 [hevc] ioremap
0xc3400000-0xc3501000 1052672 fh_ioremap+0x30/0x58 [isp] ioremap
0xc3580000-0xc35ae000  188416 vpu_sys_mem_init+0x54/0x408 [vpu] ioremap
0xc35b0000-0xc35b9000   36864 hevc_chn_mem_init+0x824/0xb7c [hevc] ioremap
0xc35f0000-0xc35f9000   36864 vdi_allocate_dma_memory_ex+0x68/0xd8 [hevc] ioremap
0xc3600000-0xc3701000 1052672 fh_ioremap+0x30/0x58 [isp] ioremap
0xc3710000-0xc3719000   36864 vdi_allocate_dma_memory_ex+0x68/0xd8 [hevc] ioremap
0xc3720000-0xc3732000   73728 hevc_chn_mem_init+0x704/0xb7c [hevc] ioremap
0xc3740000-0xc3761000  135168 vdi_allocate_dma_memory_ex+0x68/0xd8 [hevc] ioremap
0xc3770000-0xc377f000   61440 vdi_allocate_dma_memory_ex+0x68/0xd8 [hevc] ioremap
0xc3780000-0xc37d7000  356352 hevc_sys_mem_init+0x54/0x2f4 [hevc] ioremap
0xc3800000-0xc3953000 1388544 vpu_set_chn_mem+0x114/0x688 [vpu] ioremap
0xc3980000-0xc39d5000  348160 vdi_init+0xb0/0x3c0 [hevc] ioremap
0xc3b00000-0xc3b9c000  638976 fh_ioremap+0x30/0x58 [isp] ioremap
0xc3bc0000-0xc3be1000  135168 vdi_allocate_dma_memory_ex+0x68/0xd8 [hevc] ioremap
0xc3c00000-0xc3e81000 2625536 media_stream_buff_malloc+0x8c/0xd0 [media_process] ioremap
0xc4000000-0xc5862000 25567232 vpu_set_chn_mem+0x114/0x688 [vpu] ioremap
0xc5b80000-0xc5bfc000  507904 hevc_chn_mem_init+0x824/0xb7c [hevc] ioremap
0xc5c00000-0xc5c83000  536576 vdi_allocate_dma_memory_ex+0x68/0xd8 [hevc] ioremap
0xc5d00000-0xc5d83000  536576 vdi_allocate_dma_memory_ex+0x68/0xd8 [hevc] ioremap
0xc5e00000-0xc5e47000  290816 vdi_allocate_dma_memory_ex+0x68/0xd8 [hevc] ioremap
0xc6000000-0xc6102000 1056768 vdi_allocate_dma_memory_ex+0x68/0xd8 [hevc] ioremap
```

```
# cat /proc/vmstat
nr_free_pages 3209
nr_inactive_anon 1161
nr_active_anon 974
nr_inactive_file 760
nr_active_file 182
nr_unevictable 0
nr_mlock 0
nr_anon_pages 976
nr_mapped 750
nr_file_pages 2106
nr_dirty 0
nr_writeback 0
nr_slab_reclaimable 102
nr_slab_unreclaimable 756
nr_page_table_pages 112
nr_kernel_stack 91
nr_unstable 0
nr_bounce 0
nr_vmscan_write 0
nr_writeback_temp 0
nr_isolated_anon 0
nr_isolated_file 0
nr_shmem 1164
nr_dirtied 0
nr_written 0
nr_anon_transparent_hugepages 0
nr_dirty_threshold 830
nr_dirty_background_threshold 415
pgpgin 2736
pgpgout 0
pswpin 0
pswpout 0
pgalloc_normal 112705
pgalloc_movable 0
pgfree 115917
pgactivate 446
pgdeactivate 94
pgfault 119155
pgmajfault 8
pgrefill_normal 0
pgrefill_movable 0
pgsteal_normal 0
pgsteal_movable 0
pgscan_kswapd_normal 0
pgscan_kswapd_movable 0
pgscan_direct_normal 0
pgscan_direct_movable 0
pginodesteal 0
slabs_scanned 1536
kswapd_steal 0
kswapd_inodesteal 0
kswapd_low_wmark_hit_quickly 0
kswapd_high_wmark_hit_quickly 0
kswapd_skip_congestion_wait 0
pageoutrun 0
allocstall 0
pgrotated 6
unevictable_pgs_culled 0
unevictable_pgs_scanned 0
unevictable_pgs_rescued 0
unevictable_pgs_mlocked 0
unevictable_pgs_munlocked 0
unevictable_pgs_cleared 0
unevictable_pgs_stranded 0
unevictable_pgs_mlockfreed 0
```

```
tar cf - / | ftpput 10.0.0.7 root.tar -
tar cf - /usr/ | ftpput 10.0.0.7 usr.tar -
tar cf - /proc/ | ftpput 10.0.0.7 proc.tar -
``` 

---
On PC:

```
sudo binwalk -Me --run-as=root mtd1
sudo binwalk -Me --run-as=root mtd2
sudo binwalk -Me --run-as=root mtd3
sudo binwalk -Me --run-as=root mtd4
sudo binwalk -Me --run-as=root mtd5
```
 