#!/usr/bin/env python3
# =============================================================================
# flash_openipc_pb4_v200.py  —  PB4 (Fullhan FH8856 V200 / GC4653) variant of
#                                pb1/flash_openipc_pb1.py (kept as a minimal diff)
#
#  PB4 DIFFERENCES vs PB1 (everything else is the PB1 code unchanged):
#   - partition table (mtd2 4352K, mtd3 576K), recon checks product=PB + FH8856V200
#   - U-Boot env is a 4 KiB block at 0x4F000 (NOT 64 KiB @0x40000); U-Boot CODE
#     runs up to 0x48380, so 0x40000-0x4F000 is U-Boot, not env -> BOOT_LEN=0x4F000
#   - bootargs: mem=36M, mtdparts device `spi0.0` (V200 kernel), *.fh8856v200 images
#   - the V200 kernel MTD erases only 64 KiB, so Linux fw_setenv CANNOT write the 4 KiB
#     env (verified live 2026-12-03: "MTD erase error ... Invalid argument", nothing
#     written). => --execute is REFUSED; the flash is done from U-Boot over UART with
#     the recipe this script prints (dry run = recon + verified backup + env read test).
#
#  !!! DESTRUCTIVE. RUN ONLY ON A CAMERA YOU INTEND TO FLASH !!!
#
#  Safety principle: as long as the camera does NOT REBOOT, the vendor Linux is
#  still running and we have telnet root -> everything can be reverted over the
#  network (ROLLBACK). The only point of no return is the reboot. Therefore,
#  BEFORE rebooting, the script pulls the whole flash back to the PC and VERIFIES
#  that everything was written correctly (U-Boot, env, kernel, rootfs). Only then
#  does it ask: reboot / rollback / leave. Without UART there is no recovery once
#  it has rebooted into a non-working system -> treat the first unit as sacrificial.
#
#  Method:
#   - telnet :2360 (root/ipc@hs66); mtd0 (U-Boot) is NOT overwritten, env is set
#     via OpenIPC fw_setenv (ARMv6KZ+musl, run through the /tmp/libc.so loader),
#     fw_env.config:  /dev/mtd0 0x4F000 0x1000 0x1000  (PB4; read OK, write refused)
#   - OpenIPC uImage -> 0x50000, rootfs -> 0x250000; "tiled" write along the VENDOR
#     partitions: flashcp -v mtd1..mtd4 (mtd3/4 are 0xFF = rootfs padding +
#     rootfs_data, so flashcp erases them). mtd5 (stock "data" = the factory block)
#     is identical to the backup and is SKIPPED, so it is never erased. mtd0 (U-Boot
#     code + env block) is left untouched; the env is changed with fw_setenv.
#   - env written literally (vendor U-Boot has no OpenIPC env variables) — the
#     values are the OpenIPC defaults.
#
#  PC requirements: python3, ncat (Nmap) -- and these files.
#
#  --openipc-dir LAYOUT (one flat folder; the script reads these exact names):
#    <openipc-dir>/
#      uImage.fh8856v200             <- from openipc.fh8856v200-nor-lite.tgz (OpenIPC/firmware
#      rootfs.squashfs.fh8856v200    <-   release "latest"); the .md5sum files may stay
#      flashcp                       <- rootfs bin/busybox, RENAMED to flashcp
#                                       (rootfs usr/sbin/flashcp is only a symlink to
#                                       busybox; busybox picks the applet from its name)
#      fw_printenv                   <- rootfs usr/sbin/fw_printenv (fw_setenv = same binary)
#      libc.so                       <- rootfs lib/libc.so (musl; also the ELF loader)
#      fw_env.config                 (written by the script itself)
#  Prepare it (Windows: tar is built in, 7-Zip reads squashfs):
#    tar -xzf openipc.fh8856v200-nor-lite.tgz -C <openipc-dir>
#    "C:\Program Files\7-Zip\7z.exe" e <openipc-dir>\rootfs.squashfs.fh8856v200 -o<openipc-dir> bin/busybox usr/sbin/fw_printenv lib/libc.so
#    ren <openipc-dir>\busybox flashcp
#  (Linux: tar -xzf ... -C D; unsquashfs -d R D/rootfs.squashfs.fh8856v200;
#   cp R/bin/busybox D/flashcp; cp R/usr/sbin/fw_printenv R/lib/libc.so D/)
#
#  --backup-dir OUTPUT (per camera -- keep it, it is the only copy of its factory data):
#    flash_8M.bin (full 8 MB, read twice + compared), mtd0.bin..mtd5.bin (vendor
#    partitions), vendor_mac.txt (MAC from mac.conf), stage/mtdN_new.bin (built slices)
#
#  Usage:
#    python flash_openipc_pb4_v200.py --ip 10.2.1.251 --openipc-dir ./openipc_v200/flashdir --backup-dir ./10.2.1.251
#        -> DRY RUN (recon + backup + build + tool test, NO writes) + U-Boot recipe
#    ... --execute          -> PB4: REFUSED (ENV_WRITABLE_FROM_LINUX=False); PB1 flow kept below
#    ... --execute --auto    -> non-interactive: verify OK -> reboot into OpenIPC;
#                               verify fail / exception -> rollback to vendor + reboot
# =============================================================================
import argparse, os, shutil, socket, subprocess, sys, time, hashlib, binascii, struct

TELNET_PORT = 2360
USER, PWD = b"root", b"ipc@hs66"

TOTAL = 0x800000
VEND = [("mtd0",0x00000,0x50000),("mtd1",0x50000,0x280000),("mtd2",0x2D0000,0x440000),
        ("mtd3",0x710000,0x90000),("mtd4",0x7A0000,0x50000),("mtd5",0x7F0000,0x10000)]
BOOT_LEN  = 0x4F000           # PB4: U-Boot code runs to 0x48380 -> everything below the env is U-Boot
ENV_OFF, ENV_SIZE = 0x4F000, 0x1000   # PB4: 4 KiB env (CRC-valid in the dump and live)
KERN_OFF, KERN_MAX = 0x50000, 0x200000
ROOT_OFF, ROOT_MAX = 0x250000, 0x500000
RDATA_OFF = 0x750000
# Last 64 KiB = vendor factory block: product info at 0x7FF000 (magic 0x12345678, factory MAC at +0x0C).
# KEPT from the backup: U-Boot `bootupdate` (network recovery) returns early without it.
FACTORY_OFF = 0x7F0000
FW_ENV_CONFIG = "/dev/mtd0 0x4F000 0x1000 0x1000\n"   # READ works; WRITE -> EINVAL (64 KiB erase only)
ENV_WRITABLE_FROM_LINUX = False   # PB4: see header. Only flip after a live write round-trip succeeds.
BOOTARGS = ("mem=36M console=ttyS0,115200 panic=20 root=/dev/mtdblock3 "
            "rootfstype=squashfs init=/init "
            "mtdparts=spi0.0:256k(boot),64k(env),2048k(kernel),5120k(rootfs),640k(rootfs_data),64k(factory)")
# U-Boot recovery pause: on this board NO key stops autoboot ("Hit any key to stop
# autoboot" counts down and boots regardless). So bootcmd starts with `sleep N`, which
# U-Boot's sleep DOES abort on Ctrl-C -> drops to the U-Boot> prompt over UART. Proven on
# a real PB1 (OpenIPC/firmware#1610; OpenIPC wiki PR #673). Set to 0 to disable the pause
# (then a bad flash is only recoverable by shorting the SPI-flash pins).
BOOT_SLEEP = 3
# Keep the vendor U-Boot's network flasher: `bootupdate` broadcasts to UDP 10088 for ~3 s at
# every boot and, if tools/fh_bootupdate.py answers from the same L2 segment, takes a raw
# flash image (CRC32-checked, identical 64 KiB blocks skipped) -> UART-free recovery even if
# OpenIPC does not boot. Without an SD card or a server it just times out and returns.
KEEP_BOOTUPDATE = True
BOOTCMD = (("bootupdate; " if KEEP_BOOTUPDATE else "")
           + ("sleep %d; " % BOOT_SLEEP if BOOT_SLEEP > 0 else "")
           + "sf probe 0; sf read 0xA1000000 0x50000 0x200000; bootm 0xA1000000")

IAC=255; DO,DONT,WILL,WONT,SB,SE=253,254,251,252,250,240

# ---------------- telnet ----------------
def _neg(sock,data,out):
    i=0; rep=bytearray()
    while i<len(data):
        b=data[i]
        if b==IAC:
            if i+1>=len(data): break
            c=data[i+1]
            if c in (DO,DONT): rep+=bytes([IAC,WONT,data[i+2]]); i+=3; continue
            if c in (WILL,WONT): rep+=bytes([IAC,DONT,data[i+2]]); i+=3; continue
            if c==SB:
                j=i+2
                while j<len(data)-1 and not(data[j]==IAC and data[j+1]==SE): j+=1
                i=j+2; continue
            i+=2; continue
        out.append(b); i+=1
    if rep: sock.sendall(bytes(rep))

def _recv_until(s,pats,timeout):
    s.settimeout(1.0); out=bytearray(); end=time.time()+timeout
    pats=[p.encode() if isinstance(p,str) else p for p in pats]
    while time.time()<end:
        try:
            ch=s.recv(4096)
            if not ch: break
            _neg(s,ch,out)
            for p in pats:
                if p in bytes(out): return bytes(out),p
        except socket.timeout: continue
    return bytes(out),None

class Cam:
    def __init__(self,ip): self.ip=ip; self.s=None
    def login(self):
        self.s=socket.create_connection((self.ip,TELNET_PORT),timeout=15)
        _recv_until(self.s,["ogin:"],15); self.s.sendall(USER+b"\n")
        _recv_until(self.s,["assword"],15); self.s.sendall(PWD+b"\n")
        buf,_=_recv_until(self.s,["# ","#"],15)
        if b"#" not in buf: raise RuntimeError("login failed: "+repr(buf[-120:]))
    def run(self,cmd,timeout=90):
        m="___CE_%d___"%(int(time.time()*1e6)%1000000)
        sm=m[:4]+'""'+m[4:]
        self.s.sendall((cmd+" ; echo "+sm+"\n").encode())
        out,_=_recv_until(self.s,[m],timeout)
        txt=out.decode("utf-8","replace").split(m)[0]
        return txt.split("\n",1)[1].rstrip() if "\n" in txt else txt.rstrip()
    def close(self):
        try: self.s.sendall(b"exit\n"); self.s.close()
        except Exception: pass

# ---------------- ncat ----------------
def _ncat(a,**k): return subprocess.run([NCAT]+a,**k)
def find_ncat(path):
    # ncat (from Nmap) moves the dumps/images between the PC and the camera. Accept the
    # given path with or without .exe, else whatever `ncat` is on PATH; otherwise stop
    # BEFORE touching the camera with a clear message instead of a WinError traceback.
    for c in (path, (path or "") + ".exe"):
        if c and os.path.isfile(c): return c
    w = shutil.which("ncat")
    if w: return w
    sys.exit("ncat not found (looked for %r and on PATH).\n"
             "Install Nmap (it includes ncat): https://nmap.org/download.html#windows\n"
             "or pass --ncat <full path to ncat.exe>." % path)
def push_file(ip,port,path):
    with open(path,"rb") as f: return _ncat(["--send-only","--wait","15",ip,str(port)],stdin=f).returncode
def pull_bytes(ip,port,timeout=180):
    r=_ncat(["--recv-only","--wait","60",ip,str(port)],stdout=subprocess.PIPE,timeout=timeout)
    return r.stdout

# ---------------- inetd helpers on the camera ----------------
def inetd_start(cam, lines):   # lines: list of "PORT ... sh /tmp/x.sh"
    cam.run("printf '%s\\n' > /tmp/g.conf"%("\\n".join(lines)))
    cam.run("busybox inetd /tmp/g.conf; sleep 1")
def inetd_stop(cam):
    for p in cam.run("ps 2>/dev/null | grep 'g.conf' | grep -v grep | awk '{print $1}'").split():
        cam.run("kill %s"%p)
    cam.run("rm -f /tmp/g.conf")

# ---------------- steps ----------------
def recon(cam):
    prod=cam.run("cat /usr/app/product"); mtd=cam.run("cat /proc/mtd")
    print("[recon] "+cam.run("grep Hardware /proc/cpuinfo").strip())
    print("[recon] product:\n  "+prod.replace("\n","\n  "))
    hw=cam.run("grep Hardware /proc/cpuinfo").replace(" ","")
    if not ("product=PB" in prod and "FH8856V200" in hw and "mtd2: 00440000" in mtd
            and "mtd3: 00090000" in mtd and "mtd1: 00280000" in mtd):
        raise RuntimeError("does NOT match PB4/FH8856V200 layout — REFUSING.\n"+mtd)
    print("[recon] OK: PB4 / FH8856V200")

def dump_flash(cam, ip):
    cam.run("printf 'exec cat /dev/mtd0 /dev/mtd1 /dev/mtd2 /dev/mtd3 /dev/mtd4 /dev/mtd5\\n' > /tmp/d.sh")
    inetd_start(cam, ["29000 stream tcp nowait root /bin/sh sh /tmp/d.sh"])
    data=pull_bytes(ip,29000)
    inetd_stop(cam); cam.run("rm -f /tmp/d.sh")
    if len(data)!=TOTAL: raise RuntimeError("dump is %d B (expected %d)"%(len(data),TOTAL))
    return data

def backup(cam, ip, outdir):
    os.makedirs(outdir,exist_ok=True)
    a=dump_flash(cam,ip); b=dump_flash(cam,ip)
    if a!=b: raise RuntimeError("the 2 dumps differ — unreliable transfer, ABORTING")
    open(os.path.join(outdir,"flash_8M.bin"),"wb").write(a)
    for n,off,sz in VEND: open(os.path.join(outdir,n+".bin"),"wb").write(a[off:off+sz])
    print("[backup] OK 8MB (2x match) SHA256=%s"%hashlib.sha256(a).hexdigest())
    return a

def build_full(backup8m, openipc_dir):
    full=bytearray(b"\xff"*TOTAL)
    full[0:0x50000]=backup8m[0:0x50000]     # vendor U-Boot + env (env is later edited by fw_setenv)
    full[FACTORY_OFF:TOTAL]=backup8m[FACTORY_OFF:TOTAL]   # factory product info + factory MAC (bootupdate needs it)
    uimg=open(os.path.join(openipc_dir,"uImage.fh8856v200"),"rb").read()
    root=open(os.path.join(openipc_dir,"rootfs.squashfs.fh8856v200"),"rb").read()
    if len(uimg)>KERN_MAX: raise RuntimeError("uImage > 2048k")
    if len(root)>ROOT_MAX: raise RuntimeError("rootfs > 5120k")
    if root[:4]!=b"hsqs": raise RuntimeError("rootfs is not squashfs")
    full[KERN_OFF:KERN_OFF+len(uimg)]=uimg
    full[ROOT_OFF:ROOT_OFF+len(root)]=root
    print("[build] uImage %dB @0x50000, rootfs %dB @0x250000"%(len(uimg),len(root)))
    return bytes(full), uimg, root

def write_slices(full, stage):
    os.makedirs(stage,exist_ok=True); sl={}
    for n,off,sz in VEND:
        sl[n]=os.path.join(stage,n+"_new.bin"); open(sl[n],"wb").write(full[off:off+sz])
    return sl

def upload_tools(cam, ip, openipc_dir):
    cam.run("printf 'exec cat > /tmp/flashcp\\n' > /tmp/t1.sh;"
            "printf 'exec cat > /tmp/libc.so\\n' > /tmp/t2.sh;"
            "printf 'exec cat > /tmp/fw_printenv\\n' > /tmp/t3.sh;"
            "printf 'exec cat > /tmp/fw_env.config\\n' > /tmp/t4.sh")
    inetd_start(cam, ["2910%d stream tcp nowait root /bin/sh sh /tmp/t%d.sh"%(i,i) for i in (1,2,3,4)])
    cfg=os.path.join(openipc_dir,"fw_env.config"); open(cfg,"w",newline="\n").write(FW_ENV_CONFIG)
    tools=[(29101,os.path.join(openipc_dir,"flashcp"),"/tmp/flashcp"),
           (29102,os.path.join(openipc_dir,"libc.so"),"/tmp/libc.so"),
           (29103,os.path.join(openipc_dir,"fw_printenv"),"/tmp/fw_printenv"),
           (29104,cfg,"/tmp/fw_env.config")]
    for port,local,_ in tools: push_file(ip,port,local)
    inetd_stop(cam)
    # verify nothing got truncated (size on camera == local size)
    for _,local,remote in tools:
        exp=os.path.getsize(local)
        got=cam.run("wc -c < %s 2>/dev/null"%remote).strip()
        if got!=str(exp):
            raise RuntimeError("Upload %s incomplete: camera %s B, local %d B"%(remote,got,exp))
    # symlinks for busybox-multicall applets (dispatch by basename of argv[0]):
    #   fw_setenv -> fw_printenv ; watchdog -> flashcp (OpenIPC flashcp IS busybox)
    cam.run("chmod +x /tmp/flashcp /tmp/libc.so /tmp/fw_printenv; "
            "ln -sf /tmp/fw_printenv /tmp/fw_setenv; ln -sf /tmp/flashcp /tmp/watchdog; mkdir -p /var/lock")
    env=fw_printenv(cam)
    if "bootcmd=" not in env: raise RuntimeError("fw_printenv does not work:\n"+env)
    print("[tools] OK — fw_printenv reads env")
    return env

def fw_printenv(cam):
    return cam.run("/tmp/libc.so /tmp/fw_printenv -c /tmp/fw_env.config 2>&1")
def fw_getvar(env, key):
    for l in env.splitlines():
        if l.startswith(key+"="): return l[len(key)+1:]
    return None

def _valid_mac(m):
    if not m: return False
    p=m.split(":")
    return len(p)==6 and all(len(x)==2 and all(c in "0123456789abcdefABCDEF" for c in x) for x in p)

def read_vendor_mac(cam):
    # The vendor stores the MAC in mtd4 (config) in /tmp/etc/config/mac.conf -> `mac=...`
    # (setmac.sh applies it to eth0). READ it BEFORE quiesce (which unmounts
    # /tmp/etc/config, and the flash erases mtd4). If we then set it into the env
    # `ethaddr` after flashing, OpenIPC's check_mac leaves it alone (it only replaces
    # the placeholder 10:20:30:40:50:60) -> the camera keeps the original MAC -> the
    # SAME DHCP lease/IP as the vendor.
    mac=None
    out=cam.run("cat /tmp/etc/config/mac.conf 2>/dev/null")
    for l in out.splitlines():
        if l.lower().startswith("mac="): mac=l.split("=",1)[1].strip()
    if not _valid_mac(mac):   # fallback: live eth0 address (the actual wire MAC)
        mac=cam.run("cat /sys/class/net/eth0/address 2>/dev/null").strip()
    if not _valid_mac(mac): return None
    if mac.lower()=="10:20:30:40:50:60": return None  # placeholder -> OpenIPC makes a stable 02:
    return mac

def push_to_file(cam, ip, port, localpath, remotefile):
    cam.run("printf 'exec cat > %s\\n' > /tmp/w.sh"%remotefile)
    inetd_start(cam, ["%d stream tcp nowait root /bin/sh sh /tmp/w.sh"%port])
    push_file(ip,port,localpath); inetd_stop(cam); cam.run("rm -f /tmp/w.sh")

def flashcp_part(cam, ip, name, localpath, port):
    push_to_file(cam,ip,port,localpath,"/tmp/%s_new.bin"%name)
    expect=os.path.getsize(localpath)
    sz=cam.run("wc -c < /tmp/%s_new.bin"%name).strip()
    print("[flash] %s: uploaded %s/%d B -> flashcp -v /dev/%s"%(name,sz,expect,name))
    if sz!=str(expect):
        cam.run("rm -f /tmp/%s_new.bin"%name)
        raise RuntimeError("%s: upload to camera incomplete (%s/%d B) — TRANSFER, not flash. "
                            "flashcp was NOT called."%(name,sz,expect))
    # flashcp -v prints "Verifying kb" both on SUCCESS and as a phase heading before a
    # "verification mismatch" error — the substring "verif" does NOT distinguish
    # success from failure. The only reliable signal is the exit code + absence of
    # "mismatch"/"fail" in the text.
    # ARM1176 @ ~600 BogoMIPS, SPI NOR erase+write+verify is slow — scale timeout by
    # size (min 180 s, ~1 s/16 KB + margin), not a fixed 240 s for every partition.
    tmo = max(180, expect // 16384 + 120)
    out=cam.run("/tmp/libc.so /tmp/flashcp -v /tmp/%s_new.bin /dev/%s 2>&1; echo FLASHCP_RC=$?"
                %(name,name),timeout=tmo)
    print("  "+out.replace("\n","\n  "))
    cam.run("rm -f /tmp/%s_new.bin"%name)
    rc_ok = "FLASHCP_RC=0" in out
    bad = any(x in out.lower() for x in ("mismatch","fail","error"))
    if not rc_ok or bad:
        raise RuntimeError("flashcp %s FAILED (rc_ok=%s, bad_text=%s):\n%s"%(name,rc_ok,bad,out))

def start_watchdog_feeder(cam):
    # The HW watchdog is held and fed by ipcam via IOCTL (WDIOC_KEEPALIVE) — `echo >`
    # does NOT feed it (verified live: the camera rebooted anyway). We feed it with the
    # OpenIPC busybox 'watchdog' applet (symlink /tmp/watchdog -> /tmp/flashcp), which
    # can do ioctl keepalive + extend the timeout to 60 s (WDIOC_SETTIMEOUT).
    # /dev/watchdog is single-open: while ipcam holds it, the applet's open fails. So it
    # runs in a TIGHT retry loop (usleep 0.2 s) and grabs the fd the moment ipcam
    # releases it (after SIGTERM, a clean release). Once the applet opens, it runs
    # -F foreground and feeds forever. Verified live: after SIGTERM to ipcam the applet
    # took over and the camera survived.
    # The subshell SURVIVES even the telnet session closing (reparented to init) — a
    # safety plus: if the script dies, the watchdog keeps being fed and the camera does
    # not reboot into a half-written state.
    out=cam.run("( while true; do /tmp/libc.so /tmp/watchdog -F -T 60 -t 2 /dev/watchdog 2>/dev/null && break; "
                "usleep 200000; done ) >/dev/null 2>&1 & echo $! > /tmp/wd.pid; echo WDPID=$(cat /tmp/wd.pid)")
    for tok in out.split():
        if tok.startswith("WDPID="): return tok.split("=",1)[1].strip()
    return None

def stop_watchdog_feeder(cam):
    # kill both the retry subshell and the running applet (the applet holds /dev/watchdog)
    cam.run("[ -f /tmp/wd.pid ] && kill -9 $(cat /tmp/wd.pid) 2>/dev/null; "
            "for p in $(ps|grep '/tmp/watchdog -F'|grep -v grep|awk '{print $1}'); do kill -9 $p 2>/dev/null; done; "
            "rm -f /tmp/wd.pid")

def _watchdog_applet_running(cam):
    return bool(cam.run("ps 2>/dev/null | grep '/tmp/watchdog -F' | grep -v grep").strip())

def _pids(cam, pattern):
    # return ONLY numeric PIDs (the telnet capture occasionally mixes in a sentinel
    # fragment — that must never reach `kill`)
    out=cam.run("ps 2>/dev/null | grep '%s' | grep -v grep | awk '{print $1}'"%pattern)
    return [t for t in out.split() if t.isdigit()]

def quiesce(cam):
    # 1) vendor safeguard: run.sh will `exit` instead of `reboot` after ipcam dies
    cam.run("touch /tmp/upgrade.flag")
    # 2) start the retry watchdog feeder BEFORE we touch ipcam (it spins and grabs the
    #    fd the instant ipcam releases it)
    start_watchdog_feeder(cam)
    ipp=_pids(cam,"/tmp/ipcam")
    thp=_pids(cam,"/usr/app/bin/thttpd")
    if not ipp:
        raise RuntimeError("ipcam PID not found — unexpected state, ABORTING")
    print("[quiesce] ipcam=%s thttpd=%s — SIGTERM (graceful ~15 s, feeds wd), applet takes over"%(ipp,thp))
    # 3) kill -TERM (NOT -9!): ipcam shuts down gracefully and keeps feeding the watchdog
    #    until it exits, then CLEANLY releases the fd -> the applet grabs it. (kill -9
    #    causes a 4-5 s teardown and the reboot wins the race for the fd — verified live
    #    that -9 bricks.)
    cam.run("kill -TERM %s %s 2>/dev/null"%(" ".join(ipp)," ".join(thp)))
    # 4) wait (up to 25 s) until ipcam actually exits; then verify the applet took over
    res=cam.run("n=0; while ps|grep /tmp/ipcam|grep -v grep >/dev/null && [ $n -lt 25 ]; do n=$((n+1)); sleep 1; done; "
                "echo WAITED=${n}s ipcam_left=[$(ps|grep /tmp/ipcam|grep -v grep|awk '{print $1}')] "
                "wdog=[$(ps|grep '/tmp/watchdog -F'|grep -v grep|awk '{print $1}')]", timeout=45)
    print("[quiesce] %s"%res.strip())
    if "ipcam_left=[]" not in res:
        raise RuntimeError("ipcam did not exit within 25 s after SIGTERM — ABORTING (watchdog still on ipcam)")
    if not _watchdog_applet_running(cam):
        raise RuntimeError("watchdog applet did NOT take over /dev/watchdog — ABORTING (HW reboot risk). "
                           "The camera will soon reboot into the vendor FW (flash did not start).")
    # 5) run.sh should exit thanks to upgrade.flag; otherwise kill it (its children survive)
    rsp=_pids(cam,"run.sh")
    if rsp: cam.run("kill -9 %s 2>/dev/null"%" ".join(rsp))
    # 6) best-effort umount of the partitions we overwrite (jffs2 GC would otherwise clash)
    for mp in ("/usr/app","/tmp/etc/custom","/tmp/etc/config"):
        cam.run("umount -f %s 2>/dev/null"%mp)
    print("[quiesce] OK — ipcam gracefully stopped, watchdog fed by the OpenIPC applet (ioctl)")

def _same_file(a, b):
    try:
        return open(a, "rb").read() == open(b, "rb").read()
    except OSError:
        return False

def do_flash(cam, ip, slices, backup_dir=None):
    # NOTE: call this only AFTER quiesce(cam). flashcp mtd1..mtd4 from the tiled slices.
    # mtd3/4 are 0xFF (rootfs padding + rootfs_data) -> flashcp erases and VERIFIES them.
    # A slice identical to the camera's backup is SKIPPED: that is always mtd5 (stock "data"
    # = the factory block, kept as-is), so the factory data is never erased and rewritten.
    # No dependency on /usr/app/bin (that lives on mtd2, which we erase).
    for i,name in enumerate(("mtd1","mtd2","mtd3","mtd4","mtd5")):
        if backup_dir and _same_file(slices[name], os.path.join(backup_dir, name+".bin")):
            print("[flash] %s: identical to the backup -> not written"%name); continue
        flashcp_part(cam,ip,name,slices[name],29201+i)

def set_env(cam, bootargs, bootcmd):
    cam.run("/tmp/libc.so /tmp/fw_setenv -c /tmp/fw_env.config bootargs '%s'"%bootargs)
    cam.run("/tmp/libc.so /tmp/fw_setenv -c /tmp/fw_env.config bootcmd '%s'"%bootcmd)

def verify_readback(cam, ip, orig8m, uimg, root):
    print("[verify] pulling the flash back to the PC for checking…")
    rb=dump_flash(cam,ip)
    issues=[]
    # U-Boot code (0..0x40000) unchanged
    if rb[0:BOOT_LEN]!=orig8m[0:BOOT_LEN]: issues.append("U-Boot code (0x0-%#x) DIFFERS from original"%BOOT_LEN)
    # env: valid CRC + contains the new bootargs/bootcmd
    env=rb[ENV_OFF:ENV_OFF+ENV_SIZE]
    crc_stored=struct.unpack("<I",env[:4])[0]; crc_calc=binascii.crc32(env[4:])&0xffffffff
    if crc_stored!=crc_calc: issues.append("env CRC mismatch (0x%08X != 0x%08X)"%(crc_stored,crc_calc))
    if BOOTARGS.encode() not in env: issues.append("env does NOT contain the new bootargs")
    if BOOTCMD.encode() not in env: issues.append("env does NOT contain the new bootcmd")
    if BOOT_SLEEP > 0 and (b"sleep %d; " % BOOT_SLEEP) not in env:
        issues.append("env bootcmd has NO 'sleep' recovery pause -> Ctrl-C cannot stop "
                      "U-Boot autoboot over UART (only shorting the flash pins could recover)")
    # kernel
    if rb[KERN_OFF:KERN_OFF+len(uimg)]!=uimg: issues.append("kernel (uImage) MISMATCH")
    if set(rb[KERN_OFF+len(uimg):ROOT_OFF])!={0xFF}: issues.append("gap after kernel is not 0xFF")
    # rootfs
    if rb[ROOT_OFF:ROOT_OFF+len(root)]!=root: issues.append("rootfs MISMATCH")
    if set(rb[ROOT_OFF+len(root):RDATA_OFF])!={0xFF}: issues.append("gap after rootfs is not 0xFF")
    # rootfs_data erased
    if set(rb[RDATA_OFF:FACTORY_OFF])!={0xFF}: issues.append("rootfs_data (0x750000-0x7F0000) is not erased")
    if rb[FACTORY_OFF:TOTAL]!=orig8m[FACTORY_OFF:TOTAL]: issues.append("factory block (0x7F0000) differs from the backup")
    if issues:
        print("[verify] FAILED:"); [print("   - "+x) for x in issues]; return False
    print("[verify] ALL GOOD: U-Boot preserved, env new (CRC OK), kernel+rootfs match, rootfs_data erased")
    return True

def rollback(cam, ip, backup_dir, orig_bootargs, orig_bootcmd):
    print("[rollback] restoring the original firmware…")
    for i,name in enumerate(("mtd1","mtd2","mtd3","mtd4","mtd5")):
        p=os.path.join(backup_dir,name+".bin")
        if _same_file(p, os.path.join(backup_dir,"stage",name+"_new.bin")):
            print("[rollback] %s: was not changed -> not rewritten"%name); continue
        flashcp_part(cam,ip,name,p,29301+i)
    if orig_bootargs is not None: set_env(cam, orig_bootargs, orig_bootcmd)
    print("[rollback] verifying…")
    rb=dump_flash(cam,ip); ok=True
    for name,off,sz in VEND[1:]:
        want=open(os.path.join(backup_dir,name+".bin"),"rb").read()
        if rb[off:off+sz]!=want: print("   - %s MISMATCH after rollback"%name); ok=False
    print("[rollback] "+("original restored" if ok else "rollback INCOMPLETE — WARNING"))
    return ok

def cleanup_tmp(cam):
    cam.run("rm -f /tmp/flashcp /tmp/libc.so /tmp/fw_printenv /tmp/fw_setenv /tmp/fw_env.config "
            "/tmp/t?.sh /tmp/w.sh /tmp/g.conf /tmp/*_new.bin")

def print_uart_recipe(mac):
    # PB4: the env can only be written by U-Boot itself (saveenv), so the flash is done there.
    print("\n"+"="*74)
    print("PB4 FLASH FROM U-BOOT (UART + TFTP). Put uImage.fh8856v200 + rootfs.squashfs.fh8856v200")
    print("on a TFTP server. Power-cycle and press Ctrl-C REPEATEDLY from power-on: no key stops the")
    print("'Hit any key' countdown on the vendor U-Boot (PB1, wiki install-fullhan); Ctrl-C stops the")
    print("stock `bootupdate` check that follows and drops to U-Boot>. Then:")
    print("-"*74)
    print("setenv ipaddr 192.168.1.10; setenv serverip 192.168.1.2")
    print("setenv bootargs '%s'"%BOOTARGS)
    print("setenv bootcmd '%s'"%BOOTCMD)
    if mac: print("setenv ethaddr %s      # original MAC -> same DHCP IP (OpenIPC cannot set it later)"%mac)
    print("saveenv")
    print("tftp 0xa1000000 uImage.fh8856v200; sf probe 0; sf erase 0x50000 0x200000; sf write 0xa1000000 0x50000 ${filesize}")
    print("tftp 0xa1000000 rootfs.squashfs.fh8856v200; sf erase 0x250000 0x500000; sf write 0xa1000000 0x250000 ${filesize}")
    print("sf erase 0x750000 0xa0000      # rootfs_data ONLY -- never the factory block at 0x7F0000")
    print("reset")
    print("# NEVER erase below 0x50000 (U-Boot code + env). Recovery over UART: Ctrl-C during the")
    print("# bootcmd's bootupdate or 'sleep %d', then repeat the tftp/sf lines. Recovery WITHOUT UART:"%BOOT_SLEEP)
    print("# bootcmd keeps `bootupdate` -> run tools/fh_bootupdate.py flash ... on a PC in the same")
    print("# L2 segment and power-cycle the camera.")
    print("-"*74)
    print("AFTER THE FIRST OpenIPC BOOT (ssh root@<ip>): let OpenIPC READ the vendor env, so check_mac")
    print("picks up the ethaddr set above (its env auto-search cannot find a 4 KiB env). Read-only:")
    print("fw_setenv still fails with EINVAL, harmlessly. NEVER point it at '/dev/mtd1 0x0 0x10000'")
    print("(that 64 KiB block holds the end of the U-Boot code):")
    print("  echo '/dev/mtd1 0xF000 0x1000 0x1000' > /etc/fw_env.config; fw_printenv ethaddr; reboot")
    print("="*74)

def ask(prompt, choices):
    while True:
        a=input(prompt).strip().lower()
        if a in choices: return a
        print("enter one of: "+", ".join(choices))

def main():
    ap=argparse.ArgumentParser(description="PB4/FH8856V200 -> OpenIPC: dry run + U-Boot recipe (--execute refused, see header)")
    ap.add_argument("--ip",required=True,help="IP of the camera to flash")
    ap.add_argument("--openipc-dir",required=True)
    ap.add_argument("--backup-dir",required=True)
    ap.add_argument("--ncat",default=r"C:\Program Files (x86)\Nmap\ncat.exe",help="path to ncat (Nmap); default: the Nmap install dir, else ncat on PATH")
    ap.add_argument("--execute",action="store_true",help="actually write (otherwise DRY RUN)")
    ap.add_argument("--auto",action="store_true",
                    help="non-interactive policy: verify OK -> reboot into OpenIPC; "
                         "verify fail / exception -> rollback to vendor + reboot")
    a=ap.parse_args()
    global NCAT; NCAT=find_ncat(a.ncat)

    cam=Cam(a.ip); cam.login()
    try:
        recon(cam)
        orig=backup(cam,a.ip,a.backup_dir)
        full,uimg,root=build_full(orig,a.openipc_dir)
        slices=write_slices(full, os.path.join(a.backup_dir,"stage"))
        env0=upload_tools(cam,a.ip,a.openipc_dir)
        oba,obc=fw_getvar(env0,"bootargs"),fw_getvar(env0,"bootcmd")   # for rollback
        print("[env] original bootcmd: %s"%obc)
        vendor_mac=read_vendor_mac(cam)   # READ BEFORE quiesce (it unmounts /tmp/etc/config)
        if vendor_mac:
            os.makedirs(a.backup_dir,exist_ok=True)
            with open(os.path.join(a.backup_dir,"vendor_mac.txt"),"w") as f: f.write(vendor_mac+"\n")
            print("[mac] vendor MAC: %s  (saved to %s/vendor_mac.txt)"%(vendor_mac,a.backup_dir))
        else:
            print("[mac] vendor MAC: not found/placeholder -> OpenIPC will make a stable 02: address")

        if not a.execute or not ENV_WRITABLE_FROM_LINUX:
            print_uart_recipe(vendor_mac)
            print("\n=== DRY RUN DONE — NOTHING was written to flash. ===")
            if a.execute:
                print("--execute REFUSED on PB4: Linux fw_setenv cannot write the 4 KiB env at 0x4F000")
                print("(64 KiB erase only) -> the camera would get the new kernel but the OLD bootargs/bootcmd.")
            print("Backup in %s, slices in stage/. Flash from U-Boot with the recipe above."%a.backup_dir)
            cleanup_tmp(cam); return

        print("\n!!! LIVE FLASH of camera %s — Ctrl-C within 5 s to cancel !!!"%a.ip); time.sleep(5)
        quiesced=False
        try:
            quiesce(cam); quiesced=True   # from here ipcam is dead, watchdog fed by the feeder
            do_flash(cam,a.ip,slices,a.backup_dir)
            set_env(cam,BOOTARGS,BOOTCMD)
            if vendor_mac:
                # keep the original MAC -> same DHCP IP; OpenIPC check_mac leaves a non-placeholder alone
                cam.run("/tmp/libc.so /tmp/fw_setenv -c /tmp/fw_env.config ethaddr '%s'"%vendor_mac)
                got=fw_getvar(fw_printenv(cam),"ethaddr")
                print("[mac] ethaddr set to %s (env readback: %s) -> OpenIPC keeps the original MAC (same IP)"
                      %(vendor_mac,got))
                if (got or "").lower()!=vendor_mac.lower():
                    # not fatal: the flash is fine, only the IP would differ -> warn, don't roll back
                    print("[mac] WARNING: ethaddr readback does not match — the camera may get a different IP.")
            ok=verify_readback(cam,a.ip,orig,uimg,root)
        except Exception as e:
            print("\n!!! EXCEPTION during flash: %s"%e)
            if not quiesced:
                # quiesce did not even finish -> ipcam may still be alive and feeding the
                # watchdog, no partition overwritten. Safe state; stop the feeder to be tidy.
                print("(Flash did not start — camera in its original state.)")
                stop_watchdog_feeder(cam); cleanup_tmp(cam); return
            # We are past quiesce: ipcam dead, partitions partially overwritten. The feeder
            # holds the watchdog, so the camera does NOT reboot on its own — but it is in a
            # broken state. Auto-rollback to vendor + reboot is the safest option.
            print("Flash is HALF-DONE. The feeder holds the camera (it won't reboot itself).")
            print("Performing ROLLBACK to the original and rebooting into the vendor FW…")
            _safe_rollback_reboot(cam,a.ip,a.backup_dir,oba,obc)
            return

        if not ok:
            print("\nVerification FAILED. The feeder keeps the watchdog fed (the camera won't")
            print("reboot on its own), but the written image is BAD — rebooting into it would likely brick it.")
            if a.auto or ask("ROLLBACK to original + reboot into vendor (STRONGLY recommended)? [y/n]: ",["y","n"])=="y":
                print("[auto] rollback to vendor" if a.auto else "")
                _safe_rollback_reboot(cam,a.ip,a.backup_dir,oba,obc); return
            print("!!! Without rollback: NOT REBOOTING. The camera stays stopped, the feeder keeps")
            print("    the watchdog fed (survives the script closing). Reconnect via telnet and")
            print("    roll back, or use UART. A power-cycle = boot into the BAD FW!")
            return   # leaving the feeder running -> safe limbo, no auto-reboot

        print("\nAll verified. We feed the watchdog; now choose what the camera boots into.")
        ch="r" if a.auto else ask("[r]eboot into OpenIPC  /  roll[b]ack to vendor: ",["r","b"])
        if a.auto: print("[auto] reboot into OpenIPC")
        if ch=="b":
            _safe_rollback_reboot(cam,a.ip,a.backup_dir,oba,obc); return
        cleanup_tmp(cam); _reboot(cam)
        _postcheck(a.ip)
    finally:
        cam.close()

def _safe_rollback_reboot(cam, ip, backup_dir, oba, obc):
    ok=rollback(cam, ip, backup_dir, oba, obc)
    if not ok:
        print("!!! ROLLBACK INCOMPLETE — NOT rebooting automatically. Check the output above.")
        print("    The feeder holds the watchdog (survives the script closing) -> the camera waits stopped.")
        print("    Reconnect and finish the rollback, or use UART. NOT REBOOTING.")
        return   # feeder keeps running -> safe limbo
    cleanup_tmp(cam); _reboot(cam)

def _reboot(cam):
    print("[reboot] rebooting…")
    try: cam.run("reboot",timeout=5)
    except Exception: pass

def _postcheck(ip):
    print("[post] waiting for OpenIPC SSH :22 (up to 3 min)…")
    for _ in range(60):
        time.sleep(3)
        try:
            s=socket.create_connection((ip,22),timeout=2); s.close()
            print("[post] OpenIPC is up (SSH :22). Login root/12345 — change the password immediately!"); return
        except OSError: pass
    print("[post] SSH :22 did not come up. Check the camera; if it's dead -> UART recovery "
          "(the backup is in backup-dir). NOTE: OpenIPC uses DHCP and may get a DIFFERENT IP "
          "(the vendor MAC lived in the config partition, which is erased) — scan the subnet.")

if __name__=="__main__":
    # The Windows console (cp1250) cannot encode non-ASCII characters in print() ->
    # a UnicodeEncodeError could crash the script at the worst moment. Force UTF-8
    # stdout/stderr with replacement.
    import io
    sys.stdout=io.TextIOWrapper(sys.stdout.buffer,encoding="utf-8",errors="replace")
    sys.stderr=io.TextIOWrapper(sys.stderr.buffer,encoding="utf-8",errors="replace")
    main()
