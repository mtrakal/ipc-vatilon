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
the board specifics below and confirm it boots.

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
3. **Verify** the `fh8856v200_lite` build boots this unit and brings up the GC4653 over MIPI.
4. **mtdparts** for OpenIPC honoring the 64 KiB erase block and this geometry (appfs 4352K / custom
   576K).
5. **Day/night SADC channel** identification (above) for the OpenIPC night-mode config.
6. **U-Boot recovery**: on the V100 PB1 no key stops autoboot and only a `sleep N;` prefix in
   `bootcmd` lets Ctrl-C break in — **verify whether this holds on the V200 U-Boot** before relying
   on it as the brick-recovery path.

Full flash dumps and per-partition images are in this folder (`mtd/`, `mtd_version/`). Matches the
PB4 / FH8856V200 report in **OpenIPC/firmware#1610**.

## Migration script (`flash_openipc_pb4_v200.py`)

A migrator adapted from the proven PB1 (V100) one, with the V200 specifics baked in
(partition table, **64 KiB** `fw_env.config` sector, `uImage.fh8856v200` / `rootfs.squashfs.fh8856v200`,
`sleep 3` UART recovery, MAC preservation). **It is DRY-RUN by default** and a live flash needs
both `--execute` and `--force-unverified`, because the OpenIPC V200 build has not yet been proven
on hardware and the live-flash mechanics are V100-tuned → real brick risk.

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
