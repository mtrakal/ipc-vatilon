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
Ethernet   : FH GMAC, RMII (env phymode=RMII) to the SoC's INTERNAL EPHY (PHY ID 0x00441400)
```

## Flash layout (stock)

```
mtdparts=spi0.0:320K(uboot),2560K(kernel),4352K(appfs),576K(custom),320K(config),64K(data)

mtd0 0x000000 0x050000  uboot   (boot header + U-Boot 2010.06 CODE up to 0x48380, saved env 4 KiB @0x4F000)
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
0x300000; bootm`, `bootdelay=3`. This is **not** a saved env block. It is U-Boot's compiled-in default
env (string at 0x4491A, inside the U-Boot binary), used only if the env at 0x4F000 fails CRC.

> ⚠️ **0x40000–0x4F000 is U-Boot code, not env.** mtd0 layout (stock dump = live unit, byte-identical):
> boot header 0x0–0x400, 0x1000–0xD380, 0x10000–0x13600, U-Boot 0x14000–**0x48380**, 0xFF gap,
> env 0x4F000–0x50000. So the OpenIPC `64k(env)` partition (0x40000–0x50000) starts **inside
> U-Boot**. Anything that erases that 64 KiB block (a hand-written `fw_env.config` like
> `/dev/mtd1 0x0 0x10000`, `flash_eraseall /dev/mtd1`, U-Boot `sf erase 0x40000 …`) wipes the
> tail of U-Boot. That is a hard brick: UART will not help, you need an SPI programmer.

## Live env write-test (2026-12-03, re-verified on 10.2.1.251 and 10.2.1.250)

Both units (appfs 11178 and 11410, same kernel 4.9.129 build) have a **byte-identical mtd0**
(U-Boot + env), with the env at 0x4F000/0x1000 and U-Boot code ending at 0x48380. Every result
below was the same on both. The dry run of `flash_openipc_pb4_v200.py` passed on both, with a 2×
matching backup, and `--execute` was refused.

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

With the 4th field (sector) set to the real erase size, `/dev/mtd0 0x4F000 0x1000 0x10000`,
`fw_setenv` stops earlier with `Environment does not start on (erase) block boundary`. Both
variants refuse **before** any erase. mtd0 was dumped before and after the tests and is
byte-identical.

`fw_setenv` must erase the flash sector under the env. On PB4 the V200 kernel's MTD
only erases in 64 KiB units (`/proc/mtd` and `/sys/class/mtd/mtd*/erasesize` = 0x10000), and
the vendor env is a 4 KiB slot at an unaligned 0x4F000, so `MEMERASE` returns `EINVAL` and
nothing is written. Vendor U-Boot reads env from 0x4F000 and we keep vendor U-Boot, so there
is no in-Linux path to set it. **-> bootargs/bootcmd/ethaddr for OpenIPC must be set from
U-Boot over UART (`setenv`/`saveenv`).**

**This stays true after OpenIPC is flashed.** The vendor U-Boot is kept, so the env stays
4 KiB at 0x4F000 (OpenIPC partition `env` = mtd1, offset 0xF000). OpenIPC ships no
`/etc/fw_env.config`. Its `fw_printenv` auto-search (patch `0011-env-partition-autosearch`)
probes only at erase-block steps (64 KiB) and env lengths 0x10000/0x20000/0x40000, so it does
**not** find a 4 KiB env. Checked live with the OpenIPC binary and no config: `Cannot parse
config file`, RC=1. On the flashed camera `fw_printenv`/`fw_setenv` therefore fail. That is
harmless: `SENSOR` comes out empty and majestic auto-detects the GC4653, and `sysupgrade`'s
`fw_setenv verify` only prints a warning. But no env change (MAC, bootargs) can be made from
Linux. A config `/dev/mtd1 0xF000 0x1000 0x1000` would make **reading** work, while writing
still fails with EINVAL. **Never** point it at `/dev/mtd1 0x0 0x10000` (see the U-Boot warning above).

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

> The IR-cut and lamp rows below come from **another owner's PB4 running OpenIPC**: BlackStump in
> OpenIPC/majestic#354 (comments #30, #31 and #33). That user tested with majestic and read
> `/proc/driver/pwm`. It is one unit, and it has not been re-checked on ours. PB4s from other makers
> may differ, so check the IR-cut click and the LEDs on the first flashed unit.

Exported by the stock app (`/sys/class/gpio`): **GPIO0, GPIO1, GPIO2, GPIO3, GPIO13, GPIO26,
GPIO39, GPIO40** across two banks (`gpiochip0`, `gpiochip32`). Export ≠ function.

| Pin | Function | Source |
| --- | --- | --- |
| GPIO13 | **sensor reset** | stock `load_driver.sh` (`set_gpio 13`) |
| GPIO0, GPIO1 | **IR-cut filter**, majestic `nightMode.irCutPin1: 1`, `irCutPin2: 0` | majestic#354, on a PB4 with OpenIPC. The pads default to PWM6/PWM7, and majestic switches them to GPIO itself (pad-mux fix in the nightly). Order matches stock. |
| **PWM2, PWM3** | **IR illuminator and white lamp** (stock: period 10000 ns, duty 8500 ns) | majestic#354, `/proc/driver/pwm` on a stock PB4. **Not GPIO**, so majestic's night light (GPIO only) cannot drive them yet. That is an open feature request. Which of PWM2/PWM3 is IR and which is white has not been reported. |
| GPIO2, GPIO3, GPIO26, GPIO39, GPIO40 | unknown | exported by stock, function not identified. Do not assume PB1's meanings. |

The exact pin→function is hard-coded in the vendor `ipcam` binary (not in any config file).
`ipcam.conf` hints: `lamp_type=2`, `led_enable=0`, `led_brightness=40`, `day_night_switch_type=1`,
`audio_enable=1`. On BlackStump's PB4 with OpenIPC, automatic day/night (`night_mode_source 4`, from
the sensor's exposure) switched cleanly both ways.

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
`10:20:30:40:50:60`. Back the MAC up before flashing (the dry run saves `vendor_mac.txt`).

How the MAC reaches eth0. The kernel does **not** take it from U-Boot: the stock kernel logs
`GMAC driver: using random MAC address`, and the vendor `setmac.sh` sets it from `mac.conf`.
On OpenIPC it is userspace again: `check_mac` (extutils) reads env `ethaddr` with `fw_printenv`.
So the MAC depends on OpenIPC being able to **read** the env:

- **Vendor U-Boot kept** (the UART recipe). Set `ethaddr` in U-Boot (`setenv ethaddr <mac>; saveenv`),
  as the printed recipe does. Then, after the first OpenIPC boot, give OpenIPC a read-only config,
  because its auto-search cannot find the 4 KiB env:
  `echo '/dev/mtd1 0xF000 0x1000 0x1000' > /etc/fw_env.config; reboot` (also printed by the
  script). `fw_setenv` stays impossible (EINVAL, refused before any erase). **Never** use
  `/dev/mtd1 0x0 0x10000`: that block holds the end of the U-Boot code.
- **Without that config.** `fw_printenv` fails and `check_mac` gets no `ethaddr`. Since
  OpenIPC/firmware#3002 (2026-11-29), `10:20:30:40:50:60` counts as a placeholder: a camera on it
  gets a stable, unique `02:` address, logged by `check_mac`. So there is **no MAC collision**
  between PB4s, but the camera gets a different MAC, and so a new DHCP lease. (Shown on a PB1:
  `10:20:30:40:50:60` before #3002, then `02:26:C8:…`.) Not yet run on a PB4.
- **OpenIPC U-Boot** (see below). The env is a normal 64 KiB block, so `fw_setenv ethaddr <mac>`
  from Linux works, as on the PB1.

## Open items for openipc-ai

1. **UART boot capture** (power-on → prompt) + board photo to locate the UART pads.
2. **GPIO/lamp map**: IR-cut GPIO0/1 and the lamps on PWM2/PWM3 are reported from another owner's
   PB4 (see the GPIO table). Still to do: confirm on our units which PWM is IR and which is white,
   whether GPIO2/3/26/39/40 do anything, and get PWM lamp support into majestic.
3. ~~Verify the build brings up the GC4653~~ — **DONE on live HW (RAM test, see the VERIFIED
   section):** majestic auto-detects `gc4653_i2c` at 2560×1440@25 with the full ISP/VPU/encoder and
   RTSP on :554. A flashed kernel+rootfs boot from flash is still worth a smoke test, but the
   userland/pipeline is proven.
4. mtdparts for OpenIPC: `spi0.0:256k(boot),64k(env),2048k(kernel),5120k(rootfs),-(rootfs_data)`,
   64 KiB-aligned. The `mtdparts=<id>:` prefix must equal the MTD **master name** the kernel gives
   the flash. If it does not match, cmdlinepart ignores the whole string, and the kernel falls back
   to its built-in table, so `root=/dev/mtdblock3` points at the wrong place.
   - **V100 (PB1, kernel 3.0.8):** the Fullhan board code names it `spi_flash`, hence `mtdparts=spi_flash:`.
   - **V200 (PB4, kernel 4.9.129):** the master is **`spi0.0`** (the SPI device name that m25p80 uses
     by default). This is the evidence from the live dmesg on **both** 10.2.1.251 and 10.2.1.250:
     `m25p80 spi0.0: by25q64as (8192 Kbytes)` / `6 cmdlinepart partitions found on MTD device spi0.0`.
     The stock bootargs use `spi0.0` too.
   - The string `spi_flash` still exists in the V200 kernel (both stock and OpenIPC), in the board
     table `FH8856V200, spi_flash, bootstrap, uboot-env, uboot, app`. But the MTD is **not**
     registered under that name, so `mtdparts=spi_flash:` would be ignored on PB4 and must not be used.
   - The OpenIPC V200 kernel (4.9.129, built 2026-12-01) has the same Fullhan board/SPI code: the
     same string block, `m25p80`, `fh_spi`, `spi%d.%d`, `cmdlinepart`.
   - Upstream says the same. OpenIPC/u-boot#96: under the 4.9 kernel the flash is the SPI device
     `spi0.0`. With `spi_flash` that kernel ignored `mtdparts=` and panicked on root, so the OpenIPC
     U-Boot defaults `mtdids` to `spi0.0` on V200. In majestic#354 an FH8852V200 running the OpenIPC
     kernel boots with `mtdparts=spi0.0:256k(u-boot),64k(env),…`.
   - Still check `dmesg | grep cmdlinepart` on the first PB4 boot. If it is wrong, `panic=20`
     reboot-loops; recover over UART.
5. **Day/night SADC channel** identification (above) for the OpenIPC night-mode config.
6. U-Boot recovery: V200 vendor U-Boot is **2010.06** and has `sleep`, so the `sleep 3;` bootcmd
   prefix + Ctrl-C reaches the prompt over UART. **Getting to the prompt on stock:** on the PB1 (same
   U-Boot family) **no key stops the "Hit any key to stop autoboot" countdown**. Ctrl-C stops the
   stock `bootupdate` network check that follows, and U-Boot drops to its prompt (wiki
   install-fullhan, PRs #669/#672). The PB4's stock bootcmd also starts with `bootupdate`, with
   `bootdelay=1`, so **press Ctrl-C repeatedly from power-on**. Not yet confirmed on a PB4 UART;
   capture it on the first unit. The **saved
   env is a 4 KiB block at flash 0x4F000** (CRC32-valid), not 0x40000 (0x40000 is U-Boot code).
   **Linux `fw_setenv` CANNOT write this env**. Verified live: with sector 0x1000 the result is
   `MTD erase error … Invalid argument`, and with sector 0x10000 it is `Environment does not start
   on (erase) block boundary`. So **set bootargs/bootcmd/ethaddr from U-Boot** (`setenv`/`saveenv`);
   the V200 flash is UART-only. The script's dry run reads the env (sector 0x1000) to confirm the
   location. Still bench-confirm the boot.

7. **UART pads**: no PB4 board photo or UART capture is public yet. In #1610 (comment #135) openipc-ai
   asks PB4 owners for a stock boot capture, U-Boot `printenv` and a full backup (kept private).

Full flash dumps and per-partition images are in this folder (`mtd/`, `mtd_version/`). Matches the
PB4 / FH8856V200 report in **OpenIPC/firmware#1610**.

## Findings from OpenIPC/firmware#1610 and OpenIPC/majestic#354 (read 2026-12-03)

**A PB4 already runs flashed OpenIPC.** BlackStump (majestic#354 #33, 2026-11-04) moved a Vatilon
PB4 (FH8856V200, 128 MB, BY25Q64AS, GC4653) from RAM-booting to a flashed install with **OpenIPC
U-Boot** + the `openipc.fh8856v200-nor-lite` nightly (`master+43427ff`). Reported working:
- GC4653 streams in colour, with dual H.264 (2560×1440 + 640×360)
- IR-cut and automatic day/night
- RTSP to VLC, go2rtc and LightNVR

The flash procedure itself was not posted. The "has not run on a camera yet" in #1610 (comment #135)
refers to an install that keeps the vendor U-Boot.

**Memory (`mem=`).** Older advice in those threads says "`mem=` must be 32M". That is **obsolete**.
Since OpenIPC/firmware#2821 (2026-11-11) `load_fullhan` sizes the media pool from `mem=` and
`ddr_size` (`/proc/driver/chip`). On the PB4 (1024 Mbit = 128 MB) `mem=36M` gives
`0xA2400000,64M`, with no overlap; the local rootfs `load_fullhan` does exactly this. The 64M cap
is the largest pool reported streaming two channels on a 128 MB chip.

**Watchdog** (the DW WDT cannot be stopped once armed):
- **Reboot during `sysupgrade`.** That left a kernel slot empty on an FH8852V200. Fixed in the
  kernel driver (OpenIPC/linux#192, firmware#2805).
- **Full-camera reboot when majestic restarts after a settings change.** Diagnosed (`fh_wdt:
  unexpected close`), and the fix was under review on 2026-12-02. Until then, change
  codec/pipeline settings with `cli -s …` rather than the WebUI.

**Ethernet.** Both of our PB4s use the SoC's **internal EPHY** (dmesg: `found fh internel phy`,
`PHY ID 00441400`, `gmac_rmii`). This matters for the OpenIPC U-Boot (below).

**Other majestic fixes on this SoC family:**
- H.265 frames (merged 2026-12-02)
- `videoN.profile` applied, so H.264 Baseline works for WebRTC
- live image sliders and AE limits
- JPEG snapshot channel
- motion detection

## Alternative: OpenIPC U-Boot (makes `fw_setenv` work; NOT the current plan)

`u-boot-fh8856v200-nor.bin` is in the firmware release `latest`. It is mainline U-Boot 2022.10
(OpenIPC/u-boot#79). With it, the env is a normal **64 KiB block at 0x40000**, on an erase-block
boundary, so Linux `fw_printenv`/`fw_setenv` work as on the PB1 (verified in QEMU per #79). It
also:
- scans the flash and builds `mtdparts` itself (`mtdids=spi0.0`, u-boot#96)
- has `loady`/`loadx`/`loadb` for UART recovery (u-boot#132)
- has `fwupd`/TFTP recovery and a boot-limit failsafe

Evidence that it fits the PB4:
- BlackStump's PB4 boots it (above).
- Checked here against our mtd0: the OpenIPC V200 boot header carries a DDR init script for
  package ID **0x7850b**, our units' `pkg_id`. It is **identical, all 252 entries,** to the one in
  the PB4's stock header (the stock copy only adds zero padding). The boot ROM picks the script
  by package ID.

Risks, why it is not the default:
- **Replacing U-Boot is the one step UART cannot undo.** If the new U-Boot does not start, only
  an SPI programmer recovers the camera. Keep a verified 8 MB backup and a programmer at hand.
- The image is 261 248 B: 896 B under the 256 KiB boot area, below the env at 0x40000.
- **U-Boot networking on the internal EPHY is unproven on silicon.** On an FH8852V200 with the same
  PHY (`0x00441400`), U-Boot reported `external PHY 0000ffff`, the MAC got no clock (`DMA reset
  timeout`), and TFTP did not work (u-boot#115). The fix, an internal-PHY fallback, is merged
  (#132) but untested on hardware. So expect recovery to need `loady` over UART.
- The env written by the vendor U-Boot (0x4F000) is not used any more. OpenIPC U-Boot starts from
  its own defaults plus the flash scan. Set `ethaddr` again afterwards (`fw_setenv` works then).

With it, a **network-only install** like the PB1's becomes possible in principle: from the vendor
Linux over telnet, write OpenIPC U-Boot + an erased env (0x0–0x50000), the kernel and the rootfs,
then reboot. It hinges entirely on the new U-Boot starting, and it has not been tried on our
units. `flash_openipc_pb4_v200.py` does not do it.

## Migration script (`flash_openipc_pb4_v200.py`)

A **minimal-diff clone** of the proven PB1 script `pc1_kancl/flash_openipc_pb1_en.py`. About 85
changed lines; every function and the whole flash/rollback flow are the PB1 code unchanged. What
differs is listed in the script header:
- partition table + recon (`product=PB`, `FH8856V200`, mtd2 4352K, mtd3 576K)
- `BOOT_LEN=0x4F000`, env `0x4F000`/`0x1000`, `fw_env.config` `/dev/mtd0 0x4F000 0x1000 0x1000`
- bootargs `mem=36M`, `mtdparts=spi0.0:…`, `*.fh8856v200` images
- `print_uart_recipe()` + the `ENV_WRITABLE_FROM_LINUX = False` guard

**On PB4 the script only does a DRY RUN:** recon, a 2× read-back-verified 8 MB backup, the staged
image, an upload of the OpenIPC tools and an env **read** test, the vendor MAC, and then the printed
**U-Boot/TFTP recipe**. `--execute` is refused, because Linux `fw_setenv` cannot write the env (see
above). The camera would get the new kernel with the old bootargs/bootcmd. The OpenIPC V200
**userland is proven on hardware** (RAM test). The **boot from flash is unverified**.

Get the image (OpenIPC/firmware release `latest`):
`openipc.fh8856v200-nor-lite.tgz` → extract `uImage.fh8856v200` + `rootfs.squashfs.fh8856v200`;
from that build's rootfs also take `flashcp`, `libc.so` (musl loader), `fw_printenv` into the same
`--openipc-dir`.

```powershell
# DRY RUN: recon + verified backup + build + env read test + prints the U-Boot/TFTP recipe (writes nothing)
py -3.10 pb4\flash_openipc_pb4_v200.py --ip 10.2.1.251 --backup-dir D:\kamery\10.2.1.251\dryrun_pb4 --openipc-dir .\openipc_v200\flashdir
```

Then flash from the `U-Boot>` prompt with the printed recipe. It sets bootargs/bootcmd (with the
`sleep 3` recovery pause) and the original `ethaddr`, then runs `saveenv`, writes the kernel to
0x50000 and the rootfs to 0x250000, and erases rootfs_data 0x750000–0x800000. **Never erase below
0x50000**: that range holds U-Boot code (to 0x48380) and the env. Verified 2026-12-03 on
10.2.1.251: the dry run passed, `--execute` was refused, and nothing was written.
