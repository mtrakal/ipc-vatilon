# Preserving the camera's MAC address across a network flash (PB1 / IF56N / FH8856 V100)

This explains where the device MAC comes from on the stock Vatilon/Asecam PB1 (Fullhan
IF56N / FH8852 silicon / FH8856 V100), why a network flash to OpenIPC changes it, and how to
make the camera come back with the **same MAC** so DHCP keeps giving it the **same IP**.

## TL;DR

- The real MAC is **not** in the U-Boot env. The stock system uses the copy in the
  **`config` partition (mtd4)**, in `/tmp/etc/config/mac.conf` as `mac=XX:XX:XX:XX:XX:XX`,
  and is applied to `eth0` by `/usr/app/setmac.sh` at boot.
- The U-Boot env only holds the Fullhan **placeholder** `ethaddr=10:20:30:40:50:60`.
- Flashing OpenIPC erases the config partition (it falls inside OpenIPC's `rootfs_data` region),
  so `mac.conf` is gone and OpenIPC falls back to the placeholder → `check_mac` turns that into a
  per-camera `02:…` address → **new MAC → new DHCP lease → different IP**.
- **Fix:** before flashing, read the real MAC (from `mac.conf`, or from
  `/sys/class/net/eth0/address`); after flashing, write it to the env with
  `fw_setenv ethaddr <mac>`. OpenIPC's `check_mac` leaves a non-placeholder `ethaddr` untouched,
  so the camera keeps the original MAC → the **same DHCP IP**.

## 1. Where the stock firmware gets the MAC

The stock app runs `/usr/app/setmac.sh`, which is literally:

```sh
#!/bin/sh
maccfg=/tmp/etc/config/mac.conf
[ -f $maccfg ] || exit 1
. $maccfg
if [ -n "$mac" ] ; then
    ifconfig eth0 down
    ifconfig eth0 hw ether $mac
    sleep 1
    ifconfig eth0 up
fi
```

- `/tmp/etc/config` is the **`config` partition = `/dev/mtdblock4`** (jffs2, rw).
- `mac.conf` contains a single line, e.g.: `mac=F6:3A:80:15:E5:84`.
- So the wire MAC on `eth0` is whatever is in `mac.conf` on **mtd4**, not the env.

Confirmed on a dumped unit (strings of the config partition):

```
mac.conf
mac=F6:3A:80:15:E5:84
```

**Correction (2026-12-03):** the `data` partition (**mtd5**) *does* hold the factory MAC, in binary.
Its last 4 KiB (flash **0x7FF000**) is the factory "product info" block: magic `0x12345678`
(bytes `78 56 34 12`), 8 more bytes, then the **6-byte MAC at +0x0C** (`f6 3a 80 15 e5 84` on
this unit). An earlier text search missed it because it is not ASCII. The vendor U-Boot's
`bootupdate` needs this block, so keep it: see `OPENIPC_PORT.md`, "Network flashing without
UART". The migration script now keeps the whole last 64 KiB as an OpenIPC `factory`
partition. If `mac.conf` is lost, the MAC can be read back from here:

```sh
dd if=/dev/mtd5 bs=1 skip=$((0xF00C)) count=6 2>/dev/null | hexdump -e '5/1 "%02x:" 1/1 "%02x\n"'
```
(on OpenIPC with the `factory` partition; on stock firmware mtd5 is `data`, same offset).

The U-Boot env (mtd0 @ 0x40000) only has the Fullhan default:

```
ethaddr=10:20:30:40:50:60
```

This placeholder is shared by many Fullhan cameras and is **not** the address used on the wire by
the stock firmware (setmac.sh overrides it).

### Stock partition layout (PB1 / IF56N, 8 MB NOR)

```
mtd0  0x000000  320K   uboot    (U-Boot + env @ 0x40000)
mtd1  0x050000  2560K  kernel
mtd2  0x2D0000  4096K  appfs    (squashfs, /usr/app)
mtd3  0x6D0000  832K   custom   (jffs2)
mtd4  0x7A0000  320K   config   (jffs2  -> /tmp/etc/config, holds mac.conf)
mtd5  0x7F0000  64K    data     (factory product info at 0x7FF000, incl. the factory MAC)
```

## 2. Why a flash to OpenIPC changes the MAC

OpenIPC's partition map for this target is:

```
mtdparts=spi_flash:256k(boot),64k(env),2048k(kernel),5120k(rootfs),-(rootfs_data)
```

`rootfs_data` is everything from `0x750000` to `0x800000`. The stock **config partition (mtd4,
0x7A0000–0x7F0000)** falls inside that range, so when OpenIPC's `rootfs_data` region is written/
erased, **`mac.conf` is destroyed**. (Keeping the stock env/U-Boot does not help — the real MAC
was never in the env.)

After that, OpenIPC has no stored MAC, so it uses the U-Boot `ethaddr` = the placeholder
`10:20:30:40:50:60`. Since PR #3002, `check_mac` recognizes that placeholder and replaces it with a
deterministic per-camera `02:…` address. The result is stable, but it is a **different MAC** than
the stock one, so DHCP hands out a **different IP**.

## 3. How to keep the original MAC (same IP)

OpenIPC's `check_mac` only rewrites the shared placeholder. **A non-placeholder `ethaddr` is left
as-is.** So the whole fix is: capture the stock MAC before the flash, then set it into the env
after the flash.

**Read the MAC before flashing** (while stock Linux is still running):

```sh
# primary: the vendor's own source
cat /tmp/etc/config/mac.conf        # -> mac=F6:3A:80:15:E5:84
# fallback: the live wire address (authoritative regardless of storage)
cat /sys/class/net/eth0/address     # -> f6:3a:80:15:e5:84
```

Ignore the value if it equals `10:20:30:40:50:60` (that is only the placeholder).

**Write it into the env after flashing** (using the OpenIPC `fw_setenv` run via the musl loader,
the same binary used to set bootargs/bootcmd):

```sh
/tmp/libc.so /tmp/fw_setenv -c /tmp/fw_env.config ethaddr F6:3A:80:15:E5:84
```

with `/tmp/fw_env.config`:

```
/dev/mtd0 0x40000 0x10000 0x1000
```

On the next boot `check_mac` sees a non-placeholder `ethaddr`, leaves it, and `eth0` comes up with
the original MAC → **same DHCP lease → same IP as the stock firmware**.

### Quick verification after boot (on OpenIPC)

```sh
fw_printenv -n ethaddr          # should print the original MAC
cat /sys/class/net/eth0/address # should match
logread | grep check_mac        # shows whether check_mac touched it
```

## 4. Note

If you *don't* set `ethaddr`, the camera still ends up with a **stable** IP — just a new one tied
to the generated `02:…` MAC. Setting `ethaddr` to the original MAC is only needed when you want the
camera to keep the **exact same IP** it had on the stock firmware (e.g. existing DHCP reservations
or firewall rules keyed on the IP).
