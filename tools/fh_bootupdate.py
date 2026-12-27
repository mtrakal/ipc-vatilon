#!/usr/bin/env python3
# =============================================================================
# fh_bootupdate.py -- PC side of the Fullhan vendor U-Boot "bootupdate" network
#                     flasher (HSBTUPV1 protocol), reverse-engineered from the
#                     vendor U-Boot 2010.06 of the Vatilon PB4 (FH8856V200) and
#                     PB1 (FH8856V100). Standard library only, Python 3.6+.
#
# WHAT THE CAMERA DOES (vendor U-Boot, stock bootcmd starts with `bootupdate;`):
#   at every boot it broadcasts a "try" packet (source IP 0.0.0.0, seen live on a
#   PB1) to 255.255.255.255:10088, 3x one second apart -- but ONLY if the factory
#   product info (magic 0x12345678 at flash 0x7FF000) is present. If a server
#   answers, it downloads a RAW flash image into RAM (0xA1000000), checks a
#   CRC32 (zlib), then writes it to SPI NOR from offset 0 in 64 KiB blocks,
#   SKIPPING every block that is already identical. No encryption, no signature.
#   Nothing is written unless the whole image arrived and the CRC matched.
#
# NETWORK: the "try" is a LIMITED BROADCAST -> this tool must run on a machine
# in the SAME L2 segment (same switch/VLAN) as the camera. It is not routed.
# All replies are broadcasts too, so the PC's own IP/subnet does not matter.
#
# Subcommands:
#   listen          passive: print the cameras' try packets, answer nothing
#   flash           answer one camera and send an image (see safety below)
#   factory-block   make a factory block (64 KiB, product info at +0xF000) from any
#                   stock mtd5 / flash_8M.bin, with this camera's MAC written in
#   build-pb4       make a PB4 image: vendor U-Boot kept, 4 KiB env at 0x4F000
#                   rewritten, OpenIPC firmware.bin at 0x50000 (--firmware, split;
#                   needs --mac). Legacy fixed-slot: --uimage + --rootfs (8 MB, keeps
#                   the factory block). spi0.0, mem=36M. PB4 Linux cannot fw_setenv.
#   migrate-pb4     move an already-flashed OpenIPC PB4 off the OLD fixed-slot layout
#                   onto the split one; keeps/sets env `ethaddr` (--mac or a real one
#                   in the dump; no fw_setenv on the V200 to fix it later).
#   build-pb1       make a PB1 image 0x0-0x7EFFFF: vendor U-Boot kept, env block
#                   0x40000 rewritten, OpenIPC firmware.bin (uImage+squashfs) at
#                   0x50000 (split NOR layout, OpenIPC >= 2026-12-17). Legacy
#                   fixed-slot (build <= 12-16): --uimage + --rootfs. The factory
#                   block is NOT in the image -> stays the camera's own until the
#                   first boot's rootfs_data overwrites it. For a stock PB1, no telnet.
#   migrate-pb1     move an already-flashed OpenIPC PB1 off the OLD fixed-slot layout
#                   onto the split one (so the current `sysupgrade` stops refusing it),
#                   as one bootupdate image. Keeps the camera's env `ethaddr` (its MAC
#                   has no other home once the factory block is overwritten).
#
# SAFETY (flash):
#   * --current DUMP is required: a fresh full dump of THIS camera's flash.
#     Every block of the image below 0x50000 (U-Boot + env) must equal the dump,
#     except the env block 0x40000-0x4FFFF when --allow-env-block is given.
#     So the tool cannot rewrite the U-Boot code by accident.
#   * NO-OP TEST: `flash --image DUMP --current DUMP --size 0x10000` sends only
#     the first 64 KiB, identical to the flash -> the camera downloads, checks
#     the CRC, compares, writes NOTHING, and boots on.
#   * Rewriting block 0x40000 (env) is the only bootloader-area write the
#     build-pb4 image needs. Power loss during that ~1 s write bricks the
#     bootloader (SPI programmer needed) -- keep the camera powered.
# =============================================================================
import argparse, binascii, os, select, socket, struct, sys, time, zlib

PORT = 10088
MAGIC = b"HSBTUPV1"
HDR = 0x30
# commands (field at 0x28, u32 LE; length of the payload at 0x2C, u32 LE)
C_TRY, C_SERVER, C_START, C_SIZE, C_READY, C_DATA, C_ACK, C_FINISH, C_BADCRC, C_PROGRESS, C_DONE = range(11)
NAMES = {0: "try", 1: "server", 2: "start", 3: "size", 4: "ready", 5: "data", 6: "ack",
         7: "finish", 8: "bad-crc", 9: "progress", 10: "done"}
BCAST = "255.255.255.255"
BLOCK64K = 0x10000
FLASH_MAX = 0x800000          # the camera refuses more than 8 MB
BOOT_END = 0x50000            # U-Boot code + env, both boards
ENV_BLOCK = 0x40000           # the 64 KiB block holding the PB4 env (and the PB1 env)
PRODUCT_INFO = 0x7FF000       # vendor factory product info; bootupdate exits without it
PI_MAGIC = struct.pack("<I", 0x12345678)


# ---------------------------------------------------------------- packets
def parse(pkt):
    if len(pkt) < HDR or pkt[:8] != MAGIC:
        return None
    cmd, ln = struct.unpack_from("<II", pkt, 0x28)
    return {"id": pkt[8:24], "ver": struct.unpack_from("<I", pkt, 0x18)[0],
            "cmd": cmd, "len": ln, "data": pkt[HDR:HDR + ln]}

def build(cam_id, cmd, payload=b"", ver=0):
    h = bytearray(HDR)
    h[0:8] = MAGIC
    h[8:24] = cam_id
    struct.pack_into("<I", h, 0x18, ver)
    struct.pack_into("<II", h, 0x28, cmd, len(payload))
    return bytes(h) + payload

def describe_id(cam_id):
    # bytes 0-5 = the camera's MAC (seen live on a PB1); the rest is echoed back unparsed
    mac = ":".join("%02x" % b for b in cam_id[0:6])
    return "mac %s id %s" % (mac, cam_id.hex())


# ---------------------------------------------------------------- socket
def open_sock(bind_ip):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    s.bind((bind_ip, PORT))
    return s

def recv(s, timeout):
    r, _, _ = select.select([s], [], [], timeout)
    if not r:
        return None, None
    pkt, addr = s.recvfrom(4096)
    return parse(pkt), addr


# ---------------------------------------------------------------- listen
def cmd_listen(a):
    s = open_sock(a.bind)
    print("listening on UDP %s:%d for bootupdate 'try' broadcasts (reboot the camera now)..." % (a.bind or "*", PORT))
    end = time.time() + a.timeout
    while time.time() < end:
        p, addr = recv(s, 1.0)
        if p:
            prod = p["data"].split(b"\0")[0].decode("latin1", "replace")
            print("%s  from %s:%d  cmd=%d(%s)  product=%r  image-version=%d  %s"
                  % (time.strftime("%H:%M:%S"), addr[0], addr[1], p["cmd"], NAMES.get(p["cmd"], "?"),
                     prod, p["ver"], describe_id(p["id"])))
    print("done.")


# ---------------------------------------------------------------- flash
def check_image(img, size, cur, allow_env, allow_drop_pi=False):
    if size % BLOCK64K or not (0 < size <= FLASH_MAX):
        sys.exit("size %#x must be a non-zero multiple of 64 KiB and <= 8 MB" % size)
    if len(img) < size:
        sys.exit("image is %#x bytes, shorter than --size %#x" % (len(img), size))
    if len(cur) < min(size, BOOT_END):
        sys.exit("--current dump is too short")
    changed = []
    for off in range(0, size, BLOCK64K):
        if off + BLOCK64K <= len(cur) and img[off:off + BLOCK64K] == cur[off:off + BLOCK64K]:
            continue
        changed.append(off)
    boot = [o for o in changed if o < BOOT_END]
    for o in boot:
        if o == ENV_BLOCK and allow_env:
            continue
        sys.exit("REFUSING: block %#07x (U-Boot area < 0x50000) differs from --current. "
                 "The camera would erase and rewrite bootloader code." % o)
    pi = PRODUCT_INFO
    if size > pi and cur[pi:pi + 4] == PI_MAGIC and img[pi:pi + 4] != PI_MAGIC and not allow_drop_pi:
        sys.exit("REFUSING: the image erases the factory product info at %#x (magic 12345678, factory MAC). "
                 "Without it `bootupdate` never asks the network again. Keep the last 64 KiB from the dump, "
                 "or pass --allow-drop-product-info." % pi)
    print("[check] %d of %d 64 KiB blocks differ from the current flash -> will be erased+written: %s"
          % (len(changed), size // BLOCK64K,
             ", ".join("%#x" % o for o in changed[:8]) + (" ..." if len(changed) > 8 else "") if changed else "NONE (no-op)"))
    if ENV_BLOCK in changed:
        print("[check] the env block 0x40000-0x4FFFF is rewritten (allowed by --allow-env-block). "
              "Keep the camera powered until 'done'.")
    return changed

def cmd_flash(a):
    img = open(a.image, "rb").read()
    cur = open(a.current, "rb").read()
    size = int(a.size, 0) if a.size else len(img)
    changed = check_image(img, size, cur, a.allow_env_block, a.allow_drop_product_info)
    data = img[:size]
    crc = zlib.crc32(data) & 0xffffffff
    bs = a.block
    if BLOCK64K % bs:
        sys.exit("--block must divide 64 KiB")
    nblocks = size // bs
    flags = (2 if a.erase_config else 0) | (4 if a.erase_custom else 0)
    print("[image] %s: %#x bytes, crc32 %08x, %d blocks of %d B, flags %d" % (a.image, size, crc, nblocks, bs, flags))
    if changed and not a.yes:
        if input("Type FLASH to let the camera write %d block(s): " % len(changed)).strip() != "FLASH":
            sys.exit("aborted")

    s = open_sock(a.bind)
    dst_ip = a.camera_broadcast or BCAST
    print("[wait] waiting up to %d s for a 'try' broadcast -- reboot the camera now (telnet: reboot)" % a.timeout)
    end = time.time() + a.timeout
    cam = None
    while time.time() < end:
        p, addr = recv(s, 1.0)
        if not p or p["cmd"] != C_TRY:
            continue
        if a.mac and describe_id(p["id"]).split()[1].lower() != a.mac.lower():
            print("[wait] ignoring %s" % describe_id(p["id"]))
            continue
        cam = (p, addr)
        break
    if not cam:
        sys.exit("no camera answered (same L2 segment? bootupdate still in bootcmd?)")
    p, addr = cam
    cid, cport = p["id"], addr[1]
    print("[camera] %s  from %s:%d  product %r" % (describe_id(cid), addr[0], cport, p["data"].split(b"\0")[0]))

    def send(cmd, payload=b""):
        s.sendto(build(cid, cmd, payload), (dst_ip, cport))

    def expect(want, timeout, resend=None, tries=6):
        for _ in range(tries):
            if resend:
                resend()
            t_end = time.time() + timeout
            while time.time() < t_end:
                q, _ = recv(s, max(0.01, t_end - time.time()))
                if not q or q["id"] != cid:
                    continue
                if q["cmd"] == C_BADCRC:
                    sys.exit("camera reports BAD CRC -- nothing was written")
                if q["cmd"] in want:
                    return q
        sys.exit("timeout waiting for %s" % "/".join(NAMES[w] for w in want))

    # 1 -> 2 : tell it where we are. Reply IP = broadcast, so no ARP/routing is needed.
    server = socket.inet_aton(a.server_ip or "0.0.0.0")
    reply = socket.inet_aton(a.reply_ip or BCAST)
    expect([C_START], 0.5, lambda: send(C_SERVER, server + reply + struct.pack(">H", PORT)))
    print("[proto] start")
    # 3 -> 4 : size + block size
    expect([C_READY], 0.5, lambda: send(C_SIZE, struct.pack("<II", size, bs)))
    print("[proto] ready, sending %d blocks" % nblocks)
    # 5 -> 6 : data, stop-and-wait with retransmit
    t0 = time.time()
    for i in range(nblocks):
        blk = struct.pack("<I", i) + data[i * bs:(i + 1) * bs]
        for attempt in range(20):
            send(C_DATA, blk)
            q = None
            t_end = time.time() + 0.3
            while time.time() < t_end:
                q, _ = recv(s, max(0.01, t_end - time.time()))
                if q and q["id"] == cid and q["cmd"] == C_ACK and struct.unpack_from("<I", q["data"])[0] == i:
                    break
                q = None
            if q:
                break
        else:
            sys.exit("block %d not acknowledged -- the camera times out and writes nothing" % i)
        if i % 256 == 0 or i == nblocks - 1:
            sys.stdout.write("\r[data] %d/%d (%.0f%%)" % (i + 1, nblocks, 100.0 * (i + 1) / nblocks)); sys.stdout.flush()
    print("\n[data] sent in %.1f s" % (time.time() - t0))
    # 7 : crc + flags. The camera answers 8 on a bad CRC, else starts programming ~1 s later.
    send(C_FINISH, struct.pack("<II", crc, flags))
    print("[proto] finish sent (crc %08x); camera now compares/erases/writes -- DO NOT power off" % crc)
    last = -1
    t_end = time.time() + a.program_timeout
    while time.time() < t_end:
        q, _ = recv(s, 1.0)
        if not q or q["id"] != cid:
            continue
        if q["cmd"] == C_BADCRC:
            sys.exit("camera reports BAD CRC -- nothing was written")
        if q["cmd"] == C_PROGRESS and len(q["data"]) >= 4:
            pct = struct.unpack_from("<I", q["data"])[0]
            if pct != last:
                print("[program] %d%%" % pct); last = pct
        if q["cmd"] == C_DONE:
            print("[program] DONE -- the camera continues its bootcmd now.")
            print("NOTE: the running U-Boot still holds the OLD env in RAM; if the image changed the env,")
            print("      power-cycle the camera once after it has booted (or hangs) so the new env is used.")
            return
    sys.exit("no 'done' within %d s -- check the camera (it may still be writing)" % a.program_timeout)


# ---------------------------------------------------------------- build-pb4 / migrate-pb4
# PB4 (FH8856V200): the SAME split-vs-fixed-slot story as the PB1, with three PB4 differences that
# matter here: the flash master is `spi0.0` (not `spi_flash`), bootargs use `mem=36M`, and the env
# is a 4 KiB slot at 0x4F000 (U-Boot code runs 0x0..0x48380; 0x40000..0x4F000 is still U-Boot).
#
# *** PB4-only trap: Linux `fw_setenv` cannot write this env. *** The V200 kernel (4.9.129, m25p80)
# only erases in 64 KiB units, and the env is an unaligned 4 KiB slot, so MEMERASE returns EINVAL.
# The env is set only from U-Boot (UART) or over the network by the vendor `bootupdate` (what these
# builders produce). Consequence for SPLIT: the first boot overwrites the factory block and loses
# `bootupdate`, and after that the MAC lives ONLY in env `ethaddr` which Linux cannot change -- so
# `--mac` is REQUIRED for build-pb4 --firmware and for migrate-pb4 (there is no first-boot
# `fw_setenv ethaddr` fallback as on the PB1). Bake the real MAC in now or it is gone.
#
# NOTE: whether the OpenIPC FH8856V200 release has gone split-only (as the V100 did on 2026-12-17)
# is not confirmed here -- this mirrors the PB1 change so the split path is ready. Check the release
# ships `firmware.bin.fh8856v200` before relying on --firmware; legacy --uimage/--rootfs still works.
PB4_ENV_OFF, PB4_ENV_SIZE = 0x4F000, 0x1000
PB4_FW_OFF = 0x50000
PB4_IMAGE_END = 0x7F0000
PB4_FW_MAX = PB4_IMAGE_END - PB4_FW_OFF           # 0x7A0000: firmware.bin must fit 0x50000..0x7F0000
PB4_BOOTCMD_TAIL = "sleep 3; sf probe 0; sf read 0xA1000000 0x50000 0x200000; bootm 0xA1000000"
PB4_BOOTARGS_SPLIT = ("mem=36M console=ttyS0,115200 panic=20 root=/dev/mtdblock3 rootfstype=squashfs init=/init "
                      "mtdparts=spi0.0:256k(boot),64k(env),-(firmware)")
# legacy fixed-slot (<= 2026-12-16):
PB4_KERN, PB4_KERN_MAX = 0x50000, 0x200000
PB4_ROOT, PB4_ROOT_MAX = 0x250000, 0x500000
PB4_BOOTARGS_FIXED = ("mem=36M console=ttyS0,115200 panic=20 root=/dev/mtdblock3 rootfstype=squashfs init=/init "
                      "mtdparts=spi0.0:256k(boot),64k(env),2048k(kernel),5120k(rootfs),640k(rootfs_data),64k(factory)")

def env_parse(blob):
    out = []
    for kv in blob[4:].split(b"\0"):
        if not kv or kv[0] == 0xff:
            break
        k, _, v = kv.partition(b"=")
        out.append((k.decode(), v.decode()))
    return out

def env_build(pairs, size):
    body = b"".join(("%s=%s" % kv).encode() + b"\0" for kv in pairs) + b"\0"
    if len(body) > size - 4:
        sys.exit("env too large")
    body += b"\xff" * (size - 4 - len(body))
    return struct.pack("<I", zlib.crc32(body) & 0xffffffff) + body

def _pb4_load_dump(path, require_stock):
    flash = bytearray(open(path, "rb").read())
    if len(flash) != FLASH_MAX:
        sys.exit("--backup must be a full 8 MB PB4 dump (flash_8M.bin)")
    env = bytes(flash[PB4_ENV_OFF:PB4_ENV_OFF + PB4_ENV_SIZE])
    if struct.unpack_from("<I", env)[0] != zlib.crc32(env[4:]) & 0xffffffff:
        sys.exit("the backup's env at 0x4F000 has a bad CRC -- not a PB4 dump?")
    pairs = env_parse(env)
    d = dict(pairs)
    if "spi0.0:" not in d.get("bootargs", ""):
        sys.exit("env bootargs %r has no spi0.0 mtdparts -- not a PB4 (FH8856V200) dump?" % d.get("bootargs"))
    if require_stock and d.get("product") != "PB":
        sys.exit("env product=%r, expected PB -- not a stock PB4 dump" % d.get("product"))
    return flash, pairs


def _pb4_env_split(pairs, keep_bootupdate, mac):
    # The caller guarantees a real MAC is available (either --mac here, or an existing real ethaddr
    # in the dump for migrate). PB4 Linux cannot fw_setenv and split loses the factory block on the
    # first boot, so the MAC must be in this env now; there is no later way to set it short of UART.
    bootcmd = ("bootupdate; " if keep_bootupdate else "") + PB4_BOOTCMD_TAIL
    new = {"bootargs": PB4_BOOTARGS_SPLIT, "bootcmd": bootcmd}
    if mac:
        new["ethaddr"] = ":".join("%02x" % b for b in parse_mac(mac))
    # when --mac is omitted (migrate) keep the dump's own ethaddr
    return [(k, new.pop(k, v)) for k, v in pairs] + list(new.items())


def _pb4_write_split(flash, pairs, fw, out_path, note):
    if fw[:4] != UIMG_MAGIC:
        sys.exit("firmware.bin must start with a uImage (magic 27051956); got %s" % fw[:4].hex())
    if len(fw) > PB4_FW_MAX:
        sys.exit("firmware.bin is %#x bytes; it must fit 0x50000..0x7F0000 (<= %#x)" % (len(fw), PB4_FW_MAX))
    out = bytearray(b"\xff" * PB4_IMAGE_END)
    out[0:PB4_ENV_OFF] = flash[0:PB4_ENV_OFF]                 # vendor U-Boot code (0x0..0x4F000) kept byte for byte
    out[PB4_ENV_OFF:PB4_ENV_OFF + PB4_ENV_SIZE] = env_build(pairs, PB4_ENV_SIZE)   # 4 KiB env @0x4F000
    out[PB4_FW_OFF:PB4_FW_OFF + len(fw)] = fw                 # uImage+squashfs; the rest stays 0xFF = fresh rootfs_data
    assert len(out) == PB4_IMAGE_END and out[0:PB4_ENV_OFF] == flash[0:PB4_ENV_OFF]
    if os.path.dirname(out_path):
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
    open(out_path, "wb").write(out)
    print("[build] %s written (%#x bytes = up to the factory block, which is NOT included). %s" % (out_path, PB4_IMAGE_END, note))
    print("[build] firmware.bin %#x B at 0x50000 (split: -(firmware) runs to the end of flash). env at 0x4F000:" % len(fw))
    for k, v in env_parse(bytes(out[PB4_ENV_OFF:PB4_ENV_OFF + PB4_ENV_SIZE])):
        print("   %s=%s" % (k, v))
    return out


def cmd_build_pb4(a):
    split = bool(a.firmware)
    legacy = bool(a.uimage or a.rootfs)
    if split == legacy:
        sys.exit("give EITHER --firmware FILE (split layout, OpenIPC >= split release) "
                 "OR --uimage U --rootfs R (legacy fixed-slot)")
    if legacy and not (a.uimage and a.rootfs):
        sys.exit("legacy fixed-slot needs BOTH --uimage and --rootfs")
    flash, pairs = _pb4_load_dump(a.backup, require_stock=True)

    if split:
        if not a.mac:
            sys.exit("--mac is REQUIRED for the PB4 split layout: the stock env only has the "
                     "10:20:30:40:50:60 placeholder, Linux cannot fw_setenv on the V200, and the "
                     "split layout overwrites the factory block on the first boot -- so the MAC "
                     "must be baked into the env now. Pass --mac <this camera's MAC from mac.conf>.")
        pairs = _pb4_env_split(pairs, not a.no_bootupdate, a.mac)
        fw = open(a.firmware, "rb").read()
        _pb4_write_split(flash, pairs, fw, a.out, "split layout.")
    else:
        bootcmd = ("bootupdate; " if not a.no_bootupdate else "") + PB4_BOOTCMD_TAIL
        new = {"bootargs": PB4_BOOTARGS_FIXED, "bootcmd": bootcmd}
        if a.mac:
            new["ethaddr"] = ":".join("%02x" % b for b in parse_mac(a.mac))
        pairs = [(k, new.pop(k, v)) for k, v in pairs] + list(new.items())
        uimg = open(a.uimage, "rb").read()
        root = open(a.rootfs, "rb").read()
        if uimg[:4] != UIMG_MAGIC or len(uimg) > PB4_KERN_MAX:
            sys.exit("bad uImage (magic/size)")
        if root[:4] != b"hsqs" or len(root) > PB4_ROOT_MAX:
            sys.exit("bad rootfs (magic/size)")
        out = bytearray(b"\xff" * FLASH_MAX)
        out[0:BOOT_END] = flash[0:BOOT_END]                       # vendor U-Boot kept byte for byte
        out[PB4_ENV_OFF:PB4_ENV_OFF + PB4_ENV_SIZE] = env_build(pairs, PB4_ENV_SIZE)
        out[PB4_KERN:PB4_KERN + len(uimg)] = uimg
        out[PB4_ROOT:PB4_ROOT + len(root)] = root                 # 0x750000-0x7EFFFF stays 0xFF = empty rootfs_data
        out[PRODUCT_INFO & ~0xffff:] = flash[PRODUCT_INFO & ~0xffff:]   # factory block kept (bootupdate + factory MAC)
        if out[PRODUCT_INFO:PRODUCT_INFO + 4] != PI_MAGIC:
            print("[build] WARNING: the backup has no product info at %#x -- bootupdate will not work" % PRODUCT_INFO)
        assert out[0:PB4_ENV_OFF] == flash[0:PB4_ENV_OFF]
        if os.path.dirname(a.out):
            os.makedirs(os.path.dirname(a.out), exist_ok=True)
        open(a.out, "wb").write(out)
        print("[build] %s written (8 MB, LEGACY fixed-slot). env at 0x4F000:" % a.out)
        for k, v in env_parse(bytes(out[PB4_ENV_OFF:PB4_ENV_OFF + PB4_ENV_SIZE])):
            print("   %s=%s" % (k, v))
        print("[build] WARNING: the current OpenIPC `sysupgrade` REFUSES this fixed-slot layout. Use --firmware "
              "(split) unless you specifically need a legacy build; a split camera can still `sysupgrade`.")
        if not a.mac:
            print("[build] no ethaddr set: on the fixed-slot layout OpenIPC reads the factory block, or set it "
                  "from U-Boot (Linux fw_setenv cannot write the V200 env).")
    print("[build] flash: fh_bootupdate.py flash --image %s --current <this camera's dump, or the same stock"
          " dump> --allow-env-block" % a.out)


def cmd_migrate_pb4(a):
    # An already-flashed OpenIPC PB4 on the OLD fixed-slot layout -> the split layout, as one
    # bootupdate image. The fixed-slot camera still has its factory block, so `bootupdate` works one
    # last time. We keep its U-Boot and rewrite the 4 KiB env @0x4F000 to the split bootargs/bootcmd,
    # and put firmware.bin at 0x50000. Because PB4 Linux cannot fw_setenv, the env written here is
    # the only MAC the split camera will ever have -> require a real ethaddr (from the dump or --mac).
    flash, pairs = _pb4_load_dump(a.backup, require_stock=False)
    eth = dict(pairs).get("ethaddr")
    if not a.mac and (not eth or eth.lower() == "10:20:30:40:50:60"):
        sys.exit("the dump's env has no real ethaddr (%r). On the split layout the factory block is "
                 "overwritten on the first boot and PB4 Linux cannot fw_setenv, so the MAC has nowhere "
                 "else to live. Pass --mac <this camera's MAC>." % eth)
    pairs = _pb4_env_split(pairs, not a.no_bootupdate, a.mac)
    fw = open(a.firmware, "rb").read()
    _pb4_write_split(flash, pairs, fw, a.out, "split layout (migrated from fixed-slot).")
    print("[migrate] flash it from the camera's own dump, then reboot and power-cycle once after it is up:")
    print("[migrate]   fh_bootupdate.py flash --image %s --current %s --allow-env-block --camera-broadcast <LAN bcast>"
          % (a.out, a.backup))
    print("[migrate] then `sysupgrade -k -r` works again. bootupdate recovery is gone after the first boot "
          "(it overwrites the factory block).")


# ---------------------------------------------------------------- build-pb1 / migrate-pb1
# PB1 (FH8856V100): U-Boot code ends at 0x3D800, the 64 KiB block 0x40000 holds ONLY the env.
# U-Boot + stock env are byte-identical across the PB1 units checked (3 dumps, fw 2022 and V1.08.89),
# so ANY stock PB1 dump works as --backup. The image stops at 0x7F0000: the factory block
# (product info + this camera's MAC) is never part of it and stays the camera's own.
#
# SPLIT layout (OpenIPC release >= 2026-12-17): one firmware.bin = a uImage with the squashfs
# straight after it, written at 0x50000; the kernel finds both there and carves kernel/rootfs/
# rootfs_data out of everything up to the end of the flash. mtdparts has no fixed kernel/rootfs/
# factory slots -> `-(firmware)`. Because rootfs_data now runs to the last byte, the FIRST boot
# overwrites the factory block: after that the MAC lives only in env `ethaddr` (keep it set) and
# `bootupdate` recovery is gone. The release no longer ships a fixed-slot tarball.
#
# LEGACY fixed-slot layout (OpenIPC build <= 2026-12-16): separate uImage @0x50000 and rootfs
# @0x250000, with a 64k factory partition at 0x7F0000 that survives. A camera installed this way
# is REFUSED by the current `sysupgrade` -> use `migrate-pb1` to move it to the split layout.
PB1_ENV_OFF, PB1_ENV_SIZE = 0x40000, 0x10000
PB1_FW_OFF = 0x50000
PB1_IMAGE_END = 0x7F0000
PB1_FW_MAX = PB1_IMAGE_END - PB1_FW_OFF           # 0x7A0000: firmware.bin must fit 0x50000..0x7F0000
PB1_BOOTCMD_TAIL = "sleep 3; sf probe 0; sf read 0xA1000000 0x50000 0x200000; bootm 0xA1000000"
PB1_BOOTARGS_SPLIT = ("mem=29M console=ttyS0,115200 panic=20 root=/dev/mtdblock3 rootfstype=squashfs init=/init "
                      "mtdparts=spi_flash:256k(boot),64k(env),-(firmware)")
# legacy fixed-slot (<= 2026-12-16):
PB1_KERN, PB1_KERN_MAX = 0x50000, 0x200000
PB1_ROOT, PB1_ROOT_MAX = 0x250000, 0x500000
PB1_BOOTARGS_FIXED = ("mem=29M console=ttyS0,115200 panic=20 root=/dev/mtdblock3 rootfstype=squashfs init=/init "
                      "mtdparts=spi_flash:256k(boot),64k(env),2048k(kernel),5120k(rootfs),640k(rootfs_data),64k(factory)")
UIMG_MAGIC = b"\x27\x05\x19\x56"


def _pb1_load_dump(path, require_stock):
    flash = open(path, "rb").read()
    if len(flash) != FLASH_MAX:
        sys.exit("--backup must be a full 8 MB PB1 dump (flash_8M.bin)")
    env = flash[PB1_ENV_OFF:PB1_ENV_OFF + PB1_ENV_SIZE]
    if struct.unpack_from("<I", env)[0] != zlib.crc32(env[4:]) & 0xffffffff:
        sys.exit("the backup's env at 0x40000 has a bad CRC -- not a PB1 dump?")
    pairs = env_parse(env)
    d = dict(pairs)
    if "spi_flash:" not in d.get("bootargs", ""):
        sys.exit("env bootargs %r has no spi_flash mtdparts -- not a PB1 (FH8856V100) dump?" % d.get("bootargs"))
    if require_stock and d.get("product") != "IF56N":
        sys.exit("env product=%r, expected IF56N -- not a stock PB1 dump (for migrate-pb1 use the OpenIPC dump)"
                 % d.get("product"))
    return flash, pairs


def _pb1_env_split(pairs, keep_bootupdate, mac, keep_ethaddr):
    bootcmd = ("bootupdate; " if keep_bootupdate else "") + PB1_BOOTCMD_TAIL
    new = {"bootargs": PB1_BOOTARGS_SPLIT, "bootcmd": bootcmd}
    if mac:
        new["ethaddr"] = ":".join("%02x" % b for b in parse_mac(mac))
    if keep_ethaddr:
        # migrate: the camera's ethaddr is its only MAC after the factory block is gone -> keep it
        return [(k, new.pop(k, v)) for k, v in pairs] + list(new.items())
    # build-pb1 on a stock dump: the env only has the 10:20:30:40:50:60 placeholder -> drop it
    # unless --mac (on the split layout there is no factory block left to read the MAC from).
    return [(k, new.pop(k, v)) for k, v in pairs if not (k == "ethaddr" and not mac)] + list(new.items())


def _pb1_write_split(flash, pairs, fw, out_path, note):
    if fw[:4] != UIMG_MAGIC:
        sys.exit("firmware.bin must start with a uImage (magic 27051956); got %s" % fw[:4].hex())
    if len(fw) > PB1_FW_MAX:
        sys.exit("firmware.bin is %#x bytes; it must fit 0x50000..0x7F0000 (<= %#x)" % (len(fw), PB1_FW_MAX))
    out = bytearray(b"\xff" * PB1_IMAGE_END)
    out[0:PB1_ENV_OFF] = flash[0:PB1_ENV_OFF]                 # vendor U-Boot kept byte for byte
    out[PB1_ENV_OFF:PB1_ENV_OFF + PB1_ENV_SIZE] = env_build(pairs, PB1_ENV_SIZE)
    out[PB1_FW_OFF:PB1_FW_OFF + len(fw)] = fw                 # uImage+squashfs; the rest stays 0xFF = fresh rootfs_data
    assert len(out) == PB1_IMAGE_END and out[0:PB1_ENV_OFF] == flash[0:PB1_ENV_OFF]
    if os.path.dirname(out_path):
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
    open(out_path, "wb").write(out)
    print("[build] %s written (%#x bytes = up to the factory block, which is NOT included). %s" % (out_path, PB1_IMAGE_END, note))
    print("[build] firmware.bin %#x B at 0x50000 (split: -(firmware) runs to the end of flash). env at 0x40000:" % len(fw))
    for k, v in env_parse(bytes(out[PB1_ENV_OFF:PB1_ENV_OFF + PB1_ENV_SIZE])):
        print("   %s=%s" % (k, v))
    return out


def cmd_build_pb1(a):
    split = bool(a.firmware)
    legacy = bool(a.uimage or a.rootfs)
    if split == legacy:
        sys.exit("give EITHER --firmware FILE (split layout, OpenIPC >= 2026-12-17) "
                 "OR --uimage U --rootfs R (legacy fixed-slot, build <= 12-16)")
    if legacy and not (a.uimage and a.rootfs):
        sys.exit("legacy fixed-slot needs BOTH --uimage and --rootfs")
    flash, pairs = _pb1_load_dump(a.backup, require_stock=True)

    if split:
        pairs = _pb1_env_split(pairs, not a.no_bootupdate, a.mac, keep_ethaddr=False)
        fw = open(a.firmware, "rb").read()
        _pb1_write_split(flash, pairs, fw, a.out, "split layout.")
        if not a.mac:
            print("[build] no ethaddr in the env: set it with `fw_setenv ethaddr <MAC>` on the first boot "
                  "-- the split layout overwrites the factory block, so the MAC cannot be read from it.")
    else:
        bootcmd = ("bootupdate; " if not a.no_bootupdate else "") + PB1_BOOTCMD_TAIL
        new = {"bootargs": PB1_BOOTARGS_FIXED, "bootcmd": bootcmd}
        if a.mac:
            new["ethaddr"] = ":".join("%02x" % b for b in parse_mac(a.mac))
        pairs = [(k, new.pop(k, v)) for k, v in pairs if not (k == "ethaddr" and not a.mac)] + list(new.items())
        uimg = open(a.uimage, "rb").read()
        root = open(a.rootfs, "rb").read()
        if uimg[:4] != UIMG_MAGIC or len(uimg) > PB1_KERN_MAX:
            sys.exit("bad uImage (magic/size)")
        if root[:4] != b"hsqs" or len(root) > PB1_ROOT_MAX:
            sys.exit("bad rootfs (magic/size)")
        out = bytearray(b"\xff" * PB1_IMAGE_END)
        out[0:PB1_ENV_OFF] = flash[0:PB1_ENV_OFF]
        out[PB1_ENV_OFF:PB1_ENV_OFF + PB1_ENV_SIZE] = env_build(pairs, PB1_ENV_SIZE)
        out[PB1_KERN:PB1_KERN + len(uimg)] = uimg
        out[PB1_ROOT:PB1_ROOT + len(root)] = root              # 0x750000-0x7EFFFF stays 0xFF = empty rootfs_data
        assert len(out) == PB1_IMAGE_END and out[0:PB1_ENV_OFF] == flash[0:PB1_ENV_OFF]
        if os.path.dirname(a.out):
            os.makedirs(os.path.dirname(a.out), exist_ok=True)
        open(a.out, "wb").write(out)
        print("[build] %s written (%#x bytes, LEGACY fixed-slot). env at 0x40000:" % (a.out, PB1_IMAGE_END))
        for k, v in env_parse(bytes(out[PB1_ENV_OFF:PB1_ENV_OFF + PB1_ENV_SIZE])):
            print("   %s=%s" % (k, v))
        print("[build] WARNING: the current OpenIPC `sysupgrade` REFUSES this fixed-slot layout. Use --firmware "
              "(split) unless you specifically need a <= 2026-12-16 build; a split camera can still `sysupgrade`.")
        if not a.mac:
            print("[build] no ethaddr in the env: OpenIPC takes the MAC from the factory block (nightly with "
                  "OpenIPC/firmware#3082), or `fw_setenv ethaddr <MAC from listen>` after the first boot.")
    print("[build] flash: fh_bootupdate.py flash --image %s --current <this camera's dump, or the same stock"
          " dump> --allow-env-block" % a.out)


def cmd_migrate_pb1(a):
    # An already-flashed OpenIPC PB1 on the OLD fixed-slot layout -> the split layout, as one
    # bootupdate image. The fixed-slot camera still has its factory block, so `bootupdate` works
    # one last time. We keep its U-Boot and its env `ethaddr`, rewrite the env to the split
    # bootargs/bootcmd, and put firmware.bin at 0x50000; the rest is left erased for a fresh
    # rootfs_data. After the write + a power-cycle, `sysupgrade -k -r` works as on a split camera.
    flash, pairs = _pb1_load_dump(a.backup, require_stock=False)
    eth = dict(pairs).get("ethaddr")
    if not a.mac and (not eth or eth.lower() == "10:20:30:40:50:60"):
        sys.exit("the dump's env has no real ethaddr (%r). On the split layout the factory block is overwritten "
                 "on the first boot, so the MAC has nowhere else to live. Set it on the camera first "
                 "(fw_setenv ethaddr <its MAC>) and re-dump, or pass --mac <its MAC>." % eth)
    pairs = _pb1_env_split(pairs, not a.no_bootupdate, a.mac, keep_ethaddr=True)
    fw = open(a.firmware, "rb").read()
    _pb1_write_split(flash, pairs, fw, a.out, "split layout (migrated from fixed-slot).")
    print("[migrate] flash it from the camera's own dump, then reboot and power-cycle once after it is up:")
    print("[migrate]   fh_bootupdate.py flash --image %s --current %s --allow-env-block --camera-broadcast <LAN bcast>"
          % (a.out, a.backup))
    print("[migrate] then `sysupgrade -k -r` works again. bootupdate recovery is gone after the first boot "
          "(it overwrites the factory block).")


# ---------------------------------------------------------------- factory-block
def parse_mac(s):
    h = s.replace(":", "").replace("-", "").strip()
    if len(h) != 12:
        sys.exit("bad MAC %r" % s)
    b = bytes.fromhex(h)
    if b[0] & 1:
        sys.exit("MAC %s is multicast (first byte odd)" % s)
    if b == bytes.fromhex("102030405060"):
        sys.exit("10:20:30:40:50:60 is the Fullhan placeholder, not a camera MAC")
    return b

def cmd_factory_block(a):
    # The vendor U-Boot's bootupdate only checks the magic at +0xF000. The MAC at +0xF00C is
    # only echoed as the camera ID; OpenIPC takes its MAC from env ethaddr. The first 512 bytes
    # are a per-unit (probably encrypted) record, likely read by the STOCK app: a block borrowed
    # from another camera is fine for OpenIPC + bootupdate, but going back to stock firmware with
    # it may give two cameras the same identity. Prefer the camera's own mtd5 when it exists.
    src = open(a.source, "rb").read()
    if len(src) == FLASH_MAX:
        src = src[FLASH_MAX - BLOCK64K:]             # a full 8 MB dump: take its last 64 KiB
    if len(src) != BLOCK64K:
        sys.exit("%s is %d bytes: expected the 64 KiB stock mtd5 (data) or a full 8 MB dump" % (a.source, len(src)))
    off = PRODUCT_INFO & 0xffff
    if src[off:off + 4] != PI_MAGIC:
        sys.exit("%s has no product info magic 12345678 at +0xF000 -- not a factory block" % a.source)
    blk = bytearray(src)
    old = bytes(blk[off + 0xC:off + 0x12])
    if a.mac:
        blk[off + 0xC:off + 0x12] = parse_mac(a.mac)
    if os.path.dirname(a.out):
        os.makedirs(os.path.dirname(a.out), exist_ok=True)
    open(a.out, "wb").write(blk)
    fmt = lambda b: ":".join("%02x" % x for x in b)
    print("[factory] %s written (64 KiB). magic OK; MAC %s -> %s" % (a.out, fmt(old), fmt(blk[off + 0xC:off + 0x12])))
    if a.mac and old != bytes(blk[off + 0xC:off + 0x12]):
        print("[factory] borrowed block: fine for OpenIPC + bootupdate; do not use it to go back to stock firmware")


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description="Fullhan vendor U-Boot bootupdate (HSBTUPV1) network flasher")
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("listen", help="print bootupdate try broadcasts, answer nothing")
    p.add_argument("--bind", default="", help="local IP of the NIC in the camera's L2 segment")
    p.add_argument("--timeout", type=int, default=120)
    p = sub.add_parser("flash", help="answer one camera and send an image")
    p.add_argument("--image", required=True)
    p.add_argument("--current", required=True, help="fresh full dump of this camera's flash (safety check)")
    p.add_argument("--size", help="bytes to send from offset 0 (multiple of 64 KiB; default: whole image)")
    p.add_argument("--allow-env-block", action="store_true", help="allow rewriting block 0x40000-0x4FFFF (env)")
    p.add_argument("--allow-drop-product-info", action="store_true",
                   help="allow an image that erases 0x7FF000 (disables bootupdate for good)")
    p.add_argument("--erase-config", action="store_true", help="flag bit 1: camera erases the vendor 'config' partition")
    p.add_argument("--erase-custom", action="store_true", help="flag bit 2: camera erases the vendor 'custom' partition")
    p.add_argument("--block", type=int, default=1024, help="payload per data packet (divides 64 KiB, <= 1024 is safe)")
    p.add_argument("--bind", default="")
    p.add_argument("--mac", help="only answer the camera with this MAC (from `listen`)")
    p.add_argument("--camera-broadcast", "--camera-ip", dest="camera_broadcast", metavar="BCAST",
                   help="SUBNET BROADCAST address of the camera's LAN, where the replies to the camera go (e.g. camera 10.2.1.251 with mask 255.255.255.0 -> 10.2.1.255). The camera has no IP while in U-Boot (it sends from 0.0.0.0) and accepts any destination, so this is not the camera's or the PC's IP. Default 255.255.255.255, which on a PC with several network cards may leave through the wrong one")
    p.add_argument("--server-ip", help="value for the camera's serverip (default 0.0.0.0, unused)")
    p.add_argument("--reply-ip", help="where the camera sends to (default 255.255.255.255)")
    p.add_argument("--timeout", type=int, default=180, help="seconds to wait for the camera's try")
    p.add_argument("--program-timeout", type=int, default=600)
    p.add_argument("--yes", action="store_true", help="do not ask before a writing transfer")
    p = sub.add_parser("factory-block", help="make a factory block from any stock mtd5 / flash_8M.bin, with a given MAC")
    p.add_argument("--from", dest="source", required=True,
                   help="stock mtd5.bin (64 KiB) or a full 8 MB dump; e.g. the repo's pb1/mtd_complete/mtd5 or pb4/mtd/mtd5")
    p.add_argument("--mac", help="this camera's MAC to write at +0xF00C (from mac.conf / the sticker); omit to keep it")
    p.add_argument("--out", required=True)
    p = sub.add_parser("build-pb4", help="build a PB4 OpenIPC image (split or legacy) with the env rewritten")
    p.add_argument("--backup", required=True, help="full 8 MB stock PB4 dump of this camera")
    p.add_argument("--firmware", help="SPLIT layout: firmware.bin.fh8856v200 (uImage + squashfs) placed at 0x50000; "
                                      "needs --mac (PB4 Linux cannot fw_setenv, split loses the factory block)")
    p.add_argument("--uimage", help="LEGACY fixed-slot: uImage.fh8856v200 (use with --rootfs)")
    p.add_argument("--rootfs", help="LEGACY fixed-slot: rootfs.squashfs.fh8856v200 (use with --uimage)")
    p.add_argument("--mac", help="ethaddr to store (MAC from mac.conf); REQUIRED for --firmware (split)")
    p.add_argument("--no-bootupdate", action="store_true", help="drop `bootupdate;` from bootcmd (loses network recovery)")
    p.add_argument("--out", required=True)
    p = sub.add_parser("migrate-pb4", help="move an already-flashed OpenIPC PB4 from the old fixed-slot layout to "
                                           "the split one (so `sysupgrade` stops refusing it)")
    p.add_argument("--backup", required=True,
                   help="full 8 MB dump of THIS OpenIPC camera (ssh: cat /dev/mtd0 .. /dev/mtd5 > current.bin)")
    p.add_argument("--firmware", required=True, help="firmware.bin.fh8856v200 (split), placed at 0x50000")
    p.add_argument("--mac", help="override the env ethaddr; default keeps the dump's own (PB4 Linux cannot fw_setenv, "
                                 "so this is the camera's only MAC after the factory block is gone)")
    p.add_argument("--no-bootupdate", action="store_true", help="drop `bootupdate;` from bootcmd")
    p.add_argument("--out", required=True)
    p = sub.add_parser("build-pb1", help="build a PB1 OpenIPC image (0x0-0x7EFFFF, factory block excluded) "
                                         "to install over stock without telnet")
    p.add_argument("--backup", required=True,
                   help="full 8 MB stock PB1 dump: this camera's, or ANY stock PB1 (U-Boot + env are identical)")
    p.add_argument("--firmware", help="SPLIT layout (OpenIPC >= 2026-12-17): firmware.bin.fh8856v100 "
                                      "(uImage + squashfs) from openipc.fh8856v100-nor-lite-split.tgz, placed at 0x50000")
    p.add_argument("--uimage", help="LEGACY fixed-slot (build <= 2026-12-16): uImage.fh8856v100 (use with --rootfs)")
    p.add_argument("--rootfs", help="LEGACY fixed-slot: rootfs.squashfs.fh8856v100 (use with --uimage)")
    p.add_argument("--mac", help="ethaddr to store (MAC from `listen`); omit = no ethaddr "
                                 "(split: set it on the first boot; legacy: MAC from the factory block)")
    p.add_argument("--no-bootupdate", action="store_true", help="drop `bootupdate;` from bootcmd (loses network recovery)")
    p.add_argument("--out", required=True)
    p = sub.add_parser("migrate-pb1", help="move an already-flashed OpenIPC PB1 from the old fixed-slot layout to "
                                           "the split one (so `sysupgrade` stops refusing it)")
    p.add_argument("--backup", required=True,
                   help="full 8 MB dump of THIS OpenIPC camera (ssh: cat /dev/mtd0 .. /dev/mtd5 > current.bin)")
    p.add_argument("--firmware", required=True,
                   help="firmware.bin.fh8856v100 (split) from openipc.fh8856v100-nor-lite-split.tgz")
    p.add_argument("--mac", help="override the env ethaddr; default keeps the dump's own (its MAC has no other home after)")
    p.add_argument("--no-bootupdate", action="store_true", help="drop `bootupdate;` from bootcmd")
    p.add_argument("--out", required=True)
    a = ap.parse_args()
    if a.cmd == "listen": cmd_listen(a)
    elif a.cmd == "flash": cmd_flash(a)
    elif a.cmd == "build-pb4": cmd_build_pb4(a)
    elif a.cmd == "migrate-pb4": cmd_migrate_pb4(a)
    elif a.cmd == "build-pb1": cmd_build_pb1(a)
    elif a.cmd == "migrate-pb1": cmd_migrate_pb1(a)
    elif a.cmd == "factory-block": cmd_factory_block(a)
    else: ap.print_help()

if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit("\ninterrupted (if data was still moving, the camera times out and writes nothing)")
