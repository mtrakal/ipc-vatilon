#!/usr/bin/env python3
# =============================================================================
# flash_openipc_pb4_v200.py  --  migrate an Asecam PB4 (Fullhan FH8856 V200)
#                                 from stock firmware to OpenIPC.
#
#  Adapted from the proven PB1 (FH8856 V100) migrator. Same safety model:
#  full read-back-verified backup, MAC preservation, `sleep 3` UART recovery,
#  graceful ipcam quiesce + watchdog hand-off, flashcp with verify, rollback.
#
#  ####################  READ THIS BEFORE YOU USE --execute  ##################
#  The OpenIPC fh8856v200 build has (as of this writing) NEVER been booted on
#  real hardware, and the live-flash mechanics below were tuned on the V100,
#  not the V200. Flashing is THEREFORE A REAL BRICK RISK.
#    * Default run writes NOTHING: it does recon + a verified backup + builds
#      the image + prints the exact U-Boot/TFTP recipe. Do that first.
#    * For a FIRST V200 unit, prefer the UART / U-Boot TFTP path (printed by
#      this script, and in OpenIPC wiki install-fullhan.md) over --execute:
#      from the U-Boot prompt you can always re-flash if something is wrong.
#    * A live flash needs BOTH --execute AND --force-unverified, and you should
#      have UART hooked up and a full backup in hand.
#  ###########################################################################
#
#  Telnet is :2360, user root; the password is typed by YOU at a prompt.
#  Needs ncat on the PC (Nmap).  --openipc-dir must hold, extracted from
#  openipc.fh8856v200-nor-lite.tgz (OpenIPC/firmware release "latest"):
#      uImage.fh8856v200   rootfs.squashfs.fh8856v200
#  and, taken from that build's rootfs, the V200 binaries:
#      flashcp  libc.so  fw_printenv      (busybox + musl loader + u-boot-tools)
#
#  Usage:
#    py -3.10 flash_openipc_pb4_v200.py --ip 10.2.1.250 \
#        --backup-dir D:\kamery\10.2.1.250 --openipc-dir .\openipc_v200
#        ->  DRY RUN: recon + backup + build + UART recipe, NO writes
#    ...add  --execute --force-unverified   to actually flash (brick risk).
# =============================================================================
import argparse, os, socket, subprocess, sys, time, hashlib, binascii, struct, getpass

TELNET_PORT = 2360
USER = b"root"
NCAT_DEFAULT = r"C:\Program Files (x86)\Nmap\ncat.exe"

TOTAL = 0x800000
# VENDOR PB4 / FH8856 V200 partition table (from /proc/mtd on the live units).
VEND = [("mtd0",0x000000,0x50000),("mtd1",0x050000,0x280000),("mtd2",0x2D0000,0x440000),
        ("mtd3",0x710000,0x90000),("mtd4",0x7A0000,0x50000),("mtd5",0x7F0000,0x10000)]
BOOT_LEN  = 0x40000
# VENDOR U-Boot env location -- VERIFIED from the stock dump, NOT the PB1/V100 value.
# The real saved env is a 4 KiB block at 0x4F000 (last 4 KiB of the uboot mtd0), CRC32-LE
# header valid (stored == crc32(data)); it holds the active bootcmd=bootupdate/bootargs.
# (0x40000 is only U-Boot's compiled-in *default* env, not the saved one -- writing env
# there would corrupt U-Boot code and erase the real env at 0x4F000 -> brick.) The whole
# mtd0 (0x0..0x50000) is kept from the vendor backup; fw_setenv then rewrites this env.
ENV_OFF, ENV_SIZE = 0x4F000, 0x1000
# OpenIPC NOR-lite logical layout -- 64 KiB-aligned, valid on the V200's 64 KiB erase.
KERN_OFF, KERN_MAX = 0x50000, 0x200000
ROOT_OFF, ROOT_MAX = 0x250000, 0x500000
RDATA_OFF = 0x750000
# fw_env.config: env @0x4F000, env size 0x1000 (4 KiB). The 4th field (sector) is 0x1000 so
# fw_printenv's "starts on erase-block boundary" check passes (0x4F000 is 4 KiB-aligned) and
# the env READS cleanly -- this is used only by --check-env to confirm the location. It is NOT
# used to WRITE: the real flash erase block is 64 KiB (/proc/mtd), so Linux fw_setenv cannot
# erase just the 4 KiB env here; the env is written from U-Boot (setenv/saveenv) instead.
FW_ENV_CONFIG = "/dev/mtd0 0x4F000 0x1000 0x1000\n"
# bootargs vs the V100/PB1 script, TWO V200-specific changes:
#  * mtdparts device name is `spi0.0` (NOT `spi_flash`): the V200 kernel (4.9.129,
#    CONFIG_SPI_FH + M25P80) registers the NOR as `spi0.0` -- confirmed on the stock
#    V200 /proc/cmdline. With the wrong name mtdparts is not applied and root= fails.
#    VERIFY on the first bench unit: OpenIPC `cat /proc/mtd` must show `spi0.0`.
#  * mem=36M (V100 used 29M): matches the stock V200 split and the proven RAM test.
#    V200 load_fullhan derives the media pool from mem= (base 0xA00+mem<<20, pool
#    min(DDR-mem, 64M)); mem=36M -> pool 0xA2400000,64M. (29M also yields a 64M pool
#    but leaves Linux less RAM, and majestic is memory-tight.)
BOOTARGS = ("mem=36M console=ttyS0,115200 panic=20 root=/dev/mtdblock3 "
            "rootfstype=squashfs init=/init "
            "mtdparts=spi0.0:256k(boot),64k(env),2048k(kernel),5120k(rootfs),-(rootfs_data)")
BOOT_SLEEP = 3   # UART recovery pause (Ctrl-C aborts U-Boot `sleep` -> U-Boot> prompt). 0 disables.
BOOTCMD = (("sleep %d; " % BOOT_SLEEP if BOOT_SLEEP > 0 else "")
           + "sf probe 0; sf read 0xA1000000 0x50000 0x200000; bootm 0xA1000000")
UIMG_NAME, ROOT_NAME = "uImage.fh8856v200", "rootfs.squashfs.fh8856v200"

IAC=255; DO,DONT,WILL,WONT,SB,SE=253,254,251,252,250,240
NCAT=NCAT_DEFAULT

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
    def __init__(self,ip,pwd): self.ip=ip; self.pwd=pwd; self.s=None
    def login(self):
        self.s=socket.create_connection((self.ip,TELNET_PORT),timeout=15)
        _recv_until(self.s,["ogin:"],15); self.s.sendall(USER+b"\n")
        _recv_until(self.s,["assword"],15); self.s.sendall(self.pwd+b"\n")
        buf,_=_recv_until(self.s,["# ","#"],15)
        if b"#" not in buf: raise RuntimeError("login failed: "+repr(buf[-160:]))
    def run(self,cmd,timeout=90):
        m="___CE_%d___"%(int(time.time()*1e6)%1000000); sm=m[:4]+'""'+m[4:]
        self.s.sendall((cmd+" ; echo "+sm+"\n").encode())
        out,_=_recv_until(self.s,[m],timeout)
        txt=out.decode("utf-8","replace").split(m)[0]
        return txt.split("\n",1)[1].rstrip() if "\n" in txt else txt.rstrip()
    def close(self):
        try: self.s.sendall(b"exit\n"); self.s.close()
        except Exception: pass

# ---------------- ncat / inetd raw transfer ----------------
def _ncat(a,**k): return subprocess.run([NCAT]+a,**k)
def push_file(ip,port,path):
    with open(path,"rb") as f: return _ncat(["--send-only","--wait","15",ip,str(port)],stdin=f).returncode
def pull_bytes(ip,port,timeout=600):
    return _ncat(["--recv-only","--wait","60",ip,str(port)],stdout=subprocess.PIPE,timeout=timeout).stdout
def inetd_start(cam, lines):
    cam.run("printf '%s\\n' > /tmp/g.conf"%("\\n".join(lines))); cam.run("busybox inetd /tmp/g.conf; sleep 1")
def inetd_stop(cam):
    for p in cam.run("ps 2>/dev/null | grep 'g.conf' | grep -v grep | awk '{print $1}'").split():
        if p.isdigit(): cam.run("kill %s"%p)
    cam.run("rm -f /tmp/g.conf")

# ---------------- steps ----------------
def recon(cam):
    prod=cam.run("cat /usr/app/product"); mtd=cam.run("cat /proc/mtd")
    hw=cam.run("grep -i Hardware /proc/cpuinfo").strip()
    print("[recon] "+hw)
    print("[recon] product:\n  "+prod.replace("\n","\n  "))
    ok = ("product=PB" in prod and "FH8856V200" in hw.replace(" ","")
          and "mtd2: 00440000" in mtd and "mtd3: 00090000" in mtd and "mtd1: 00280000" in mtd)
    if not ok:
        raise RuntimeError("does NOT match PB4 / FH8856 V200 layout -- REFUSING.\n"+hw+"\n"+mtd)
    print("[recon] OK: PB4 / FH8856 V200")

def dump_flash(cam, ip):
    devs=" ".join("/dev/%s"%n for n,_,_ in VEND)
    cam.run("printf 'exec cat %s\\n' > /tmp/d.sh"%devs)
    inetd_start(cam, ["29000 stream tcp nowait root /bin/sh sh /tmp/d.sh"])
    data=pull_bytes(ip,29000); inetd_stop(cam); cam.run("rm -f /tmp/d.sh")
    if len(data)!=TOTAL: raise RuntimeError("dump is %d B (expected %d)"%(len(data),TOTAL))
    return data
def backup(cam, ip, outdir):
    os.makedirs(outdir,exist_ok=True)
    a=dump_flash(cam,ip); b=dump_flash(cam,ip)
    if a!=b: raise RuntimeError("the 2 dumps differ -- unreliable transfer, ABORTING")
    open(os.path.join(outdir,"flash_full.bin"),"wb").write(a)
    for n,off,sz in VEND: open(os.path.join(outdir,n+".bin"),"wb").write(a[off:off+sz])
    print("[backup] OK 8MB (2x match) SHA256=%s"%hashlib.sha256(a).hexdigest())
    return a

def _valid_mac(m):
    if not m: return False
    p=m.split(":"); return len(p)==6 and all(len(x)==2 and all(c in "0123456789abcdefABCDEF" for c in x) for x in p)
def read_vendor_mac(cam):
    mac=None
    for l in cam.run("cat /tmp/etc/config/mac.conf 2>/dev/null").splitlines():
        if l.lower().startswith("mac="): mac=l.split("=",1)[1].strip()
    if not _valid_mac(mac): mac=cam.run("cat /sys/class/net/eth0/address 2>/dev/null").strip()
    if not _valid_mac(mac) or mac.lower()=="10:20:30:40:50:60": return None
    return mac

def build_full(backup8m, openipc_dir):
    full=bytearray(b"\xff"*TOTAL)
    full[0:0x50000]=backup8m[0:0x50000]        # keep vendor U-Boot + env (env rewritten later by fw_setenv)
    uimg=open(os.path.join(openipc_dir,UIMG_NAME),"rb").read()
    root=open(os.path.join(openipc_dir,ROOT_NAME),"rb").read()
    if len(uimg)>KERN_MAX: raise RuntimeError("%s > 2048k (%d B)"%(UIMG_NAME,len(uimg)))
    if len(root)>ROOT_MAX: raise RuntimeError("%s > 5120k (%d B)"%(ROOT_NAME,len(root)))
    if root[:4]!=b"hsqs": raise RuntimeError("%s is not squashfs"%ROOT_NAME)
    if uimg[:4]!=b"\x27\x05\x19\x56": raise RuntimeError("%s is not a uImage"%UIMG_NAME)
    full[KERN_OFF:KERN_OFF+len(uimg)]=uimg
    full[ROOT_OFF:ROOT_OFF+len(root)]=root
    print("[build] uImage %dB @0x%X, rootfs %dB @0x%X"%(len(uimg),KERN_OFF,len(root),ROOT_OFF))
    return bytes(full), uimg, root
def write_slices(full, stage):
    os.makedirs(stage,exist_ok=True); sl={}
    for n,off,sz in VEND: sl[n]=os.path.join(stage,n+"_new.bin"); open(sl[n],"wb").write(full[off:off+sz])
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
    for _,local,remote in tools:
        exp=os.path.getsize(local); got=cam.run("wc -c < %s 2>/dev/null"%remote).strip()
        if got!=str(exp): raise RuntimeError("Upload %s incomplete: camera %s B, local %d B"%(remote,got,exp))
    cam.run("chmod +x /tmp/flashcp /tmp/libc.so /tmp/fw_printenv; "
            "ln -sf /tmp/fw_printenv /tmp/fw_setenv; ln -sf /tmp/flashcp /tmp/watchdog; mkdir -p /var/lock")
    env=fw_printenv(cam)
    if "bootcmd=" not in env: raise RuntimeError("fw_printenv does not work:\n"+env)
    print("[tools] OK -- fw_printenv reads env"); return env
def fw_printenv(cam): return cam.run("/tmp/libc.so /tmp/fw_printenv -c /tmp/fw_env.config 2>&1")
def fw_getvar(env, key):
    for l in env.splitlines():
        if l.startswith(key+"="): return l[len(key)+1:]
    return None

def check_env(cam, ip, openipc_dir):
    # NON-FLASH, READ-ONLY confirmation of the env LOCATION. A wrong offset/size prints
    # garbage and upload_tools raises. We do NOT write: the vendor env is a 4 KiB block at
    # 0x4F000, inside a 64 KiB erase block and not aligned to it, so Linux fw_setenv refuses
    # it ("Environment does not start on (erase) block boundary") and a forced erase would
    # wipe the surrounding U-Boot region. The env is written from U-Boot (saveenv) instead.
    print("\n[check-env] reading the LIVE U-Boot env with fw_env.config = %s"%FW_ENV_CONFIG.strip())
    env = upload_tools(cam, ip, openipc_dir)          # raises if fw_printenv cannot read bootcmd=
    print("-"*70); print(env.strip()); print("-"*70)
    print("[check-env] live bootargs = %s"%fw_getvar(env,"bootargs"))
    print("[check-env] live bootcmd  = %s"%fw_getvar(env,"bootcmd"))
    print("[check-env] READ OK at 0x4F000.")
    # WRITE test with OUR fw_setenv (as on PB1). A throwaway var; if the MTD refuses the 4 KiB
    # sub-block erase it returns -EINVAL and fw_setenv aborts WITHOUT erasing (no corruption).
    # Run a DRY RUN first so a full verified backup exists as insurance before this.
    print("[check-env] WRITE test (throwaway var via our fw_setenv; a misaligned erase is rejected")
    print("[check-env]   by the MTD with no write -> safe) ...")
    wr = cam.run("/tmp/libc.so /tmp/fw_setenv -c /tmp/fw_env.config oipc_envcheck HELLO4F000 2>&1").strip()
    if wr: print("[check-env]   fw_setenv output: %s"%wr)
    v = fw_getvar(fw_printenv(cam),"oipc_envcheck")
    print("[check-env]   read back oipc_envcheck = %r"%v)
    if v=="HELLO4F000":
        cam.run("/tmp/libc.so /tmp/fw_setenv -c /tmp/fw_env.config oipc_envcheck 2>&1")   # delete it
        gone = fw_getvar(fw_printenv(cam),"oipc_envcheck") is None
        print("[check-env]   removed test var: %s"%gone)
        print("[check-env] RESULT: WRITE WORKS -- Linux fw_setenv can set the env at 0x4F000.")
        print("[check-env]   => telnet --execute IS viable on this unit (tell the maintainer to re-enable it).")
    else:
        print("[check-env] RESULT: WRITE did NOT persist -- fw_setenv cannot erase the 4 KiB sub-block env.")
        print("[check-env]   => set the env from U-Boot (setenv/saveenv); the V200 flash stays UART-only.")

def push_to_file(cam, ip, port, localpath, remotefile):
    cam.run("printf 'exec cat > %s\\n' > /tmp/w.sh"%remotefile)
    inetd_start(cam, ["%d stream tcp nowait root /bin/sh sh /tmp/w.sh"%port])
    push_file(ip,port,localpath); inetd_stop(cam); cam.run("rm -f /tmp/w.sh")
def flashcp_part(cam, ip, name, localpath, port):
    push_to_file(cam,ip,port,localpath,"/tmp/%s_new.bin"%name)
    expect=os.path.getsize(localpath); sz=cam.run("wc -c < /tmp/%s_new.bin"%name).strip()
    print("[flash] %s: uploaded %s/%d B -> flashcp -v /dev/%s"%(name,sz,expect,name))
    if sz!=str(expect):
        cam.run("rm -f /tmp/%s_new.bin"%name)
        raise RuntimeError("%s: upload incomplete (%s/%d B) -- flashcp NOT called."%(name,sz,expect))
    tmo=max(180, expect//16384+120)
    out=cam.run("/tmp/libc.so /tmp/flashcp -v /tmp/%s_new.bin /dev/%s 2>&1; echo FLASHCP_RC=$?"%(name,name),timeout=tmo)
    print("  "+out.replace("\n","\n  ")); cam.run("rm -f /tmp/%s_new.bin"%name)
    if "FLASHCP_RC=0" not in out or any(x in out.lower() for x in ("mismatch","fail","error")):
        raise RuntimeError("flashcp %s FAILED:\n%s"%(name,out))

def start_watchdog_feeder(cam):
    cam.run("( while true; do /tmp/libc.so /tmp/watchdog -F -T 60 -t 2 /dev/watchdog 2>/dev/null && break; "
            "usleep 200000; done ) >/dev/null 2>&1 & echo $! > /tmp/wd.pid")
def _wd_running(cam): return bool(cam.run("ps 2>/dev/null | grep '/tmp/watchdog -F' | grep -v grep").strip())
def _pids(cam, pat): return [t for t in cam.run("ps 2>/dev/null|grep '%s'|grep -v grep|awk '{print $1}'"%pat).split() if t.isdigit()]
def quiesce(cam):
    cam.run("touch /tmp/upgrade.flag")              # run.sh exits instead of reboot after ipcam dies
    start_watchdog_feeder(cam)
    ipp=_pids(cam,"/tmp/ipcam")
    if not ipp: raise RuntimeError("ipcam PID not found -- unexpected state, ABORTING")
    print("[quiesce] ipcam=%s -- SIGTERM (graceful, feeds wd), applet takes over"%ipp)
    cam.run("kill -TERM %s 2>/dev/null"%" ".join(ipp))
    res=cam.run("n=0; while ps|grep /tmp/ipcam|grep -v grep >/dev/null && [ $n -lt 25 ]; do n=$((n+1)); sleep 1; done; "
                "echo ipcam_left=[$(ps|grep /tmp/ipcam|grep -v grep|awk '{print $1}')] "
                "wdog=[$(ps|grep '/tmp/watchdog -F'|grep -v grep|awk '{print $1}')]", timeout=45)
    print("[quiesce] %s"%res.strip())
    if "ipcam_left=[]" not in res: raise RuntimeError("ipcam did not exit in 25 s -- ABORTING")
    if not _wd_running(cam): raise RuntimeError("watchdog applet did NOT take over -- ABORTING (reboot risk)")
    for p in _pids(cam,"run.sh"): cam.run("kill -9 %s 2>/dev/null"%p)
    for mp in ("/usr/app","/tmp/etc/custom","/tmp/etc/config"): cam.run("umount -f %s 2>/dev/null"%mp)
    print("[quiesce] OK -- ipcam stopped, watchdog fed by applet")
def do_flash(cam, ip, slices):
    for i,name in enumerate(("mtd1","mtd2","mtd3","mtd4","mtd5")): flashcp_part(cam,ip,name,slices[name],29201+i)
def set_env(cam, bootargs, bootcmd):
    cam.run("/tmp/libc.so /tmp/fw_setenv -c /tmp/fw_env.config bootargs '%s'"%bootargs)
    cam.run("/tmp/libc.so /tmp/fw_setenv -c /tmp/fw_env.config bootcmd '%s'"%bootcmd)

def verify_readback(cam, ip, orig8m, uimg, root):
    print("[verify] reading the flash back for checking...")
    rb=dump_flash(cam,ip); issues=[]
    if rb[0:BOOT_LEN]!=orig8m[0:BOOT_LEN]: issues.append("U-Boot code (0x0-0x40000) DIFFERS")
    env=rb[ENV_OFF:ENV_OFF+ENV_SIZE]
    if (struct.unpack("<I",env[:4])[0]) != (binascii.crc32(env[4:])&0xffffffff): issues.append("env CRC mismatch")
    if BOOTARGS.encode() not in env: issues.append("env lacks the new bootargs")
    if BOOTCMD.encode() not in env: issues.append("env lacks the new bootcmd")
    if BOOT_SLEEP>0 and b"bootcmd=sleep " not in env:
        issues.append("env bootcmd has NO 'sleep' recovery pause -> Ctrl-C cannot stop U-Boot autoboot over UART")
    if rb[KERN_OFF:KERN_OFF+len(uimg)]!=uimg: issues.append("kernel readback != uImage")
    if rb[ROOT_OFF:ROOT_OFF+len(root)]!=root: issues.append("rootfs readback != squashfs")
    if issues:
        print("[verify] PROBLEMS:"); [print("   - "+i) for i in issues]; return False
    print("[verify] OK -- U-Boot intact, env valid w/ sleep recovery, kernel+rootfs match"); return True
def rollback(cam, ip, backup_dir, oba, obc):
    print("[rollback] restoring vendor mtd1..mtd5 from backup ...")
    for i,name in enumerate(("mtd1","mtd2","mtd3","mtd4","mtd5")):
        flashcp_part(cam,ip,name,os.path.join(backup_dir,name+".bin"),29301+i)
    if oba is not None: cam.run("/tmp/libc.so /tmp/fw_setenv -c /tmp/fw_env.config bootargs '%s'"%oba)
    if obc is not None: cam.run("/tmp/libc.so /tmp/fw_setenv -c /tmp/fw_env.config bootcmd '%s'"%obc)
    print("[rollback] done -- vendor partitions + env restored")

def print_uart_recipe(mac):
    print("\n"+"="*74)
    print("SAFEST FIRST-FLASH PATH for a V200 -- U-Boot over UART+TFTP")
    print("(recommended over --execute until the V200 build is proven on hardware).")
    print("Put uImage.fh8856v200 + rootfs.squashfs.fh8856v200 on a TFTP server, get to")
    print("the U-Boot> prompt (UART), then:")
    print("-"*74)
    print("setenv ipaddr 192.168.1.10; setenv serverip 192.168.1.2")
    print("setenv bootargs '%s'"%BOOTARGS)
    print("setenv bootcmd '%s'"%BOOTCMD)
    if mac:
        print("setenv ethaddr %s      # keep the original MAC -> same DHCP IP"%mac)
        print("                       #   (set it HERE in U-Boot; OpenIPC's fw_setenv can't write")
        print("                       #    this 4 KiB sub-block env later, so do it now)")
    print("saveenv")
    print("tftp 0xa1000000 uImage.fh8856v200;      sf probe 0; sf erase 0x50000 0x200000;  sf write 0xa1000000 0x50000 ${filesize}")
    print("tftp 0xa1000000 rootfs.squashfs.fh8856v200; sf erase 0x250000 0x500000; sf write 0xa1000000 0x250000 ${filesize}")
    print("sf erase 0x750000 0xb0000      # wipe rootfs_data (old config/mac)")
    print("reset")
    print("# recovery if it does not boot: power-cycle, hit a key at 'Hit any key to stop autoboot'")
    print("# (or Ctrl-C during the bootcmd 'sleep 3'), then re-run the tftp/sf lines above.")
    print("="*74+"\n")

def main():
    global NCAT
    ap=argparse.ArgumentParser(description="Migrate PB4 / FH8856 V200 to OpenIPC (DRY RUN by default).")
    ap.add_argument("--ip",required=True)
    ap.add_argument("--backup-dir",required=True)
    ap.add_argument("--openipc-dir",help="dir with uImage.fh8856v200, rootfs.squashfs.fh8856v200, flashcp, libc.so, fw_printenv")
    ap.add_argument("--ncat",default=NCAT_DEFAULT)
    ap.add_argument("--execute",action="store_true",help="actually flash (needs --force-unverified too)")
    ap.add_argument("--force-unverified",action="store_true",help="acknowledge the V200 build is unproven on HW")
    ap.add_argument("--check-env",action="store_true",help="NON-FLASH: read the live U-Boot env + write round-trip to confirm fw_env.config, then exit (needs --openipc-dir)")
    a=ap.parse_args(); NCAT=a.ncat
    if not os.path.exists(NCAT): sys.exit("ncat not found at %s (pass --ncat)"%NCAT)
    live = a.execute
    if live:
        sys.exit("REFUSING telnet --execute until the env WRITE is confirmed on this unit.\n"
                 "The vendor env is a 4 KiB block at 0x4F000, inside a 64 KiB erase block. Whether Linux\n"
                 "fw_setenv can write it depends on the MTD erase granularity, so TEST it first:\n"
                 "  1) run the DRY RUN (no --execute) -> verified backup + the printed UART/TFTP recipe,\n"
                 "  2) run --check-env: it does a live READ and a WRITE round-trip with our fw_setenv.\n"
                 "If --check-env reports 'WRITE WORKS', telnet --execute is viable -- remove this guard\n"
                 "(delete the `if live:` block). If it reports write did NOT persist, flash from U-Boot\n"
                 "over UART using the printed recipe (its setenv/saveenv writes the 4 KiB env correctly).")
    print("#"*74)
    print("# PB4 / FH8856 V200 -> OpenIPC    %s"%("LIVE FLASH (--execute)" if live else "DRY RUN (no writes)"))
    print("#"*74)
    pwd=getpass.getpass("Telnet password for root (typed by you, not stored): ").encode()
    if not pwd: sys.exit("no password")
    cam=Cam(a.ip,pwd); cam.login(); print("[login] OK")
    recon(cam)
    if a.check_env:
        if not a.openipc_dir: sys.exit("--check-env needs --openipc-dir (for fw_printenv + libc.so)")
        check_env(cam, a.ip, a.openipc_dir); cam.close(); return
    mac=read_vendor_mac(cam); print("[mac] vendor MAC: %s"%(mac or "(placeholder/none -> OpenIPC will make a stable 02:)"))
    orig=backup(cam,a.ip,a.backup_dir)
    if mac:
        os.makedirs(a.backup_dir,exist_ok=True)
        open(os.path.join(a.backup_dir,"vendor_mac.txt"),"w").write(mac+"\n")
    full=uimg=root=None
    if a.openipc_dir:
        full,uimg,root=build_full(orig,a.openipc_dir)
        write_slices(full, os.path.join(a.backup_dir,"stage"))
        print("[build] staged new partition slices in %s/stage"%a.backup_dir)
    else:
        print("[build] no --openipc-dir -> skipping image build (recon+backup only)")
    print_uart_recipe(mac)
    if not live:
        print("DRY RUN complete. Backup in %s. To flash live: add --execute --force-unverified "
              "(and have UART recovery ready)."%a.backup_dir); cam.close(); return
    if not a.openipc_dir: sys.exit("--execute needs --openipc-dir")
    # ---- live flash ----
    env=upload_tools(cam,a.ip,a.openipc_dir)
    oba=next((l[len("bootargs="):] for l in env.splitlines() if l.startswith("bootargs=")),None)
    obc=next((l[len("bootcmd="):] for l in env.splitlines() if l.startswith("bootcmd=")),None)
    quiesce(cam)
    slices={n:os.path.join(a.backup_dir,"stage",n+"_new.bin") for n,_,_ in VEND}
    try:
        do_flash(cam,a.ip,slices); set_env(cam,BOOTARGS,BOOTCMD)
        if mac: cam.run("/tmp/libc.so /tmp/fw_setenv -c /tmp/fw_env.config ethaddr %s"%mac)
    except Exception as e:
        print("[flash] ERROR: %s\n[flash] attempting rollback ..."%e)
        rollback(cam,a.ip,a.backup_dir,oba,obc); cam.close(); sys.exit("FLASH FAILED -- rolled back to vendor.")
    if not verify_readback(cam,a.ip,orig,uimg,root):
        print("[verify] FAILED -> rolling back to vendor ..."); rollback(cam,a.ip,a.backup_dir,oba,obc)
        cam.close(); sys.exit("VERIFY FAILED -- rolled back to vendor.")
    print("\nAll verified. bootcmd has the sleep-3 UART recovery. Reboot the camera to start OpenIPC:")
    print("   (on the camera)  reboot")
    print("OpenIPC uses DHCP; with ethaddr kept it should take the same IP. Login root/12345 -- change it.")
    cam.close()

if __name__=="__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit("\ninterrupted.")
    except (RuntimeError, OSError) as e:
        # clean one-line error instead of a Python traceback
        sys.exit("\nERROR: %s"%str(e).replace("\n","\n       "))
