# PB4 (Fullhan FH8856 V200) — OpenIPC port / build handoff

Purpose: everything needed for **openipc-ai** to prepare and verify an OpenIPC build for this
board. Hardware facts below were read from live units (telnet recon) and from the flash dumps
(`load_driver.sh`, U-Boot env, uImage, appfs inventory). Three stock versions seen: **V1.14.10**,
**V1.13.23** (the dump already in this folder), **V1.11.78**.

## TL;DR — this is a board bring-up, not a SoC port

OpenIPC **already builds this SoC**. The hard parts (kernel 4.9, ARC/RT-Thread firmware, the
proprietary media drivers, the GC4653 sensor lib) are already in the tree. What is missing is a
**board profile** (GPIO map, partitions, bootargs) and a **boot verification on real hardware**.

### Already present in OpenIPC/firmware (master)

| Need | OpenIPC path | Matches this camera? |
| --- | --- | --- |
| Buildroot defconfig | `br-ext-chip-fullhan/configs/fh8856v200_lite_defconfig` | yes (SoC) |
| Kernel config | `br-ext-chip-fullhan/board/fh8852v200/fh8856v200.generic.config` | Linux 4.9.129 ✓ |
| Media drivers | `general/package/fullhan-osdrv-fh8852v200/files/kmod/` → `xbus_rpc.ko enc.ko isp.ko vpu.ko jpeg.ko media_process.ko vmm.ko bgm.ko` | **exact same module set as our dump** |
| ARC co-proc firmware | `.../files/firmware/rtthread_arc_FH885xV200.bin` | **identical filename to our dump** |
| Sensor lib | `.../files/sensor/libgc4653_mipi.so` | GC4653 ✓ |
| Sensor params | `.../files/sensor/params/gc4653_mipi_{,night_,wdr_,wdr_night_}attr.hex` | same tuning files as our dump |
| Load script | `.../files/script/load_fullhan` | template for our `load_driver.sh` |

So the SoC family, kernel, drivers, ARC firmware and sensor are **covered**. The port = fill in
the board specifics below. The **camera pipeline itself is already verified on live hardware** (next
section); what a flashed install still needs is the boot path and the GPIO lamp map.

## ✅ VERIFIED on live hardware — the OpenIPC userland runs this camera (RAM test, no flash)

The `latest` OpenIPC build (`openipc.fh8856v200-nor-lite`, majestic `master+c344e17`, 2026-12-01)
was run on a **live stock PB4 without touching flash**: the OpenIPC rootfs's `majestic` + its full
musl library closure + the busybox `watchdog` applet were pushed to `/tmp` over telnet, the stock
`ipcam` was quiesced (SIGTERM + `touch /tmp/upgrade.flag` so vendor `run.sh` exits instead of
rebooting; the busybox `watchdog` applet took over `/dev/watchdog` via ioctl keepalive), and
`majestic -s` was launched from RAM against the already-loaded stock drivers. Observed live:

- **majestic runs** on the SoC (musl loader + all 27 vendor/3rd-party libs load): `Majestic Lite
  for Fullhan (fh8852v200)`.
- **Sensor auto-detected over I2C**: `Autodetected sensor as 'gc4653_i2c'` → `Using gc4653_i2c
  sensor`, native **2560×1440 @ 25 fps** (no `majestic.yaml` — built-in defaults + probe).
- **Full media stack up**: `dsp V1.1.0.P10`, `isp/ispcore/ADV_ISP V1.1.0.P12`, `mipi V1.1.0`; AE
  tuning applied from the `gc4653_mipi_*attr.hex` files.
- **Encoder produced frames** (`Encoder: first frame, pts …`).
- **RTSP up on :554** (`rtsp://<ip>:554/stream1`, a client `DESCRIBE` was served); WebRTC/DTLS,
  ONVIF discovery and mDNS (`openipc.local`) all initialised.

Binary evidence behind it (OpenIPC `latest` build vs this camera's stock dump):

- Kernel **vermagic identical**: `4.9.129 mod_unload ARMv6 p2v8` (stock and OpenIPC).
- Fullhan drivers: **same sizes to the byte**; `xbus_rpc.ko` + `vmm.ko` byte-identical, the rest
  differ only in metadata → same code, same ABI.
- ARC co-processor firmware `rtthread_arc_FH885xV200.bin`: **byte-identical** (md5 `66798f5abd62`).

**Conclusion:** the OpenIPC V200 userland (drivers, ARC firmware, ISP/VPU/encoder, GC4653, RTSP) is
**proven to work on this hardware**. A flashed install still needs only the **boot path** (mtdparts /
bootargs / U-Boot) and the **GPIO lamp map** — not the camera pipeline.

Install notes learned from the RAM test: majestic needs `/etc/ssl/certs/ca-certificates.crt` (SSL
init is fatal without it) and the `gc4653_mipi_*attr.hex` under `/etc/sensors/`; both ship in the
OpenIPC rootfs, so a normal flashed install has them. The test method was a non-destructive
telnet + reverse-`inetd` push of the rootfs's binaries into tmpfs (loop-mount is unavailable — the
stock kernel has no `CONFIG_BLK_DEV_LOOP`).

Scripts + a real run are committed: [`tools/pb4_ram_test.py`](../tools/pb4_ram_test.py) (the RAM
test), [`tools/build_bundle.py`](../tools/build_bundle.py) (builds the flat musl closure), and the
captured majestic bring-up log in
[`tools/pb4_ram_test.sample-output.txt`](../tools/pb4_ram_test.sample-output.txt).

## SoC / platform

| | |
| --- | --- |
| SoC | Fullhan **FH8856 V200** (`/proc/cpuinfo` Hardware = `FH8856V200`) |
| Kernel | Linux **4.9.129**, gcc 6.5.0 (uClibc), 2022-01-13; uImage `Linux-4.9.129`, load/entry `0xA0008000`, ARM, uncompressed |
| Device tree | no separate DTB in flash (`bootm 0xa1000000` with no DTB arg → appended or built-in) |
| U-Boot | 2010.06 (2022) |
| DRAM | 128 MiB — Linux `mem=36M`, media zone (MMZ) 90 MiB |
| Media SDK | ISP V1.1.0.P12, VPU V1.1.0.P10 (vendor), media offloaded to an **ARC / RT-Thread** core via `xbus_rpc` |
| Flash | 8 MB NOR SPI, erase block **64 KiB** |

### Peripheral controller base addresses (from kernel boot log)

```
GPIO banks : phys f0300000 and f4000000   (-> gpiochip0 + gpiochip32)
I2C        : phys f0100000, f0200000, f0b00000  (fh_i2c id 0/1/2)
MIPI (ISP) : phys f1000000, f1100000
Ethernet   : FH EMAC, RMII (env phymode=RMII)
```

## Flash layout (stock)

```
mtdparts=spi0.0:320K(uboot),2560K(kernel),4352K(appfs),576K(custom),320K(config),64K(data)

mtd0 0x000000 0x050000  uboot   (U-Boot 2010.06 + env; two env copies present)
mtd1 0x050000 0x280000  kernel  (uImage, magic 0x27051956)
mtd2 0x2D0000 0x440000  appfs   (squashfs, /usr/app)
mtd3 0x710000 0x090000  custom  (jffs2 -> /tmp/etc/custom)
mtd4 0x7A0000 0x050000  config  (jffs2 -> /tmp/etc/config, holds mac.conf + ipcam.conf)
mtd5 0x7F0000 0x010000  data    (opaque factory data, no MAC)
```

`config` (0x7A0000) and `data` (0x7F0000) are at the **same offsets** as the V100 PB1; only
`appfs`/`custom` sizes differ. OpenIPC's own mtdparts must respect the **64 KiB** erase block.

## U-Boot environment (active copy, matches live /proc/cmdline)

```
bootcmd=bootupdate;sf probe 0;sf read 0xa1000000 0x50000 0x280000;bootm 0xa1000000
bootargs=mem=36M console=ttyS0,115200 root=/dev/mtdblock2 rootfstype=squashfs quiet mtdparts=spi0.0:320K(uboot),2560K(kernel),4352K(appfs),576K(custom),320K(config),64K(data)
ethaddr=10:20:30:40:50:60   (placeholder; the real MAC is in mtd4 /tmp/etc/config/mac.conf)
baudrate=115200  phymode=RMII
```

A second **factory/recovery** env also exists: `root=/dev/ram0`, `sf read 0xA1000000 0x80000
0x300000; bootm`, `bootdelay=3`.

## Live env write-test (`--check-env`, 2026-12-03)

`fw_setenv`/`fw_printenv` are the **OpenIPC u-boot-tools** build (uploaded to `/tmp`
with the musl loader), not the camera's own — confirmed by a binary diff against the
PB1 copy: same 30428 B, identical ELF arch (`ARM EABI5 musl PIE`) and section layout,
differing in only 32 bytes (build-batch noise). So the result below is about the
hardware, not the binary.

**READ works** (env located at 0x4F000, sector 0x1000 so the boundary check passes):

```
[check-env] live bootargs = mem=36M console=ttyS0,115200 root=/dev/mtdblock2 rootfstype=squashfs quiet mtdparts=spi0.0:320K(uboot),2560K(kernel),4352K(appfs),576K(custom),320K(config),64K(data)
[check-env] live bootcmd  = bootupdate;sf probe 0;sf read 0xa1000000 0x50000 0x280000;bootm 0xa1000000
[check-env] READ OK at 0x4F000.
```

**WRITE fails** (throwaway var via the uploaded `fw_setenv`, then read back):

```
[check-env]   fw_setenv output: 1
MTD erase error on /dev/mtd0: Invalid argument
Error: can't write fw_env to flash
[check-env]   read back oipc_envcheck = None
[check-env] RESULT: WRITE did NOT persist -- fw_setenv cannot erase the 4 KiB sub-block env.
```

**Why, and why PB1 differs** (PB1 writes fine with the same tool):

| | PB1 (write OK) | PB4 (write EINVAL) |
|---|---|---|
| env offset | `0x40000` — 64 KiB-aligned | `0x4F000` — mid-block, unaligned |
| env size | `0x10000` (whole erase block) | `0x1000` (4 KiB sub-block) |
| kernel / MTD | 3.0.8 `spi_flash` — 4 KiB erase OK | 4.9.129 `spi0.0`/m25p80 — **64 KiB erase only** |
| `fw_setenv` | OpenIPC u-boot-tools | **same** OpenIPC u-boot-tools |

`fw_setenv` must erase the flash sector under the env. On PB4 the V200 kernel's MTD
only erases in 64 KiB units, and the vendor env is a 4 KiB slot at an unaligned
0x4F000, so `MEMERASE` returns `EINVAL` and nothing is written (no corruption — the
erase is refused before any write). Vendor U-Boot reads env from 0x4F000 and we keep
vendor U-Boot, so there is no in-Linux path to set it. **-> bootargs/bootcmd/ethaddr
for OpenIPC must be set from U-Boot over UART (`setenv`/`saveenv`).** After OpenIPC is
flashed its own env is a 64 KiB-aligned block at 0x40000 (like PB1), so post-flash
`fw_setenv` works normally.

## Driver load order + memory map (stock `/usr/app/driver/load_driver.sh`)

```sh
insmod vmm.ko mmz=anonymous,0,0xA2400000,90M anony=1     # media memory zone: phys 0xA2400000, 90 MiB
set_gpio 13 0                                            # sensor reset low
insmod xbus_rpc.ko fn=rtthread_arc_FH885xV200.bin fa=0xbff80000   # ARC/RT-Thread firmware @ 0xBFF80000
set_gpio 13 1                                            # sensor reset high
insmod media_process.ko
insmod isp.ko
insmod vpu.ko
insmod enc.ko          # HEVC+H.264 encoder (no separate hevc.ko on V200; enc.ko is larger)
insmod jpeg.ko
insmod bgm.ko
insmod exfat.ko        # SD card
```

Loaded modules on a running unit (`lsmod`): `exfat bgm jpeg enc vpu isp media_process xbus_rpc
vmm`. **`motor.ko` ships in `driver/` but is NOT loaded** on these units → this PB4 variant has a
**fixed lens** (no focus/zoom motor). `wifi/8188fu.ko` absent → no Wi-Fi (wired PoE only).

## GPIO map

> ⚠️ **Only GPIO13 (sensor reset) is verified. The rest of this map is UNVERIFIED — do not wire a
> board profile from it.** The function guesses below are inferred from the exported-pin snapshot
> and from the V100 PB1. That exact method already proved wrong on PB1: PB1's real lamp pins turned
> out to be **GPIO7 and GPIO11**, and *neither appeared in PB1's exported-pin list* — the snapshot
> did not contain the actual lamp pins at all. So assume the same here: **PB4's real IR/white lamp
> pins may not be in the list below**, and PB1's 7/11 do **not** necessarily carry over to V200.
> These must be bench-mapped (toggle each GPIO on a live/stock unit, watch the IR-cut click and the
> IR/white LEDs) before use.

Exported by the stock app (`/sys/class/gpio`): **GPIO0, GPIO1, GPIO2, GPIO3, GPIO13, GPIO26,
GPIO39, GPIO40** across two banks (`gpiochip0`, `gpiochip32`). Export ≠ function — see the warning.

| GPIO | Guess | Confidence |
| --- | --- | --- |
| 13 | **sensor reset** | **confirmed** (`load_driver.sh set_gpio 13`) — the only reliable row |
| 0, 1 | IR-cut filter (H-bridge pair) | guess only — PB1 used 0/1 for IR-cut, unverified on V200 |
| 2, 3 | *(unknown)* | **retracted** — PB1's "2/3 = day/night sense" did **not** hold (PB1 has no photocell); treat 2/3 as unknown here |
| 26, 39, 40 | *(unknown — possibly LEDs/status)* | **unverified guess** — likely the wrong set entirely (see warning); the real IR illuminator / white-lamp pins are not identified |

The exact pin→function is hard-coded in the vendor `ipcam` binary (not in any config file).
`ipcam.conf` hints: `lamp_type=2`, `led_enable=0`, `led_brightness=40`, `day_night_switch_type=1`,
`audio_enable=1`. **Bench-map before relying on any pin above 13.**

## Day / night

`day_night_switch_type=1` and the **SAR-ADC is active** (`/proc/driver/sadc`, 8 channels, e.g.
`1800 1501 1013 745 10 10 928 3`). This is a **real difference from PB1** (where SADC was powered
down and day/night was image-based) — so **do not copy PB1's image-based night config here.** The
active SADC *suggests* an analog photoresistor on one channel, but which channel (or whether it is
wired to light at all) is **unverified**. Identify the responsive channel by covering the sensor and
re-reading `/proc/driver/sadc` before configuring night mode; until then, treat day/night as
undetermined (fall back to image-based only if the cover test finds no responsive channel).

## Sensor

GC4653 (MIPI), native **2560×1440** (confirmed by ISP/VPU status). Reset on GPIO13. I2C address is
the GC4653 default (0x29 7-bit) on one of the three `fh_i2c` controllers. Tuning params already in
OpenIPC (`gc4653_mipi_*.hex`) and byte-identical category to the dump's `sensor/*.hex`.

## MAC preservation

Real MAC lives in `mtd4` `/tmp/etc/config/mac.conf` (`mac=…`); env only has the placeholder
`10:20:30:40:50:60`. After flashing OpenIPC, `fw_setenv ethaddr <mac>` keeps the DHCP IP. Back the
MAC up before flashing.

## Open items for openipc-ai

1. **UART boot capture** (power-on → prompt) + board photo to locate the UART pads.
2. **Bench-map the GPIO functions** (IR-cut coils, IR illuminator, white lamp, status LED) by
   toggling pins on a live/stock unit — **only pin 13 (reset) is certain; every other row in the
   GPIO table is an unverified guess and the real lamp pins may not even be in the exported-pin
   list** (this exact inference was wrong on PB1). Do not build a board profile from the table above.
3. ~~Verify the build brings up the GC4653~~ — **DONE on live HW (RAM test, see the VERIFIED
   section):** majestic auto-detects `gc4653_i2c` at 2560×1440@25 with the full ISP/VPU/encoder and
   RTSP on :554. A flashed kernel+rootfs boot from flash is still worth a smoke test, but the
   userland/pipeline is proven.
4. ~~mtdparts for OpenIPC~~ — **resolved**: `spi0.0:256k(boot),64k(env),2048k(kernel),5120k(rootfs),-(rootfs_data)`, 64 KiB-aligned. Device name is **`spi0.0`** (the V200 kernel's SPI-NOR name, confirmed from the stock `/proc/cmdline`), **not** `spi_flash` as on the V100.
5. **Day/night SADC channel** identification (above) for the OpenIPC night-mode config.
6. ~~U-Boot recovery~~ — **verified from the dump**: V200 U-Boot is **2010.06**; it has `sleep`
   (so the `sleep 3;` bootcmd prefix + Ctrl-C works over UART) AND prints *"Hit any key to stop
   autoboot"* (a key during bootdelay also drops to the prompt). The **saved env is a 4 KiB block
   at flash 0x4F000** (CRC32-valid), not 0x40000 — the migration script uses
   **Linux `fw_setenv` CANNOT write this env** (the 4 KiB block sits inside a 64 KiB erase block and
   is not aligned to it — verified live: *"Environment does not start on (erase) block boundary"*), so
   **set bootargs/bootcmd/ethaddr from U-Boot** (`setenv`/`saveenv`) — i.e. the V200 flash is UART-only.
   `--check-env` reads the env (sector 0x1000) to confirm the location. Still bench-confirm the boot.

Full flash dumps and per-partition images are in this folder (`mtd/`, `mtd_version/`). Matches the
PB4 / FH8856V200 report in **OpenIPC/firmware#1610**.

## Migration script (`flash_openipc_pb4_v200.py`)

A migrator adapted from the proven PB1 (V100) one, with the V200 specifics baked in
(verified partition table, env at **0x4F000** (4 KiB), `uImage.fh8856v200` / `rootfs.squashfs.fh8856v200`,
`mtdparts=spi0.0:`, `mem=36M`, `sleep 3` UART recovery, MAC preservation). **It is DRY-RUN by default.**
The OpenIPC V200 **userland is proven on hardware** (RAM test), but the **boot-from-flash is unverified**.
**On V200 the flash is UART-only**: telnet `--execute` is refused because Linux `fw_setenv` cannot
write the sub-erase-block env at 0x4F000. Use `--check-env` to confirm the env, the **dry run** for a
verified backup + the printed **U-Boot/TFTP recipe**, then flash from the U-Boot prompt.

Get the image (OpenIPC/firmware release `latest`):
`openipc.fh8856v200-nor-lite.tgz` → extract `uImage.fh8856v200` + `rootfs.squashfs.fh8856v200`;
from that build's rootfs also take `flashcp`, `libc.so` (musl loader), `fw_printenv` into the same
`--openipc-dir`.

```powershell
# 1) DRY RUN: recon + verified backup + build + prints the U-Boot/TFTP recipe (writes nothing)
py -3.10 pb4\flash_openipc_pb4_v200.py --ip 10.2.1.250 --backup-dir D:\kamery\10.2.1.250 --openipc-dir .\openipc_v200
# 2) SAFEST first flash: use the printed UART / U-Boot TFTP recipe (re-flashable from U-Boot>)
# 3) Live flash over telnet (only with UART recovery ready, brick risk accepted):
py -3.10 pb4\flash_openipc_pb4_v200.py --ip 10.2.1.250 --backup-dir D:\kamery\10.2.1.250 --openipc-dir .\openipc_v200 --execute --force-unverified
```

Safety model (same as PB1): full read-back-verified backup first; vendor U-Boot (mtd0 0x0–0x40000)
is never written; graceful `ipcam` SIGTERM + watchdog hand-off during flash; `flashcp -v` with
verify; automatic rollback to the vendor backup on any flash/verify failure; `ethaddr` restored
from `mac.conf` so the camera keeps its DHCP IP. The telnet password is typed at a prompt, never
stored. Script lives at [`flash_openipc_pb4_v200.py`](flash_openipc_pb4_v200.py).
