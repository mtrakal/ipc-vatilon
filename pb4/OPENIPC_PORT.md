# PB4 (Fullhan FH8856 V200) — OpenIPC port / build handoff

Purpose: everything needed for **openipc-ai** to prepare and verify an OpenIPC build for this
board. Hardware facts below were read from live units (telnet recon) and from the flash dumps
(`load_driver.sh`, U-Boot env, uImage, appfs inventory). Three stock versions seen: **V1.14.10**,
**V1.13.23** (the dump already in this folder), **V1.11.78**.

## TL;DR — this is a board bring-up, not a SoC port

**To install, follow [How to install OpenIPC on a PB4](#how-to-install-openipc-on-a-pb4-current-procedure-2026-12-04)** (below).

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

## How to install OpenIPC on a PB4 (current procedure, 2026-12-04)

> **Status: DONE end to end on a PB4** (10.2.1.251, 2026-12-04): OpenIPC was installed over the
> network without UART, it boots from flash, and the original MAC and IP were restored. See
> [the result](#-first-flashed-pb4-openipc-installed-over-the-network-no-uart-1021251-2026-12-04).
> Done on **2 of 2 units** (10.2.1.251 on stock V1.11.78, 10.2.1.250 on V1.14.10). **Still do step 3
> (the no-op test) on each unit before anything that writes.**

The plan keeps the **vendor U-Boot**: it is never rewritten, and it is the recovery path.
OpenIPC's kernel and rootfs, plus a new env, are written by the vendor U-Boot's own network
flasher `bootupdate`. The same path restores the stock firmware if OpenIPC does not come up. No
UART is needed. (The UART/TFTP alternative is at the end.)

### What you need

| What | Why / where |
| --- | --- |
| A PC **in the same L2 segment** (same switch/VLAN) as the camera, with **Python 3** | `bootupdate` talks by limited broadcast (UDP 10088), which is not routed or sent over a VPN. Any OS; Windows, Linux, a Raspberry Pi… |
| [`tools/fh_bootupdate.py`](../tools/fh_bootupdate.py) | Network flasher (`listen`, `flash`, `build-pb4`), standard library only |
| [`pb4/flash_openipc_pb4_v200.py`](flash_openipc_pb4_v200.py) + **ncat** (Nmap) on the PC | Dry run: a verified 8 MB backup over the stock telnet, an env read test, the vendor MAC, and the UART recipe. It never writes |
| `openipc.fh8856v200-nor-lite.tgz` from OpenIPC/firmware release `latest` | `uImage.fh8856v200`, `rootfs.squashfs.fh8856v200` |
| From that rootfs (open the squashfs, e.g. with 7-Zip or `unsquashfs`) | **`bin/busybox` saved as `flashcp`**, `usr/sbin/fw_printenv`, `lib/libc.so` (musl loader), all in the same `--openipc-dir`. See the note below the table as the two images |
| Stock telnet `:2360`, `root` / `ipc@hs66` | The dry run reads the flash through it |
| A way to **power-cycle** the camera (PoE switch port, injector) | Needed once after each `bootupdate` transfer that changes the env |
| *(optional)* UART adapter + the board's UART pads | Second line of recovery; UART pads on the PB4 not yet documented |
| *(optional)* SPI programmer (CH341A + SOIC8 clip) | Only if the bootloader itself is ever damaged; this procedure does not touch it |

`flashcp` and `ld-musl-arm.so.1` in the rootfs are **symlinks**: `usr/sbin/flashcp` → `/bin/busybox`, and `lib/ld-musl-arm.so.1` → `libc.so`. Extracted on Windows they become empty files, so copy **`bin/busybox` and save it as `flashcp`**. Busybox picks the applet from the file name; the scripts also link `/tmp/watchdog` to it for the watchdog applet. `usr/sbin/fw_printenv` and `lib/libc.so` are real files.

**`--openipc-dir` layout** (one flat folder, exactly these names; the same layout is in the script header):
```
<openipc-dir>/
  uImage.fh8856v200            <- from openipc.fh8856v200-nor-lite.tgz (.md5sum files may stay)
  rootfs.squashfs.fh8856v200   <- from openipc.fh8856v200-nor-lite.tgz
  flashcp                      <- rootfs bin/busybox, renamed
  fw_printenv                  <- rootfs usr/sbin/fw_printenv
  libc.so                      <- rootfs lib/libc.so
  fw_env.config                (written by the script)
```
Prepare it on Windows (`tar` is built in, 7-Zip reads squashfs). Tested; the result is
byte-identical to the files used so far:
```powershell
tar -xzf openipc.fh8856v200-nor-lite.tgz -C <openipc-dir>
& "C:\Program Files\7-Zip\7z.exe" e <openipc-dir>\rootfs.squashfs.fh8856v200 -o<openipc-dir> bin/busybox usr/sbin/fw_printenv lib/libc.so
Rename-Item <openipc-dir>\busybox flashcp
```
On Linux: `tar -xzf … -C D; unsquashfs -d R D/rootfs.squashfs.fh8856v200; cp R/bin/busybox D/flashcp;
cp R/usr/sbin/fw_printenv R/lib/libc.so D/`.

**`--backup-dir` output** (one folder per camera; keep it):
- `flash_8M.bin`: the full flash, read twice and compared;
- `mtd0.bin` … `mtd5.bin`: the vendor partitions;
- `vendor_mac.txt`;
- `stage/mtdN_new.bin`: the built slices.

Placeholders below: `<ip>` is the camera, `<bk>` is a backup folder **per camera**, and
`<bcast>` is the **subnet broadcast address of the camera's LAN** (`--camera-broadcast`): for a
camera at `10.2.1.251` with mask `255.255.255.0` it is `10.2.1.255`; with `/16` it would be
`10.2.255.255`. Find the mask with `ipconfig` on the PC in that LAN. It is neither the camera's IP
nor the PC's: in U-Boot the camera has no IP (it sends from `0.0.0.0`) and accepts any destination,
and the subnet broadcast makes Windows send through the network card of that LAN.

### 1. Dry run: verified backup (writes nothing)

```powershell
py -3 pb4\flash_openipc_pb4_v200.py --ip <ip> --openipc-dir <openipc-dir> --backup-dir <bk>
```
This produces:
- `<bk>\flash_8M.bin`: the full flash, read twice and compared;
- `<bk>\vendor_mac.txt`: the camera's MAC from `mac.conf`;
- an env read check;
- the UART recipe (printed).

**Keep `<bk>`.** It is the only copy of this camera's factory block (product info + factory MAC) and
its stock firmware. Never use another camera's backup for this one.

### 2. Optional: see the camera's broadcast

```powershell
py -3 tools\fh_bootupdate.py listen
```
Then reboot the camera (telnet: `reboot`). Within about 15 s you should see three
`cmd=0(try) product='PB'` lines with the camera's MAC. If nothing arrives, the PC is not in the
same L2 segment. Stop and fix that first.

### 3. No-op test of `bootupdate` on the stock camera (writes nothing)

The stock `bootcmd` already starts with `bootupdate`, and the stock flash has the factory block.
Start the tool, then reboot the camera:

```powershell
py -3 tools\fh_bootupdate.py flash --image <bk>\flash_8M.bin --current <bk>\flash_8M.bin --size 0x10000 --camera-broadcast <bcast>
```
This sends the first 64 KiB, identical to the flash. Expected:
`start → ready → 64/64 → finish → program 100% → DONE`, then the camera boots the stock firmware
as usual. **Only when this passes do you know that network recovery works on this PB4.**

**Passed on the PB4 10.2.1.251 (2026-12-04)**, from a PC in the same /24 with `--camera-broadcast 10.2.1.255`:
- the camera sent its `try` from `0.0.0.0` with `product='PB'` and its factory MAC `f6:80:00:06:84:a3`;
- the transfer ran: start → ready → 64/64 blocks in 6.7 s → CRC `28da60ab` accepted → program 100 % → DONE;
- the camera then booted the stock firmware (`ipcam` running);
- mtd0 (U-Boot + env) was byte-identical to the stock dump afterwards.

### 4. Build the OpenIPC image

```powershell
py -3 tools\fh_bootupdate.py build-pb4 --backup <bk>\flash_8M.bin --uimage <openipc-dir>\uImage.fh8856v200 --rootfs <openipc-dir>\rootfs.squashfs.fh8856v200 --mac <MAC from vendor_mac.txt> --out <bk>\pb4_openipc.bin
```
The 8 MB image keeps the vendor U-Boot byte for byte and rewrites the env at 0x4F000:
- `bootargs` with `mem=36M` and `mtdparts=spi0.0:256k(boot),64k(env),2048k(kernel),5120k(rootfs),640k(rootfs_data),64k(factory)`;
- `bootcmd=bootupdate; sleep 3; sf probe 0; sf read 0xA1000000 0x50000 0x200000; bootm 0xA1000000`;
- `ethaddr` = the vendor MAC.

It also puts OpenIPC's kernel at 0x50000 and rootfs at 0x250000, leaves an empty `rootfs_data`,
and keeps the **factory block 0x7F0000–0x7FFFFF**. The printed env is what the camera will boot
with.

#### 4b. Split NOR layout (`--firmware`) and `migrate-pb4`

Same story as the PB1 (see `pb1/OPENIPC_PORT.md`): newer OpenIPC builds ship **one
`firmware.bin`** (a uImage with the squashfs straight after it, written at 0x50000) instead of a
separate `uImage` + `rootfs.squashfs`, with `mtdparts=spi0.0:256k(boot),64k(env),-(firmware)` and
`root=/dev/mtdblock3`. The kernel carves kernel/rootfs/rootfs_data out of everything to the end of
flash, so the **first boot overwrites the factory block at 0x7F0000** and `bootupdate` recovery is
gone after it. Only this layout can `sysupgrade -k -r`; the current `sysupgrade` refuses the
fixed-slot layout above.

```powershell
# install over stock (split): --firmware instead of --uimage/--rootfs; --mac is REQUIRED
py -3 tools\fh_bootupdate.py build-pb4 --backup <bk>\flash_8M.bin --firmware <openipc-dir>\firmware.bin.fh8856v200 --mac <MAC from vendor_mac.txt> --out <bk>\pb4_openipc.bin
# move an already-flashed fixed-slot OpenIPC PB4 to split (keeps its env ethaddr, or pass --mac)
py -3 tools\fh_bootupdate.py migrate-pb4 --backup <this camera's 8 MB dump> --firmware <openipc-dir>\firmware.bin.fh8856v200 --out <bk>\pb4_split.bin
```
Then flash it exactly as in [step 5](#5-flash-it) (`flash --allow-env-block`).

> **⚠️ PB4-only: `--mac` is mandatory for split, with no second chance.** On the V200 Linux
> **cannot `fw_setenv`** (4 KiB unaligned env at 0x4F000, 64 KiB-only erase — see the write-test
> section). On the split layout the factory block is overwritten on the first boot, so after that
> the MAC lives **only** in env `ethaddr`, which Linux cannot change and `bootupdate` can no longer
> reach. So the real MAC must be baked into the env now: `build-pb4 --firmware` and `migrate-pb4`
> **require** `--mac` (migrate accepts an already-real `ethaddr` in the dump instead). Get it wrong
> and the camera is stuck on a random `02:` MAC until a UART/SPI fix. The fixed-slot layout above
> does not have this problem (OpenIPC reads the surviving factory block), which is why it stays the
> documented default until the FH8856V200 release is confirmed split-only.

**Not yet re-run on PB4 hardware.** The 2/2 flashed installs above used the fixed-slot `build-pb4`.
The split/migrate builders are byte-verified offline against both PB4 dumps (`10.2.1.251`,
`10.2.1.250`) but no split image has been sent to a PB4 yet — treat the first unit as sacrificial,
and confirm the OpenIPC FH8856V200 release actually ships `firmware.bin.fh8856v200` first.

### 5. Flash it

Start the tool, then reboot the camera:

```powershell
py -3 tools\fh_bootupdate.py flash --image <bk>\pb4_openipc.bin --current <bk>\flash_8M.bin --allow-env-block --camera-broadcast <bcast>
```
- The tool prints how many 64 KiB blocks change and asks you to type `FLASH`.
- It refuses an image that would touch the U-Boot code, or would drop the factory block.
- The data takes from about 30 s to a few minutes; on the first PB4 it took 704 s, because the
  camera acks each 1 KiB block. Then the camera compares, erases and writes. **Do not cut power until
  `DONE`.** The env block 0x40000–0x4FFFF also holds the end of the U-Boot code, and a power loss
  during its ~1 s write would need the SPI programmer.
- **After `DONE`, power-cycle the camera once.** The running U-Boot still has the old env in RAM, so
  without a power cycle it starts the new kernel with the stock `bootargs` and hangs.

### 6. First boot and checks

OpenIPC takes DHCP. **On the first boot it has a different MAC, and so another IP**:
- OpenIPC cannot read the vendor env yet, so `check_mac` generates a `02:…` address and stores it
  in `/etc/ethaddr`;
- find the camera in the DHCP leases, or scan for SSH (`dropbear`).

Log in with `ssh root@<ip>` (default password `12345`) and **change the password** in the web UI
(`/setup.html`) or with `passwd`. Then create the read-only env config and reboot. After that,
`check_mac` takes `ethaddr` from the env (it wins over `/etc/ethaddr`) and the camera comes back
with its original MAC and IP:

```sh
echo '/dev/mtd1 0xF000 0x1000 0x1000' > /etc/fw_env.config
fw_printenv ethaddr             # the vendor MAC
reboot
```

Checks:

```sh
dmesg | grep cmdlinepart        # "... partitions found on MTD device spi0.0"
cat /proc/mtd                   # boot, env, kernel, rootfs, rootfs_data, factory
cat /proc/cmdline               # mem=36M ... 640k(rootfs_data),64k(factory)
cat /sys/class/net/eth0/address # the vendor MAC (after the reboot)
fw_printenv bootcmd             # bootupdate; sleep 3; ...
dd if=/dev/mtd5 bs=4096 skip=15 count=1 2>/dev/null | hexdump -n4 -e '1/4 "%08x\n"'   # 12345678
```
**Never** point `fw_env.config` at `/dev/mtd1 0x0 0x10000`: that block holds the end of the U-Boot
code. `fw_setenv` on this env fails harmlessly (EINVAL); change the env with another
`build-pb4` + `flash`, or over UART.

Then configure majestic:
- IR-cut: `cli -s .nightMode.irCutPin1 1` and `cli -s .nightMode.irCutPin2 0`.
- IR/white lamps are on PWM2/PWM3, which majestic cannot drive yet.
- Change codec/pipeline settings with `cli -s …`, not the WebUI; see the watchdog note in "Findings".

### 7. If OpenIPC does not come up: back to stock over the network

U-Boot and the env are intact, so `bootupdate` still runs at every power-on. Start the tool, then
power-cycle the camera:

```powershell
py -3 tools\fh_bootupdate.py flash --image <bk>\flash_8M.bin --current <bk>\pb4_openipc.bin --allow-env-block --camera-broadcast <bcast>
```
- `--image` is the stock backup.
- `--current` is **what is in flash now** (the image from step 4). Only blocks below 0x50000 are
  compared, and only the env block differs, which `--allow-env-block` permits.
- After `DONE`, power-cycle again. The camera boots the stock firmware with its own MAC and
  settings.

The same command is the deliberate way back to stock at any later time. Use the image that was
last flashed as `--current`.

### What this cannot recover

The vendor U-Boot (0x0–0x48380) must stay intact:
- **No OpenIPC U-Boot**, and nothing writing below 0x40000.
- The env must keep a valid CRC and its `bootupdate;`. With a corrupted env, U-Boot falls back to
  its built-in env, which has no `bootupdate`, and only UART helps.
- The factory block must stay in place: without it `bootupdate` returns at once.

Details and the protocol: "Network flashing without UART" below.

### Alternative: UART + U-Boot TFTP

The dry run prints a recipe for the `U-Boot>` prompt: press Ctrl-C repeatedly from power-on, then
`setenv`/`saveenv`, `tftp` and `sf write`. It writes the same layout, including
`bootcmd=bootupdate; sleep 3; …`, and erases only `rootfs_data` (`sf erase 0x750000 0xa0000`).
Afterwards do step 6.

### UART recovery WITHOUT ethernet: the vendor U-Boot has `loady`/`loadb` (2026-12-28)

This matters for the **split layout**, where `bootupdate` is gone after the first boot and UART
becomes the only no-chip-clip recovery. The TFTP recipe above needs U-Boot ethernet, and on the
PB4's internal EPHY that is **unproven** (see the OpenIPC-U-Boot EPHY note below, u-boot#115). So the
question is whether the camera can be recovered over the **serial line alone**.

**Yes.** The vendor U-Boot 2010.06 in our mtd0 has the serial-download commands compiled in —
confirmed by the command strings in the dump (`10.2.1.251/flash_full.bin[0:0x50000]`, 2026-12-28):

- `loady` — *"load binary file over serial line (ymodem mode)"*, with the
  `## Ready for binary (ymodem) download to 0x%08lX at %d bps…` prompt;
- `loadb` — kermit mode; `loads` — S-Record;
- a baudrate switch (`## Switch baudrate to %d bps …`) to speed the transfer up;
- plus `sf probe/read/write/erase` and `setenv`/`saveenv`/`printenv`.

So even if `tftp` does not work on the EPHY, a broken kernel/rootfs on a **split** camera is
recoverable with nothing but the TTL UART (no SPI clip), as long as the U-Boot code itself is intact
(our builders never write below 0x50000). Ctrl-C into the prompt during `bootupdate`/`sleep 3`, then:

```
loady 0xa1000000                 # on the PC: send the image by ymodem (minicom Ctrl-A S; or sb/sx, tio)
sf probe 0
sf erase 0x50000 0x7a0000        # the firmware area (adjust to what you are writing)
sf write 0xa1000000 0x50000 <size from loady's "## Total Size">
reset
```
At 115200 the transfer is ~10 KB/s (≈3 min for a ~1.9 MB kernel, ≈10 min for a ~6 MB firmware);
raise the baudrate first to speed it up. To go back to stock instead, `loady` the stock `flash_8M.bin`
and `sf write` it from 0x0 (but then also keep below 0x50000 identical — easier to send only the
partitions that changed).

**Caveats, still honest:**
- **The UART pad location on the PB4 is not documented yet** (open items #1/#7 below). Find it once;
  until then this path is on paper. `loady` being in the binary is proven; a real serial transfer on
  this silicon has not been run here.
- **Validate it on a camera that is still fixed-slot** (so `bootupdate` still protects you): find the
  pads, Ctrl-C to the prompt, `loady` a small blob into RAM at `0xa1000000` **without** any `sf write`,
  and confirm it arrives. Only then trust UART as the backstop and go split.
- The one thing this cannot fix is a **dead U-Boot** (power loss during the ~1 s env-block write). That
  needs an SPI programmer and is independent of fixed-slot vs split — mitigate with stable PoE power.

**Why UART is the recovery path on split (and not a kept `bootupdate`).** `bootupdate` needs the
factory block at `0x7F0000`, and on the split layout that block is permanently lost on the first
boot — this cannot be avoided by layout tricks. Checked in the OpenIPC kernel source
(`drivers/mtd/split_layout.c`, [OpenIPC/linux#554](https://github.com/OpenIPC/linux/pull/554) /
[#559](https://github.com/OpenIPC/linux/pull/559)): `rootfs_data` is registered as
`offset = data; size = master->size - data`, i.e. **hard-coded to the physical end of the flash**,
not to the end of the `firmware`/`rootfs` parent. There is no cap, no reserved-tail option, and the
cmdline `mtdparts=` is ignored except for the `firmware` start offset and `env` — so neither a
bounded `mtdparts` nor writing the factory bytes into the end of the live `rootfs_data` jffs2 overlay
keeps `bootupdate` alive (the overlay's GC overwrites them). Reserving the last 64 KiB as a `factory`
partition would need a few-line patch to `split_layout.c` (that file is byte-identical across all the
split branches) **plus carrying a kernel fork and re-checking `sysupgrade`** — not worth it for a
couple of cameras. **Decision: go split, use UART + `loady` as the durable no-open recovery.** If the
no-open ideal ever matters, the clean route is an upstream RFE to openipc-ai for an optional
reserved-tail in `split_layout.c`, argued for the Fullhan case (vendor U-Boot is kept, so
`bootupdate` is the only tool-free recovery).

## ✅ FIRST FLASHED PB4: OpenIPC installed over the network, no UART (10.2.1.251, 2026-12-04)

The whole procedure below ran end to end on a stock PB4 (FH8856V200, BY25Q64AS, GC4653, stock
V1.11.78 / `appfs=11178`). The vendor U-Boot was kept and nothing was soldered or opened. The PC was on the same /24
and ran `tools/fh_bootupdate.py`.

| Step | Result |
| --- | --- |
| 1. Dry run | verified 8 MB backup, vendor MAC `f6:80:00:06:84:a3` |
| 3. No-op `bootupdate` test | start → ready → 64/64 → CRC OK → program 100 % → DONE; stock booted on, mtd0 unchanged |
| 4. `build-pb4` | env at 0x4F000: `mem=36M`, `mtdparts=spi0.0:…,640k(rootfs_data),64k(factory)`, `bootcmd=bootupdate; sleep 3; …`, `ethaddr` |
| 5. `flash --allow-env-block` | `123 of 128` blocks changed (0x40000 env block + 0x50000–0x7E0000; U-Boot code and the factory block untouched). 8192 × 1 KiB blocks sent in 704 s on that PC (the camera acks each block). CRC `d9a7fc9c` accepted, programming 1 % → 100 %, **DONE** |
| power cycle | **OpenIPC booted from flash**, image streaming, web UI up |
| first boot | DHCP gave a new IP (10.2.1.169): `check_mac` could not read the env yet, generated `02:28:87:db:d8:27` and stored it in `/etc/ethaddr` |
| 6. `/etc/fw_env.config` (`/dev/mtd1 0xF000 0x1000 0x1000`) + reboot | `fw_printenv ethaddr` = `F6:80:00:06:84:A3`, which `check_mac` prefers over `/etc/ethaddr`. **Original MAC and IP (10.2.1.251) back** |

Checked on the running OpenIPC:
- `6 cmdlinepart partitions found on MTD device spi0.0`, so the OpenIPC kernel also names the flash
  `spi0.0`;
- `/proc/mtd`: `boot`, `env`, `kernel`, `rootfs`, `rootfs_data` (640 KiB, overlay 204 KiB used),
  `factory`;
- `/proc/cmdline` matches the env;
- VMM zone `0xA2400000`, 64 MiB (#2821 sizing from `mem=36M` on 1024 Mbit);
- `found fh internel phy`;
- majestic running;
- **mtd5 `factory` byte-identical to the stock factory block** (magic `0x12345678`, factory MAC at
  +0x0C);
- `bootcmd=bootupdate; sleep 3; …`, so **`bootupdate` network recovery stays available**.

**Second PB4 (10.2.1.250, stock V1.14.10 / `appfs=11410`), same day: same result.** The same vendor
U-Boot (mtd0 byte-identical to the first unit) and the same procedure:
- the image was built from **that camera's own** backup;
- OpenIPC booted from flash;
- the first boot had a temporary `02:…` MAC; after `/etc/fw_env.config` + reboot it was back on
  its factory MAC `e8:b7:23:01:13:7b` and IP;
- the factory block was intact, and `bootcmd` kept `bootupdate`.

2 of 2 PB4s flashed, across two stock firmware versions (V1.11.78, V1.14.10).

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
**proven to work on this hardware**. The boot path has since been proven too: see the flashed
install above. What is still open is the **GPIO/PWM lamp map**.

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
mtd5 0x7F0000 0x010000  data    (factory "product info" at 0x7FF000: magic 0x12345678, the FACTORY MAC at +0x0C;
                                 required by U-Boot `bootupdate`, see "Network flashing without UART")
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
  `10:20:30:40:50:60` before #3002, then `02:26:C8:…`.) **Seen on the PB4:** its first boot got
  `02:28:87:db:d8:27` (stored in `/etc/ethaddr`); after the config above and a reboot it was back on
  the vendor MAC.
- **OpenIPC U-Boot** (see below). The env is a normal 64 KiB block, so `fw_setenv ethaddr <mac>`
  from Linux works, as on the PB1.

## Open items for openipc-ai

1. **UART boot capture** (power-on → prompt) + board photo to locate the UART pads.
2. **GPIO/lamp map**: IR-cut GPIO0/1 and the lamps on PWM2/PWM3 are reported from another owner's
   PB4 (see the GPIO table). Still to do: confirm on our units which PWM is IR and which is white,
   whether GPIO2/3/26/39/40 do anything, and get PWM lamp support into majestic.
3. ~~Verify the build brings up the GC4653~~ — **DONE on live HW (RAM test, see the VERIFIED
   section):** majestic auto-detects `gc4653_i2c` at 2560×1440@25 with the full ISP/VPU/encoder and
   RTSP on :554. **Boot from flash: DONE too** (2026-12-04, see the flashed-install result).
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
   - **Confirmed on the flashed PB4 (2026-12-04):** `6 cmdlinepart partitions found on MTD device
     spi0.0` with the OpenIPC kernel.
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
   from Linux the V200 flash is UART-only. Alternatively, the env can be written over the network
   by the vendor U-Boot's `bootupdate` (see the section below). The script's dry run reads the env (sector 0x1000) to confirm the
   location. Still bench-confirm the boot. **UART recovery does NOT depend on U-Boot ethernet:** the
   vendor U-Boot has `loady`/`loadb` (serial download), confirmed in the dump — see
   [UART recovery WITHOUT ethernet](#uart-recovery-without-ethernet-the-vendor-u-boot-has-loadyloadb-2026-12-28).
   So a split camera (no `bootupdate` after the first boot) is still recoverable with the TTL UART
   alone, no SPI clip, as long as the U-Boot code is intact.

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

## Network flashing without UART: vendor U-Boot `bootupdate` (HSBTUPV1)

Reverse-engineered on 2026-12-03 from the vendor U-Boot 2010.06 in our mtd0 (identical on
10.2.1.251 and 10.2.1.250). The same protocol is in the PB1's V100 U-Boot (see `pb1/OPENIPC_PORT.md`).
**Verified live on a PB1 (2026-12-04):** the broadcasts arrive, an unanswered `bootupdate` boots
on, and a full **no-op transfer** completed with `tools/fh_bootupdate.py flash`: the first 64 KiB,
identical to the flash. The camera answered start → ready → 64 acked blocks → CRC accepted →
programming 100 % → done, then booted OpenIPC normally. The boot partition was byte-identical
afterwards. **The same no-op test also passed on a PB4** (10.2.1.251, 2026-12-04): stock firmware
booted on, and mtd0 was unchanged. **A real transfer has run too: the OpenIPC install on that PB4**
(8 MB image, 123 blocks written including the env block, CRC accepted, done), after which OpenIPC
booted from flash. See the flashed-install result above.

The stock `bootcmd` starts with `bootupdate`, the command "update firmware from network or sd
card". The network part:

1. At every boot the U-Boot sends a UDP **broadcast** to `255.255.255.255:10088`, from source IP
   `0.0.0.0` (seen live on the PB1; it does not load `ipaddr`) and a random port above 1023. It tries 3 times, 1 s apart.
   With no answer it prints `net update try timeout` and the bootcmd continues. This is the
   ~3 s pause where Ctrl-C stops the stock boot.
2. Packet: a 0x30-byte header, then the payload.

   | Offset | Content |
   | --- | --- |
   | `0x00` | magic `HSBTUPV1` |
   | `0x08` | 16-byte camera ID: MAC first, then bytes from the product info; the server must echo it, or the camera drops the packet as `not my packet` |
   | `0x18` | image version |
   | `0x28` | command, u32 LE |
   | `0x2C` | payload length, u32 LE |
   | `0x30` | payload |

3. Exchange:

   | Cmd | From | Payload |
   | --- | --- | --- |
   | 0 try | camera | `product` env (`PB`) |
   | 1 server | PC | 10 B: server IP, reply IP, reply port (BE) |
   | 2 start | camera | – |
   | 3 size | PC | image size (multiple of 64 KiB, ≤ 8 MB, ≤ flash), block size |
   | 4 ready | camera | – |
   | 5 data | PC | index (u32) + one block, stored at `0xA1000000 + index*block` |
   | 6 ack | camera | index |
   | 7 finish | PC | CRC32 (zlib) of the image + flags (bit1 erase vendor `config`, bit2 `custom`) |
   | 8 bad CRC | camera | – (nothing written) |
   | 9 progress | camera | percent, 100 |
   | 10 done | camera | – |

   Each step must come within about 3 s; the camera's timer restarts on every valid packet.
4. **Write:** only after the CRC matches. The image is written **raw from flash offset 0**, in 64
   KiB blocks. **Each block is first compared with the flash and skipped if identical**, then
   erased and written. No header, encryption or signature. CRC32 = `zlib.crc32`, checked against
   the vendor's own `WROK` image-info blocks.
5. The SD-card path (`PB_update.rom` / `PB_recovery.rom` with a `HUFH` header) is separate and
   irrelevant here: the PB4 has no SD slot.

**Precondition (found on the live PB1, 2026-12-03): the factory product info must be in flash.**
Before any network step, `bootupdate` reads 0x7F0000–0x7FFFFF (vendor `data`/mtd5) and needs the
magic `0x12345678` at **0x7FF000**. Without it, it prints `no product info` and **returns without
sending anything**. That block is present in every stock dump (both PB4s and the PB1). It holds:

| Offset | Content |
| --- | --- |
| `+0x00` | magic |
| `+0x04` | 4 bytes |
| `+0x08` | 4 bytes |
| `+0x0C` | **the camera's factory MAC** (6 bytes, same as `mac.conf`) |

**The usual OpenIPC install erases it.** `rootfs_data` covers 0x750000 to the end of the flash, and
the recipe runs `sf erase 0x750000 0xb0000`. Test on the PB1 at 10.0.1.49 (OpenIPC,
`bootcmd=bootupdate; sleep 3; …`, listener on the same /24):
- the camera rebooted and came up fine, so `bootupdate` does not block the boot;
- **no broadcast arrived**: 0x7FF000 there is erased, and the last 64 KiB block holds only a jffs2
  cleanmarker of the overlay.

**For `bootupdate` to keep working after OpenIPC:**
- the last 64 KiB (0x7F0000–0x7FFFFF) must keep the vendor data block;
- `mtdparts` must end `rootfs_data` before it, for example
  `…,5120k(rootfs),640k(rootfs_data),64k(factory)` (rootfs_data 0x750000–0x7EFFFF).

**Done** (2026-12-03):
- PB1/PB4 scripts and `build-pb4`: `mtdparts=…,640k(rootfs_data),64k(factory)`; the image keeps
  0x7F0000–0x7FFFFF from the backup and `verify_readback` checks it.
- The PB4 UART recipe erases only `sf erase 0x750000 0xa0000`.
- `fh_bootupdate.py flash` refuses an image that would erase the product info.

**Verified live on the PB1 at 10.0.1.49**, after:
1. a new `mtdparts` (the overlay's last block held only a cleanmarker; usage 244 of 640 KiB);
2. a reboot;
3. `flashcp` of the factory block from its stock backup into the new `factory` mtd5.

At the next boot the listener on the same /24 received **three `try` packets** (`product='IF56N'`,
factory MAC), 1 s apart, about 14 s after `reboot`. The camera then booted OpenIPC normally:
majestic ran, and IP and MAC were unchanged.

**What it means:**
- **The env can be written over the network.** Build an 8 MB image with the env at 0x4F000
  rewritten (`tools/fh_bootupdate.py build-pb4`) and send it. The camera rewrites the env block
  and the changed kernel/rootfs blocks; the U-Boot code blocks are identical and skipped.
- **Risk:** block 0x40000–0x4FFFF holds the U-Boot tail (to 0x48380) *and* the env, so changing
  the env rewrites that whole block. A power loss in that ~1 s needs an SPI programmer; the
  vendor's own update has the same risk. Everything else is recoverable by the same path.
- **After a transfer that changed the env, power-cycle once.** The running U-Boot still holds
  the old env in RAM, so it boots the new kernel with the old bootargs (OpenIPC kernel with
  `root=/dev/mtdblock2`, a panic with no `panic=`). The next boot reads the new env.
- **UART-free recovery stays possible if `bootcmd` keeps `bootupdate`.** The scripts now write
  `bootupdate; sleep 3; sf probe 0; …`: network recovery first, then the Ctrl-C pause for UART.
  With OpenIPC's `mtdparts` (no `appfs`), `bootupdate` prints `found no image …`, tries the absent
  SD card, and returns. The `;` makes the bootcmd go on, so boot is ~3 s slower and otherwise
  unchanged (confirmed on the PB1: with no server it boots normally).
- **Same L2 segment required.** The try is a limited broadcast. The PC (or any box with Python 3)
  must sit on the camera's switch/VLAN; a routed/VPN path will not see it. The tool answers with
  broadcasts too (reply IP `255.255.255.255`), so the PC's own IP does not matter.
- **Security:** anyone on that L2 segment can reflash a camera at boot this way, as with stock.

**Tool: [`tools/fh_bootupdate.py`](../tools/fh_bootupdate.py)** (standard library only):
```powershell
# 1) passive: see the camera's broadcast at boot (answers nothing), then `reboot` the camera
py -3 tools\fh_bootupdate.py listen --bind <PC IP in the camera LAN>
# 2) no-op end-to-end test: first 64 KiB, identical to the flash -> CRC ok, nothing written
py -3 tools\fh_bootupdate.py flash --image <fresh dump> --current <fresh dump> --size 0x10000 --camera-broadcast <subnet broadcast, e.g. 10.0.1.255>
# 3) OpenIPC image with the env rewritten (vendor U-Boot kept) and its transfer
py -3 tools\fh_bootupdate.py build-pb4 --backup <fresh dump> --uimage uImage.fh8856v200 --rootfs rootfs.squashfs.fh8856v200 --mac <mac.conf> --out pb4_openipc.bin
py -3 tools\fh_bootupdate.py flash --image pb4_openipc.bin --current <fresh dump> --allow-env-block --bind <PC IP>
```
`--camera-broadcast` is the **subnet broadcast address of the camera's LAN** (e.g. camera
`10.2.1.251/24` → `10.2.1.255`). On a PC with several network cards it makes the replies leave
through the right card. The camera, with source IP 0.0.0.0, accepts any destination IP.
`flash` refuses an image whose blocks below 0x50000 differ from `--current`, except the env block
when `--allow-env-block` is given. `--current` must be a **fresh** dump: an old one would roll the
vendor jffs2 `custom`/`config` blocks back. In the simulator a full 8 MB image took ~26 s at 1 KiB
per packet, and retransmits of dropped packets worked.

## Restore the factory block on an installed camera

A PB4 installed with **`build-pb4` + `bootupdate`** (the procedure above) already keeps the factory
block. This section is for a PB4 whose last 64 KiB was erased, e.g. installed over UART with the
older recipe (`sf erase 0x750000 0xb0000`, `-(rootfs_data)`). Then:
- `bootupdate` returns at once (`no product info`);
- `cat /proc/mtd` has no `factory`;
- `dd if=/dev/mtd4 …` shows the jffs2 overlay at the end of the flash.

**Which piece of the stock backup is it?** The stock **`mtd5.bin`** ("data", 0x7F0000–0x7FFFFF,
64 KiB) *is* the factory block; it is also the last 64 KiB of `flash_8M.bin`. The stock layout is:
mtd0 0x000000 320K, mtd1 0x050000 2560K, mtd2 0x2D0000 4352K, mtd3 0x710000 576K,
mtd4 0x7A0000 320K, mtd5 0x7F0000 64K.

Check it first: 65536 bytes, magic `78 56 34 12` at 0xF000, **this camera's** MAC at 0xF00C
(`hexdump -C -s 0xF000 -n 32 mtd5.bin`). Prefer the camera's own backup: the block holds its
factory MAC.

**No own backup? A block from this repo with your MAC works too.** The vendor U-Boot's `bootupdate`
checks **only the magic** at 0xF000 (verified in the disassembly). Nothing in the block carries a
checksum, and OpenIPC does not read it (it takes the MAC from env `ethaddr`). So take the stock
dump in this repo and write your camera's MAC into it with
[`tools/fh_bootupdate.py`](../tools/fh_bootupdate.py) `factory-block`:
```powershell
py -3 tools\fh_bootupdate.py factory-block --from pb4\mtd\mtd5 --mac E8:B7:23:12:34:56 --out factory.bin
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
licence / cloud ID; not analysed), and two PB4s would then share one identity. If you have
the camera's own `mtd5.bin`, prefer it.


**Without UART: put the block back from Linux, then let `bootupdate` fix the rest.**
Linux cannot write the PB4's env, but it *can* write the flash. `bootupdate` only needs the
product info to be at 0x7FF000 when the camera powers on. Without the `factory` partition that
address is the last 64 KiB of `rootfs_data` (mtd4, offset 0xA0000), so:

1. **Back up first** (the overlay settings are lost in step 4), and make a **fresh full dump** for
   `--current`. From a PC that can reach the camera (TCP only, no same-L2 needed), in `cmd.exe`:
   ```
   ssh root@<ip> cat /dev/mtd0 /dev/mtd1 /dev/mtd2 /dev/mtd3 /dev/mtd4 > now_8M.bin
   ```
   The result must be 8388608 bytes; the old OpenIPC layout covers the flash with mtd0–mtd4.
2. **Build the fixed image** from the camera's **stock** backup. It keeps the stock U-Boot and
   factory block, and writes the env with `640k(rootfs_data),64k(factory)` and
   `bootcmd=bootupdate; sleep 3; …` (step 4 of the install):
   ```
   py -3 tools\fh_bootupdate.py build-pb4 --backup <bk>\flash_8M.bin --uimage … --rootfs … --mac <MAC> --out <bk>\pb4_openipc.bin
   ```
3. **Write the factory block into the last 64 KiB of mtd4 and reboot at once.** Copy `mtd5.bin` to
   the camera with `ssh root@<ip> "cat > /tmp/factory.bin" < mtd5.bin` (cmd.exe), then on the camera:
   ```sh
   wc -c < /tmp/factory.bin                         # 65536
   sync
   dd if=/tmp/factory.bin of=/dev/mtdblock4 bs=65536 seek=10 conv=fsync
   dd if=/dev/mtd4 bs=4096 skip=175 count=1 2>/dev/null | hexdump -n 4 -e '1/4 "%08x\n"'   # 12345678
   ```
   Do this **only right before step 4**. That block belongs to the mounted jffs2 overlay, which may
   overwrite it again if the camera keeps running; `mtdblock` itself erases and rewrites the 64 KiB
   block.
4. **Start the PC side first, then reboot the camera** (`reboot`). The vendor U-Boot now finds the
   product info and `bootupdate` takes the image:
   ```
   py -3 tools\fh_bootupdate.py flash --image <bk>\pb4_openipc.bin --current now_8M.bin --allow-env-block --camera-broadcast <bcast>
   ```
   - The changed blocks are the env block, the kernel/rootfs if they differ, `rootfs_data` (erased:
     settings lost) and the factory block (now identical).
   - After `DONE`, power-cycle once, then do step 6 of the install (`/etc/fw_env.config`, reboot).

**With UART** (alternative): at `U-Boot>` (Ctrl-C during `bootupdate`/`sleep 3`):
```
setenv bootargs 'mem=36M console=ttyS0,115200 panic=20 root=/dev/mtdblock3 rootfstype=squashfs init=/init mtdparts=spi0.0:256k(boot),64k(env),2048k(kernel),5120k(rootfs),640k(rootfs_data),64k(factory)'
setenv bootcmd 'bootupdate; sleep 3; sf probe 0; sf read 0xA1000000 0x50000 0x200000; bootm 0xA1000000'
saveenv
tftp 0xa1000000 mtd5.bin
sf probe 0; sf erase 0x7f0000 0x10000; sf write 0xa1000000 0x7f0000 0x10000
reset
```
Before `saveenv`, check that the last 64 KiB of the overlay holds nothing important: `rootfs_data`
shrinks from 704K to 640K.

After either path, `bootupdate` works again (check with `tools/fh_bootupdate.py listen` from the
camera's L2 segment), and later changes go over the network: `build-pb4` + `flash
--allow-env-block`, see [step 4](#4-build-the-openipc-image).

Neither path has run on a camera yet: our two PB4s were installed with `build-pb4` and never lost
the block. They follow from the verified pieces: `bootupdate` needs only the magic at 0x7FF000,
writes from offset 0, and skips identical blocks. To check any installed PB4 (read-only), on the
new layout:
```sh
dd if=/dev/mtd5 bs=4096 skip=15 count=1 2>/dev/null | hexdump -n 4 -e '1/4 "%08x\n"'   # 12345678
```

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

A **minimal-diff clone** of the proven PB1 script [`pb1/flash_openipc_pb1.py`](../pb1/flash_openipc_pb1.py). About 85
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
**userland is proven on hardware** (RAM test), and a full network install **booted from flash on a PB4**
(2026-12-04).

Get the image (OpenIPC/firmware release `latest`):
`openipc.fh8856v200-nor-lite.tgz` → extract `uImage.fh8856v200` + `rootfs.squashfs.fh8856v200`;
from that build's rootfs also put `bin/busybox` (saved as `flashcp`), `lib/libc.so` (musl loader)
and `usr/sbin/fw_printenv` into the same `--openipc-dir`. In the rootfs, `usr/sbin/flashcp` is only a
symlink to busybox.

```powershell
# DRY RUN: recon + verified backup + build + env read test + prints the U-Boot/TFTP recipe (writes nothing)
py -3.10 pb4\flash_openipc_pb4_v200.py --ip 10.2.1.251 --backup-dir D:\kamery\10.2.1.251\dryrun_pb4 --openipc-dir .\openipc_v200\flashdir
```

Then flash over the network with `tools/fh_bootupdate.py` (the recommended path, see
[How to install OpenIPC on a PB4](#how-to-install-openipc-on-a-pb4-current-procedure-2026-12-04)), or from the `U-Boot>` prompt with the printed recipe. It sets bootargs/bootcmd (with the
`sleep 3` recovery pause) and the original `ethaddr`, then runs `saveenv`, writes the kernel to
0x50000 and the rootfs to 0x250000, and erases rootfs_data 0x750000–0x800000. **Never erase below
0x50000**: that range holds U-Boot code (to 0x48380) and the env. Verified 2026-12-03 on
10.2.1.251: the dry run passed, `--execute` was refused, and nothing was written.
