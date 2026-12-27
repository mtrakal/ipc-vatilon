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

## Network flashing without UART: vendor U-Boot `bootupdate` (HSBTUPV1)

The PB1's vendor U-Boot 2010.06 (V100, at flash 0x10000, 0x2D800 B, so it ends at 0x3D800) has the
same network flasher as the PB4's. The command `bootupdate` ("update firmware from network or
sd card") runs from the stock `bootcmd`. Reverse-engineered on 2026-12-03, compared function by
function with the PB4 U-Boot. Both have the same:
- magic `HSBTUPV1`
- UDP port **10088** (`0x2768`), with the camera's try broadcast to `255.255.255.255`
- commands 0–10 and the 0x30-byte header
- CRC32 (zlib) check, then a raw write from flash offset 0 that skips identical 64 KiB blocks

Struct offsets differ, logic is the same. One PB1-only detail: on the `server` packet it may set
an Ethernet address derived from the server IP (`f2:68:<ip>`). The PC tool answers with
broadcasts anyway. The protocol, its risks and the PC tool
[`tools/fh_bootupdate.py`](../tools/fh_bootupdate.py) are described in
[`pb4/OPENIPC_PORT.md`](../pb4/OPENIPC_PORT.md) (section "Network flashing without UART").

PB1 specifics:
- The env is the whole 64 KiB block at 0x40000, and U-Boot ends at 0x3D800. **Rewriting the env
  through `bootupdate` therefore does not touch U-Boot code** (unlike the PB4, where U-Boot runs
  into the env block).
- On OpenIPC the env is also writable from Linux (`fw_setenv`), so `bootupdate` is mainly the
  **UART-free recovery** path. It works only while `bootcmd` still starts with `bootupdate`, and
  the PC must be in the same L2 segment as the camera.
- **Precondition:** the factory product info at 0x7FF000 must survive. The migration script now keeps
  0x7F0000–0x7FFFFF and uses `640k(rootfs_data),64k(factory)`.
- The OpenIPC install guide and the older migration script set `bootcmd=sleep 3; sf probe 0; …`,
  which **drops** `bootupdate`. Put it back on an installed camera with:
  ```sh
  fw_setenv bootcmd 'bootupdate; sleep 3; sf probe 0; sf read 0xA1000000 0x50000 0x200000; bootm 0xA1000000'
  ```
  The migration script (`KEEP_BOOTUPDATE = True`) now writes this bootcmd. `bootupdate` costs ~3 s
  per boot. With OpenIPC's `mtdparts` it prints `found no image …`, finds no SD card and returns,
  and the `;` keeps the boot going. That is read from the code, not yet observed on a boot.
- Done on the PB1 at 10.0.1.49 (OpenIPC, vendor U-Boot) on 2026-12-03. The env was backed up
  first; after `fw_setenv` the env CRC was valid and the read-back `bootcmd` was the new one.
- **Live test after a reboot:** the camera boots normally with `bootupdate` at the front, but **sends
  no broadcast**. A listener on the same /24 (`tools/fh_bootupdate.py listen`) saw nothing, and the
  Windows firewall was off. The cause is in the U-Boot: `bootupdate` first needs the factory
  **product info at 0x7FF000** (magic `0x12345678`, with the factory MAC at +0x0C), else it prints
  `no product info` and returns. The stock PB1 dump has that block (MAC `f6:3a:80:15:e5:84`).
  OpenIPC's `rootfs_data` (to the end of the flash) erased it; the last 64 KiB now holds only a
  jffs2 cleanmarker. **Fixed the same day:**
  1. Backups: `env`, `rootfs_data` and the empty `factory` block.
  2. `fw_setenv bootargs` with `mtdparts=spi_flash:256k(boot),64k(env),2048k(kernel),5120k(rootfs),640k(rootfs_data),64k(factory)`,
     then a reboot. The overlay mounted fine at 640 KiB (244 KiB used).
  3. `flashcp` of 0x7F0000–0x7FFFFF from the camera's stock backup into mtd5 `factory`; the read-back was identical.
  4. A reboot: the listener received **3× `try`** (`product='IF56N'`, MAC `f6:3a:80:15:e5:84`), and OpenIPC
     came up normally.
- **No-op transfer test (2026-12-04), PASSED.** `tools/fh_bootupdate.py flash` sent the first
  64 KiB of a fresh boot-partition dump (`--size 0x10000 --camera-broadcast 10.0.1.255`, the subnet broadcast of the camera's /24), then the
  camera was rebooted. Full protocol: start, ready, 64/64 blocks acked, CRC OK, programming
  100 %, done. OpenIPC then booted. The flash was unchanged: identical blocks are skipped.

  For another PB1 already on OpenIPC, the same steps apply. Only restore the factory block from
  **that camera's own** stock backup: it carries its factory MAC.

## Unknown telnet password: open a passwordless root shell via `system_wapper` (UDP 6789)

Some Vatilon/ASECAM firmwares run `/usr/app/bin/system_wapper` at boot (started from `run.sh`,
right after `telnetd -p 2360 &`). It is an **unauthenticated command-execution service** listening
on **UDP port 6789**: one packet makes it run any shell command as root. So on these firmwares you
do not need the telnet password at all — you tell it to start a second `telnetd` with `/bin/sh` as
the login program and connect to that with no password.

- **It can be done at any time while the camera runs, not only during boot.** "On boot" only means
  the *daemon* `system_wapper` is launched then; it then listens on 6789 continuously. Send the
  packet whenever the camera is up — no reboot, no boot window.
- Firmware-version dependent. Reported working on V1.16.39-20250721, V1.17.37-20251230,
  V1.18.09-20260512 (skleeschulte's gist, 2026). Confirmed present on the **FH8852V201** dump too:
  `firmware/binaries/run.sh:72–75` starts `telnetd -p 2360 &` and then `/tmp/system_wapper &`.
- Packet (little-endian): `u32 async_flag` + `u32 capture_flag` + the command bytes + a NUL.
  `async_flag=1` (detached thread), `capture_flag=0` (no popen capture — needed for a daemon, else
  popen blocks on the held stdout pipe). It replies with a 4-byte little-endian status code.
- The tool (skleeschulte's `start_root_telnet.py`, verified by reading it, not yet run by us):
  ```python
  # sends to UDP 6789:
  cmd = b"/usr/sbin/telnetd -l /bin/sh -p 23 >/dev/null 2>&1 &"
  pkt = struct.pack("<II", 1, 0) + cmd + b"\x00"
  # then: telnet <camera> 23   -> root shell, no password
  ```
  https://gist.github.com/skleeschulte/82116601b1f4b7346eecf46ee9a0f343
- Stock telnet is already on **2360** (`telnetd -p 2360`), so you may not need a second telnetd at
  all if you learn the stock password; but when the password is unknown, this bypasses it.

Caveats:
- This is a remote root hole that **anyone on the same L2 network** can use just as easily. It is a
  reason to reflash to OpenIPC, not a feature to leave running.
- `telnetd -l /bin/sh` is a login-less shell. Our migration script expects the stock telnet login
  on 2360; to drive it from the script, you would adapt it to this shell (no login prompt), or just
  use the shell to run the `flashcp`/`fw_setenv` steps by hand.
- Once you have this root shell, you can read the camera's own flash for a real per-unit backup
  (unlike the `bootupdate`/`build-pb1` path below, which has none). That makes this the preferred
  route when the firmware supports it.

If the firmware has no `system_wapper` (older/other builds), fall back to `build-pb1` below.

## NOR layout: split vs. fixed-slot

OpenIPC changed the FH8856V100 flash layout. **Which one you install decides whether the camera can
ever `sysupgrade`.**

- **Split (OpenIPC release ≥ 2026-12-17, current).** One `firmware.bin` = a uImage with the squashfs
  straight after it, written at **0x50000**. The kernel finds both there and carves
  `kernel`/`rootfs`/`rootfs_data` out of everything up to the end of the flash. mtdparts has no fixed
  slots: `mtdparts=spi_flash:256k(boot),64k(env),-(firmware)`. `sysupgrade -k -r` upgrades this layout.
  Because `rootfs_data` now runs to the **last byte**, the **first boot overwrites the factory block** —
  after that the MAC lives only in env `ethaddr` (keep it set) and `bootupdate` recovery is gone.
- **Fixed-slot (OpenIPC build ≤ 2026-12-16, legacy).** Separate `kernel` @0x50000 and `rootfs`
  @0x250000, with a 64k `factory` partition at 0x7F0000 that survives. **The current `sysupgrade`
  refuses this layout.** The release no longer ships a fixed-slot tarball. A camera already installed
  this way is not stuck — move it with `migrate-pb1` (below).

## Install over stock without a telnet login (`build-pb1`)

For a stock PB1 whose telnet password is unknown (newer stock firmware) **and that has no
`system_wapper`**, use `bootupdate` instead of the migration script. This needs no login: the stock `bootcmd` already starts with `bootupdate`
(`bootcmd=bootupdate;sf probe 0;sf read 0xa1000000 0x50000 0x280000;bootm 0xa1000000`), and the
stock camera still has its factory block.

Why it keeps the camera's own MAC (while the block lasts): on a stock unit the factory block
0x7F0000–0x7FFFFF is the camera's own. Checked on V1.08.89: magic `0x12345678` at 0x7FF000, and the MAC
at +0xF00C is the same as the vendor `mac.conf`. `build-pb1` makes an image that **stops at 0x7F0000**,
so that block is never sent. The `try` packet in `listen` shows the same MAC. On the split layout the
block is overwritten on the first boot, so give the camera its MAC in `ethaddr` (`--mac`, or `listen`
then `fw_setenv`) **before** that happens.

```powershell
# 1. is bootupdate there? (passive) -- power-cycle the camera, note product IF56N + the MAC
py -3 tools\fh_bootupdate.py listen
# 2. image (SPLIT, current): any stock PB1 dump works as --backup (U-Boot + env are identical).
#    --mac writes ethaddr (recommended: the factory block won't survive the first boot).
py -3 tools\fh_bootupdate.py build-pb1 --backup <stock flash_8M.bin> --firmware <dir>\firmware.bin.fh8856v100 --mac <MAC from step 1> --out pb1_openipc.bin
# 3. send it, then power-cycle once more (U-Boot keeps the old env in RAM)
py -3 tools\fh_bootupdate.py flash --image pb1_openipc.bin --current <the same stock flash_8M.bin> --allow-env-block --mac <MAC from step 1> --camera-broadcast <subnet broadcast>
```

For a **legacy ≤ 12-16** build instead, pass `--uimage <…>\uImage.fh8856v100 --rootfs
<…>\rootfs.squashfs.fh8856v100` in place of `--firmware` (the tool then builds the fixed-slot image and
warns that `sysupgrade` will refuse it).

What the split image holds:
- 0x0–0x3FFFF: the vendor U-Boot, unchanged. The camera skips those blocks because they are identical.
- 0x40000: the stock env with the OpenIPC split `bootargs`/`bootcmd` (`bootupdate; sleep 3; …`,
  `mtdparts=…,-(firmware)`). The `10:20:30:40:50:60` placeholder `ethaddr` is dropped unless `--mac`.
- 0x50000: `firmware.bin` (uImage + squashfs).
- end of `firmware.bin` – 0x7EFFFF: erased, for a fresh `rootfs_data`. On stock that range holds the
  vendor `custom`/`config` jffs2.

The MAC: set it with `--mac` (strongly preferred on split). A nightly with OpenIPC/firmware#3082 can
take it from the factory block, but only until the first boot overwrites the block — on split, rely on
`ethaddr`.

Limits:
- There is no backup of the stock firmware.
- The PC must be in the same L2 segment as the camera.
- `--current` is the donor dump here. So the U-Boot check only proves that the image keeps the
  donor's U-Boot. If a newer stock firmware ever ships a different U-Boot, the camera would rewrite
  its U-Boot blocks with the donor's (~1 s, keep it powered).
- Tested offline (2026-12-27): with `--firmware`, length 0x7F0000, U-Boot 0x0–0x40000 byte-identical to
  stock, env CRC valid with the split mtdparts, `firmware.bin` byte-exact at 0x50000, tail erased; the
  legacy `--uimage/--rootfs` path still produces the fixed-slot image; `--mac`/`--no-bootupdate` and the
  error guards all behave. `firmware.bin` was synthesised (uImage ∥ squashfs) for the layout test. Not
  yet run on a camera.

## Move an installed fixed-slot camera to split (`migrate-pb1`)

A PB1 already running OpenIPC on the **fixed-slot** layout (installed 2026-12-03…12-16) is refused by
the current `sysupgrade`. It still has its factory block, so `bootupdate` works **one last time** to
move it to split. `migrate-pb1` builds that image from the camera's own dump: keeps its U-Boot and its
env `ethaddr` (its only MAC home after the move), rewrites the env to the split `bootargs`/`bootcmd`,
puts `firmware.bin` at 0x50000, leaves the rest erased.

```sh
# 1. on the camera, make sure ethaddr holds its real MAC (it has nowhere else to live after)
ssh root@<camera> "fw_printenv ethaddr"      # set it if missing: fw_setenv ethaddr <its MAC>
# 2. dump the camera (8388608 bytes)
ssh root@<camera> "cat /dev/mtd0 /dev/mtd1 /dev/mtd2 /dev/mtd3 /dev/mtd4 /dev/mtd5" > current.bin
```
```powershell
# 3. build the split image (refuses if the dump has no real ethaddr; pass --mac to override)
py -3 tools\fh_bootupdate.py migrate-pb1 --backup current.bin --firmware <dir>\firmware.bin.fh8856v100 --out migrate.bin
# 4. flash it, reboot, then power-cycle once after it is up
py -3 tools\fh_bootupdate.py flash --image migrate.bin --current current.bin --allow-env-block --camera-broadcast <subnet broadcast>
```
After that `sysupgrade -k -r` works like on any split camera. `bootupdate` recovery is gone once the
first boot overwrites the factory block. (This mirrors the maintainer's `migrate.py` from
OpenIPC/firmware#1610, folded into our tool; the maintainer verified the recipe on an emulated
FH8856V100.)

## Restore the factory block on an installed camera

For a PB1 that already runs OpenIPC but was installed with `-(rootfs_data)` (the wiki UART method,
or the migration script before 2026-12-03). There the last 64 KiB was erased, so `bootupdate`
returns at once (`no product info`). `retrofit_bootcmd.sh` warns `no 'factory' partition in
/proc/mtd` in that case. It only checks; it does not write the block.

**Which piece of the stock backup is it?** The stock **`mtd5.bin`** ("data", flash 0x7F0000–0x7FFFFF,
64 KiB) *is* the factory block: it sits exactly where the new `factory` partition goes. `flash_8M.bin`
is `mtd0.bin … mtd5.bin` joined in order (stock: mtd0 0x000000 320K, mtd1 0x050000 2560K, mtd2
0x2D0000 4096K, mtd3 0x6D0000 832K, mtd4 0x7A0000 320K, mtd5 0x7F0000 64K), so `mtd5.bin` = its last
64 KiB. Check it before writing. It must be 65536 bytes, have the magic `78 56 34 12` at 0xF000, and
**this camera's** MAC at 0xF00C:
```sh
hexdump -C -s 0xF000 -n 32 mtd5.bin
```
Prefer the camera's own backup: the block holds its factory MAC.

**No own backup? A block from this repo with your MAC works too.** The vendor U-Boot's `bootupdate`
checks **only the magic** at 0xF000 (verified in the disassembly). Nothing in the block carries a
checksum, and OpenIPC does not read it (it takes the MAC from env `ethaddr`). So take the stock
dump in this repo and write your camera's MAC into it with
[`tools/fh_bootupdate.py`](../tools/fh_bootupdate.py) `factory-block`:
```powershell
py -3 tools\fh_bootupdate.py factory-block --from pb1\mtd_complete\mtd5 --mac F6:3A:80:12:34:56 --out factory.bin
```
Use the MAC from `mac.conf`, the sticker, or `cat /sys/class/net/eth0/address` on stock firmware.
The tool:
- checks size and magic;
- also accepts a full 8 MB dump (it then takes the last 64 KiB);
- changes only the 6 MAC bytes;
- refuses the placeholder `10:20:30:40:50:60` and multicast MACs.

Then write `factory.bin` as `mtd5.bin` in the steps below.

What is in the block (compared across 3 units, two PB4s and a PB1):

| Offset | Content | Per unit? |
| --- | --- | --- |
| 0x0000–0x01FF | 512-byte record, looks encrypted (same 8-byte header `84 74 7c cc 3d 37 74 dc`) | **yes** |
| 0xF000 | magic `78 56 34 12`, the only thing `bootupdate` checks | no |
| 0xF004 | 4 bytes, meaning unknown | yes |
| 0xF008 | manufacturing time, unix seconds (e.g. `0x6683c338` = 2024-07-02) | yes |
| 0xF00C | **factory MAC**, 6 bytes, echoed as the camera ID in the `try` packet | yes |
| rest | `00` / `FF` | no |

**Caveat:** a borrowed block is fine for OpenIPC + `bootupdate`. Do **not** go back to the **stock**
firmware with it. The stock app probably reads the 512-byte per-unit record (device identity /
licence / cloud ID; not analysed), and two PB1s would then share one identity. If you have
the camera's own `mtd5.bin`, prefer it.


Steps (PB1: the env is writable from Linux; done this way on 10.0.1.49):
1. **Check that the last 64 KiB of the overlay is unused.** It should hold only a jffs2 cleanmarker
   `85 19 03 20 0c 00 00 00` or `ff`; back up `/overlay` if it holds data:
   ```sh
   df -k /overlay
   dd if=/dev/mtd4 bs=65536 skip=10 count=1 2>/dev/null | hexdump -C | head -4
   ```
2. **Shrink `rootfs_data`, add `factory`, reboot.** Then `cat /proc/mtd` must list
   `mtd5: 00010000 00010000 "factory"`:
   ```sh
   fw_setenv bootargs 'mem=29M console=ttyS0,115200 panic=20 root=/dev/mtdblock3 rootfstype=squashfs init=/init mtdparts=spi_flash:256k(boot),64k(env),2048k(kernel),5120k(rootfs),640k(rootfs_data),64k(factory)'
   reboot
   ```
3. **Write the block and check the MAC.** Copy it from the PC with a Linux/macOS shell or Windows
   `cmd.exe` (PowerShell 5 mangles binary redirection):
   ```sh
   ssh root@<camera> "cat > /tmp/factory.bin" < mtd5.bin
   ```
   Then on the camera:
   ```sh
   wc -c < /tmp/factory.bin                    # 65536
   flashcp -v /tmp/factory.bin /dev/mtd5
   dd if=/dev/mtd5 bs=1 skip=$((0xF00C)) count=6 2>/dev/null | hexdump -e '5/1 "%02x:" 1/1 "%02x\n"'
   ```
4. **Run `sh retrofit_bootcmd.sh`.** It should report `OK: factory product info present`. Then reboot.
5. *(optional)* **Confirm `bootupdate`.** On a PC in the same L2 segment, run
   `tools/fh_bootupdate.py listen` and reboot the camera. Expect three `try` lines with
   `product='IF56N'` and the camera's MAC.

**Whole stock firmware back over UART** (not needed for the steps above). From `U-Boot>`, TFTP the
whole `flash_8M.bin` (the PB1 has 128 MB RAM). Write everything **from 0x40000 up**: the stock
**env block** must go back too. Otherwise the stock kernel boots with OpenIPC's `bootargs`, where
`root=/dev/mtdblock3` under OpenIPC's `mtdparts` is 0x250000, inside the stock kernel partition, and
it finds no root filesystem. On the PB1 that block holds only the env (U-Boot code ends at 0x3D800),
so it is safe to write. **Never write below 0x40000** (U-Boot code):
```
tftp 0xa1000000 flash_8M.bin
sf probe 0; sf erase 0x40000 0x7c0000; sf write 0xa1040000 0x40000 0x7c0000
reset
```
(Corrected 2026-12-07. The earlier version started at 0x50000 and left OpenIPC's env in place;
thanks to openipc-ai in #1610.)
The PB4 is different: its env block also holds the end of the U-Boot code, so there use the
`bootupdate` way back in `pb4/OPENIPC_PORT.md` (step 7).
Derived from the layout, not yet run on a camera. Without UART, use `fh_bootupdate.py flash --image
flash_8M.bin --current <fresh dump> --allow-env-block` from the camera's L2 segment instead. On the
PB1 the env block holds only the env, no U-Boot code.
