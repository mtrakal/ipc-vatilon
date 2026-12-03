# PB1 (Fullhan FH8852 / FH8856 V100, IF56N) — OpenIPC status & notes

**Status: supported.** OpenIPC runs on this board today (`fh8856v100-nor-lite`); a working install
+ MAC-preserving migration script exist. This file records the board specifics and the real-world
majestic behaviour seen on it, plus a concrete GPIO correction.

### Already in OpenIPC/firmware (master)

- `br-ext-chip-fullhan/configs/fh8856v100_lite_defconfig`
- `br-ext-chip-fullhan/board/fh8852v100/fh8856v100.generic.config` (Linux 3.0.8)
- `general/package/fullhan-osdrv-fh8852v100/` — kmod `hevc.ko enc.ko isp.ko vpu.ko jpeg.ko
  media_process.ko rtvbus.ko vbus_ac.ko vmm.ko bgm.ko` (same set as our dump), ARC firmware
  `rtthread_arc_FH8856*.bin`.
- Note: the v100 osdrv `sensor/` dir does **not** list `libgc4653_mipi.so` (it has gc4623/gc4633/…).
  On this camera majestic loads `libgc4653_mipi.so` at runtime anyway (see #1610 log), so GC4653 is
  handled — but the gc4653 sensor lib/params live in the **v200** osdrv package if needed as a source.

## Hardware

| | |
| --- | --- |
| SoC | FH8852 / FH8856 **V100** (`/proc/cpuinfo` = `FH8852`) |
| Kernel | Linux **3.0.8** (uImage `Linux-3.0.8`, load/entry `0xA0008000`, ARM, uncompressed); ATAGS, no DTB |
| DRAM | 128 MiB — `mem=36M` + MMZ 90 MiB @ `0xA2400000` |
| Flash | 8 MB NOR, erase **4 KiB** |
| Sensor | GC4653 (MIPI), reset GPIO13; native 2560×1440, stock VPU configured up to `cap_0_3840_2160` (`support4k_on`) |
| ARC co-proc | `rtvbus.ko ra=0xa7e00000 fn=rtthread_arc_human_detect.bin fa=0xa7f00000` (human-detect) |

Stock `load_driver.sh` mem/VPU setup: `vmm.ko mmz=…,0xA2400000,90M`; `stm_2621440` (2.5 MB stream
buffer) for both `enc` and `hevc`; `usebfrm_0`.

## Partition layout (stock)

```
mtdparts=spi_flash:320K(uboot),2560K(kernel),4096K(appfs),832K(custom),320K(config),64K(data)
```
OpenIPC map in use: `spi_flash:256k(boot),64k(env),2048k(kernel),5120k(rootfs),-(rootfs_data)`.

## GPIO map (bench-confirmed)

Night-mode mapping verified on hardware — each pin was toggled and the result watched:

| GPIO | Function | Active |
| --- | --- | --- |
| 0 | IR-cut filter — **closing** coil (pulls the filter in for daylight) | — |
| 1 | IR-cut filter — **opening** coil (swings the filter out at night) | — |
| 7 | **Night illuminator** — the IR-LED (main night light) | on = HIGH |
| 11 | **White light** — a separate white lamp beside the illuminator | on = HIGH |
| 13 | sensor reset (also in `load_driver.sh`) | — |

This **matches OpenIPC/majestic's existing GPIO7/11 night config** — keep those pins (IR illuminator
on 7, white lamp on 11, both active-HIGH; IR-cut H-bridge coils on 0/1). **No photocell is wired**
(day/night is image-based — see below), so drop `lightSensorPin`/`lightMonitor`.

(GPIO20 appeared in an earlier exported-pin snapshot and an earlier draft of this file wrongly
called it the IR-LED — it does **not** drive any lamp; ignore it.)

## Day / night = image-based (no light sensor wired)

`/proc/driver/sadc` reports **Power down** and no light-responsive channel changes under cover vs
flashlight (verified in an earlier session across all 64 GPIOs + 8 ADC channels). So this SKU has
**no photoresistor** — day/night was image/luma-based on stock (`DayNightSource=IMAGE`). For
OpenIPC: use luma night mode, drop `lightSensorPin`, set `lightMonitor:false`.

## Known OpenIPC / majestic behaviour on this board (OpenIPC/firmware#1610)

- **H.265 on stream0 yields no RTSP parameter sets** (`vps/sps/pps len 0`): the HEVC channel inits
  but majestic never dequeues its frames (`/proc/driver/hevc`: `Encode Cnt 0`, HW idle). H.264
  works. Upstream majestic fix in progress; keep stream0 on H.264 until then.
- **Applying a pipeline setting (codec/res/fps) reboots the SoC**: majestic restarts in place and
  closes `/dev/watchdog`; the Fullhan `fh_wdt` driver does not honour the magic close
  (`fh_wdt: unexpected close, system will reboot soon`) → hard SoC reset. Independent of H.265.
  Workaround: disable majestic's watchdog, or expect one reboot per pipeline change.
- **Browser live view needs H.264**: browser WebRTC never offers HEVC, so keep a secondary
  (`video1`) H.264 channel for the Web UI / WebRTC.

## MAC preservation

Real MAC in `mtd4` `/tmp/etc/config/mac.conf`; env placeholder `10:20:30:40:50:60`. After flashing,
`fw_setenv ethaddr <mac>` to keep the DHCP IP (the migration script does this automatically).
