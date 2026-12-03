#!/usr/bin/env python3
# PB4 (FH8856 V200) OpenIPC RAM test over telnet — NON-destructive (no flash writes).
#
# Proves the OpenIPC V200 build runs the camera WITHOUT flashing: pushes majestic + its full musl
# library closure into tmpfs over telnet (reverse inetd, because the stock kernel has no loop
# device), quiesces the stock app, and runs `majestic -s` from RAM against the already-loaded stock
# drivers. Phase A = majestic --version (non-disruptive); Phase B = stop stock ipcam, bring up the
# GC4653/ISP/encoder/RTSP, then reboot to clean stock. Phase B reuses the PB1-proven quiesce:
# busybox `watchdog` applet (ioctl keepalive) + SIGTERM ipcam + `touch /tmp/upgrade.flag` so the
# vendor run.sh exits instead of rebooting. Nothing is ever written to flash.
#
# PREP (one-off), under $OPENIPC_DIR (default ./openipc_v200):
#   1) download openipc.<board>-nor-lite.tgz from OpenIPC/firmware releases, untar -> extracted/
#   2) 7z x extracted/rootfs.squashfs.<board>              -> rootfs/      (the OpenIPC userland)
#      7z x extracted/rootfs.squashfs.<board> etc/sensors  -> copy gc4653_mipi_*attr.hex to sensorcfg/
#      7z x extracted/rootfs.squashfs.<board> etc/ssl      -> copy ca-certificates.crt to cacert/
#   3) python build_bundle.py                              -> builds bundle/ (flat musl closure)
# Needs ncat (Nmap) on the host. Env overrides: CAM_IP CAM_TELNET_PORT CAM_USER XFER_PORT CAM_PW
#   OPENIPC_DIR BUNDLE_DIR SENSOR_DIR BUSYBOX_BIN CACERT_FILE NCAT.
import telnetlib, subprocess, time, getpass, os, re

IP        = os.environ.get("CAM_IP", "10.2.1.251")
PORT      = int(os.environ.get("CAM_TELNET_PORT", "2360"))
USER      = os.environ.get("CAM_USER", "root")
XFER_PORT = int(os.environ.get("XFER_PORT", "29001"))
OIDIR     = os.environ.get("OPENIPC_DIR", "openipc_v200")  # holds rootfs/ bundle/ sensorcfg/ cacert/
BUNDLE    = os.environ.get("BUNDLE_DIR",  os.path.join(OIDIR, "bundle"))
SENSORCFG = os.environ.get("SENSOR_DIR",  os.path.join(OIDIR, "sensorcfg"))
CACERT    = os.environ.get("CACERT_FILE", os.path.join(OIDIR, "cacert", "ca-certificates.crt"))
BUSYBOX   = os.environ.get("BUSYBOX_BIN", os.path.join(OIDIR, "rootfs", "bin", "busybox"))
NCAT      = os.environ.get("NCAT", r"C:\Program Files (x86)\Nmap\ncat.exe")
RB        = "/tmp/b"
MARKER    = "zzQQ9xEND7"
LD        = "%s/ld-musl-arm.so.1 --library-path %s"%(RB,RB)

def log(s=""): print(s, flush=True)

class Cam:
    def __init__(self, tn): self.tn=tn
    def cmd(self, c, timeout=40, show=True):
        self.tn.write(("%s; echo R@=$?$MARK\n"%c).encode())
        raw=self.tn.read_until(MARKER.encode(), timeout).decode("utf-8","replace")
        rc=None
        m=re.search(r"R@=(-?\d+)"+re.escape(MARKER), raw)
        if m: rc=int(m.group(1))
        body=raw.split(MARKER)[0]
        i=body.rfind("R@=")
        if i!=-1: body=body[:i]
        lines=body.splitlines()
        if lines and c[:16] in lines[0]: lines=lines[1:]
        lines=[ln for ln in lines if "R@=$?$MARK" not in ln]
        out="\n".join(lines).strip("\r\n")
        if show and out: log(out)
        return out, rc

def login():
    log("[*] telnet %s:%d ..."%(IP,PORT))
    tn=telnetlib.Telnet(IP,PORT,timeout=15)
    tn.read_until(b"login:",10); tn.write((USER+"\n").encode())
    tn.read_until(b"assword:",10); tn.write((PW+"\n").encode())
    time.sleep(1.0)
    tn.write(b"MARK=$(printf '%s' zzQQ9''xEND''7)\n")
    time.sleep(0.6); tn.read_very_eager()
    cam=Cam(tn)
    who,_=cam.cmd("echo HOST_$(cat /proc/sys/kernel/hostname 2>/dev/null)", show=False)
    log("[+] login ok (%s)"%who.strip())
    return tn,cam

def start_listener(cam):
    cam.cmd("for p in /proc/[0-9]*; do c=$(cat $p/comm 2>/dev/null); [ \"$c\" = inetd ] && kill ${p##*/} 2>/dev/null; done", show=False)
    cam.cmd("echo '%d stream tcp nowait root /bin/sh sh /tmp/recv.sh' > /tmp/inetd.conf"%XFER_PORT, show=False)
    cam.cmd("busybox inetd /tmp/inetd.conf 2>&1", show=False)
    time.sleep(1.0)
    chk,_=cam.cmd("netstat -ltn 2>/dev/null | grep ':%d' >/dev/null && echo L_OK || echo L_NO"%XFER_PORT, show=False)
    return "L_OK" in chk

def push(cam, localpath, remotepath):
    cam.cmd("echo 'cat > %s' > /tmp/recv.sh"%remotepath, show=False)
    with open(localpath,"rb") as f:
        subprocess.run([NCAT,"--send-only",IP,str(XFER_PORT)],stdin=f,
                       stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=120)
    time.sleep(0.25)
    lsout,_=cam.cmd("ls -l %s"%remotepath, show=False)
    parts=lsout.split()
    if len(parts)>=5 and parts[4].isdigit(): return int(parts[4])
    nums=[int(t) for t in parts if t.isdigit()]
    return max(nums) if nums else None

def recon(cam):
    log("\n==================== RECON ====================")
    cam.cmd("cat /proc/cpuinfo | grep -iE 'Hardware|rocessor rev'")
    cam.cmd("cat /proc/meminfo | grep -iE 'MemTotal|MemFree'")
    cam.cmd("for p in /proc/[0-9]*; do ls -l $p/fd 2>/dev/null | grep -q watchdog && echo \"watchdog held by PID ${p##*/} = $(cat $p/comm 2>/dev/null)\"; done")
    cam.cmd("netstat -ltn 2>/dev/null | grep -E ':554|:80'")
    log("==============================================\n")

def upload_bundle(cam):
    files=sorted(os.listdir(BUNDLE))
    mj=os.path.getsize(os.path.join(BUNDLE,"majestic"))
    chk,_=cam.cmd("ls -l %s/majestic 2>/dev/null"%RB, show=False)
    cp=chk.split()
    if len(cp)>=5 and cp[4].isdigit() and int(cp[4])==mj:
        cam.cmd("chmod 755 %s/ld-musl-arm.so.1 %s/majestic 2>/dev/null"%(RB,RB), show=False)
        log("[*] bundle already on camera (majestic %d) — skipping upload"%mj); return True
    cam.cmd("rm -rf /tmp/oipc.sqsh %s; mkdir -p %s"%(RB,RB), show=False)
    log("[*] uploading %d files (~5.1 MB) to %s ..."%(len(files),RB))
    bad=[]
    for i,fn in enumerate(files,1):
        lp=os.path.join(BUNDLE,fn); want=os.path.getsize(lp)
        got=push(cam,lp,"%s/%s"%(RB,fn)); ok=(got==want)
        if not ok: bad.append((fn,want,got))
        log("    [%2d/%d] %-26s %7d %s"%(i,len(files),fn,want,"ok" if ok else "MISMATCH got=%s"%got))
    if bad: log("[!] %d files failed: %s"%(len(bad),bad[:5])); return False
    cam.cmd("chmod 755 %s/ld-musl-arm.so.1 %s/majestic 2>/dev/null"%(RB,RB), show=False)
    log("[+] bundle uploaded & size-verified"); return True

def phase_a(cam):
    log("\n==================== PHASE A (non-disruptive) ====================")
    log("--- majestic --version ---")
    cam.cmd("%s %s/majestic --version >/tmp/mA.log 2>&1 & P=$!; sleep 8; kill $P 2>/dev/null; cat /tmp/mA.log"%(LD,RB), timeout=20)
    log("================================================================\n")

def _wd_holder(cam):
    out,_=cam.cmd("for p in /proc/[0-9]*; do ls -l $p/fd 2>/dev/null | grep -q watchdog && echo \"${p##*/}=$(cat $p/comm 2>/dev/null)\"; done", show=False)
    return out.strip()

def phase_b(cam):
    log("\n==================== PHASE B (PB1-proven quiesce) ====================")
    # busybox for the watchdog applet (ioctl keepalive)
    bsz=os.path.getsize(BUSYBOX)
    chk,_=cam.cmd("ls -l %s/busybox 2>/dev/null"%RB, show=False); cp=chk.split()
    if not (len(cp)>=5 and cp[4].isdigit() and int(cp[4])==bsz):
        got=push(cam, BUSYBOX, "%s/busybox"%RB); log("[*] uploaded busybox (%s/%d)"%(got,bsz))
    cam.cmd("ln -sf %s/busybox %s/watchdog; chmod 755 %s/busybox"%(RB,RB,RB), show=False)
    # sensor hex + lib
    log("--- probe /etc + place gc4653 sensor ---")
    etc,_=cam.cmd("touch /etc/.wt 2>/dev/null && echo ETC_RW && rm -f /etc/.wt || echo ETC_RO")
    cam.cmd("mkdir -p %s/sensors"%RB, show=False)
    for fn in sorted(os.listdir(SENSORCFG)):
        push(cam, os.path.join(SENSORCFG,fn), "%s/sensors/%s"%(RB,fn))
    if "ETC_RW" in etc:
        cam.cmd("mkdir -p /etc/sensors && cp %s/sensors/*.hex /etc/sensors/ && echo 'hex -> /etc/sensors'"%RB)
    cam.cmd("if [ -e /usr/lib/sensors/libgc4653_mipi.so ]; then mount --bind %s/libgc4653_mipi.so /usr/lib/sensors/libgc4653_mipi.so 2>&1 && echo 'sensor lib bind-shadowed'; else mkdir -p /usr/lib/sensors; cp %s/libgc4653_mipi.so /usr/lib/sensors/ && echo 'sensor lib copied'; fi"%(RB,RB))
    # CA bundle — majestic's SSL init (libevent) is fatal without it
    push(cam, CACERT, "%s/ca-certificates.crt"%RB)
    if "ETC_RW" in etc:
        cam.cmd("mkdir -p /etc/ssl/certs && cp %s/ca-certificates.crt /etc/ssl/certs/ && echo 'ca-cert -> /etc/ssl/certs'"%RB)
    # ---- QUIESCE (PB1-proven) ----
    log("--- quiesce: upgrade.flag + watchdog feeder + SIGTERM ipcam ---")
    cam.cmd("touch /tmp/upgrade.flag", show=False)   # vendor run.sh will exit, not reboot
    cam.cmd("( while true; do %s %s/watchdog -F -T 60 -t 2 /dev/watchdog 2>/dev/null && break; usleep 200000 2>/dev/null || sleep 1; done ) >/dev/null 2>&1 & echo feeder_started"%(LD,RB))
    time.sleep(1)
    log("[*] SIGTERM /tmp/ipcam (graceful, feeder grabs the wd fd on release) ...")
    cam.cmd("for p in /proc/[0-9]*; do [ \"$(cat $p/comm 2>/dev/null)\" = ipcam ] && kill ${p##*/} 2>/dev/null; done", show=False)
    r,_=cam.cmd("n=0; while [ $n -lt 25 ]; do a=''; for p in /proc/[0-9]*; do [ \"$(cat $p/comm 2>/dev/null)\" = ipcam ] && a=1; done; [ -z \"$a\" ] && break; n=$((n+1)); sleep 1; done; echo WAITED=${n}s ipcam_gone=$([ -z \"$a\" ] && echo yes || echo NO)", timeout=40)
    log("[quiesce] %s"%r.strip())
    hold=_wd_holder(cam); log("[quiesce] watchdog now held by: %s"%(hold or "(nobody!)"))
    if "ipcam" in hold or not hold:
        log("[!] feeder did NOT take over watchdog — rebooting to stock to be safe.")
        cam.cmd("sync; reboot", timeout=5); return
    cam.cmd("grep MemFree /proc/meminfo")
    # ---- run majestic -s and observe over the SAME telnet (box alive, feeder holds wd) ----
    log("--- launching OpenIPC majestic -s ---")
    cam.cmd("%s %s/majestic -s >/tmp/mB.log 2>&1 & echo majestic_pid=$!"%(LD,RB))
    for t in range(5):
        time.sleep(4)
        log("--- mB.log @ %ds ---"%((t+1)*4))
        cam.cmd("cat /tmp/mB.log 2>/dev/null")
        cam.cmd("netstat -ltn 2>/dev/null | grep -E ':554|:8554' || echo '(no rtsp yet)'", show=True)
    log("--- /proc/driver ---")
    cam.cmd("cat /proc/driver/hevc 2>/dev/null; ls /proc/driver 2>/dev/null")
    log("[*] stopping majestic + rebooting to restore clean stock ...")
    cam.cmd("for p in /proc/[0-9]*; do [ \"$(cat $p/comm 2>/dev/null)\" = majestic ] && kill ${p##*/} 2>/dev/null; done", show=False)
    try: cam.cmd("sync; reboot", timeout=5)
    except: pass
    log("[+] camera rebooting back to stock. Done.")

def main():
    global PW
    PW=os.environ.get("CAM_PW") or getpass.getpass("Heslo kamery (root@%s): "%IP)
    tn,cam=login()
    try:
        recon(cam)
        if not start_listener(cam): log("[!] inetd listener failed; aborting."); return
        if not upload_bundle(cam): return
        phase_a(cam)
        log(">>> Phase A hotova. Napis 'ano' pro Phase B (PB1 quiesce: zastavi ipcam, majestic -s, pak reboot).")
        ans=input("    Pokracovat na B? ").strip().lower()
        if ans in ("ano","a","y","yes"): phase_b(cam)
        else: log("[*] B preskoceno.")
    finally:
        try: tn.close()
        except: pass

if __name__=="__main__":
    main()
