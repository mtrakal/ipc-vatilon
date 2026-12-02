#!/usr/bin/env python3
# Read-only fleet dumper for Fullhan stock cameras (telnet :2360, root/ipc@hs66).
# Reads /proc/mtd LIVE (no hardcoded layout), dumps every partition + full flash
# via busybox-inetd + ncat raw stream (double-read, byte-compared), saves recon
# info and the original MAC. Writes nothing to the camera's flash. Dumps go to
# D:\kamery\<ip>\ . Password is typed by the user at the prompt (never stored).
import socket, time, os, sys, subprocess, hashlib, getpass

TELNET_PORT = 2360
NCAT = r"C:\Program Files (x86)\Nmap\ncat.exe"
NCAT_PORT = 29000
BASE = r"D:\kamery"
IPS = ["10.2.1.253", "10.2.1.250", "10.2.1.251"]
USER = b"root"
IAC=255; DO,DONT,WILL,WONT,SB,SE=253,254,251,252,250,240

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
        m="___CE_%d___"%(int(time.time()*1e6)%1000000)
        sm=m[:4]+'""'+m[4:]
        self.s.sendall((cmd+" ; echo "+sm+"\n").encode())
        out,_=_recv_until(self.s,[m],timeout)
        txt=out.decode("utf-8","replace").split(m)[0]
        return txt.split("\n",1)[1].rstrip() if "\n" in txt else txt.rstrip()
    def close(self):
        try: self.s.sendall(b"exit\n"); self.s.close()
        except Exception: pass

def inetd_start(cam, lines):
    cam.run("printf '%s\\n' > /tmp/g.conf"%("\\n".join(lines)))
    cam.run("busybox inetd /tmp/g.conf; sleep 1")
def inetd_stop(cam):
    for p in cam.run("ps 2>/dev/null | grep 'g.conf' | grep -v grep | awk '{print $1}'").split():
        if p.isdigit(): cam.run("kill %s"%p)
    cam.run("rm -f /tmp/g.conf")

def pull_bytes(ip,timeout=600):
    r=subprocess.run([NCAT,"--recv-only","--wait","60",ip,str(NCAT_PORT)],
                     stdout=subprocess.PIPE,timeout=timeout)
    return r.stdout

def get_layout(cam):
    mtd=cam.run("cat /proc/mtd")
    parts=[]
    for line in mtd.splitlines():
        line=line.strip()
        if not line.startswith("mtd"): continue
        f=line.replace(":"," ").split()
        dev="/dev/"+f[0]
        size=int(f[1],16)
        name=line.split('"')[1] if '"' in line else f[0]
        parts.append((dev,name,size))
    return mtd,parts

def dump_once(cam,ip,devs,total):
    cam.run("printf 'exec cat %s\\n' > /tmp/d.sh"%(" ".join(devs)))
    inetd_start(cam,["%d stream tcp nowait root /bin/sh sh /tmp/d.sh"%NCAT_PORT])
    data=pull_bytes(ip)
    inetd_stop(cam); cam.run("rm -f /tmp/d.sh")
    if len(data)!=total:
        raise RuntimeError("dump %d B, expected %d B"%(len(data),total))
    return data

def recon(cam,mtd):
    g=lambda c: cam.run(c)
    return {
      "hardware":   g("grep -i Hardware /proc/cpuinfo"),
      "cpuinfo":    g("cat /proc/cpuinfo"),
      "kernel":     g("cat /proc/version"),
      "cmdline":    g("cat /proc/cmdline"),
      "product":    g("cat /usr/app/product 2>/dev/null || echo '(no /usr/app/product)'"),
      "ipcam_ver":  g("grep -iE 'version|sensor' /tmp/etc/config/ipcam.conf 2>/dev/null | head -20"),
      "ipcam_log":  g("grep -i version /tmp/ipcam.log 2>/dev/null | head -3"),
      "mtd":        mtd,
      "meminfo":    g("head -4 /proc/meminfo"),
      "sensor":     g("dmesg 2>/dev/null | grep -iE 'sensor|gc[0-9]{3,4}|imx[0-9]|sc[0-9]{3,4}|os[0-9]{2}' | head -8"),
      "mac_conf":   g("cat /tmp/etc/config/mac.conf 2>/dev/null"),
      "eth0":       g("cat /sys/class/net/eth0/address 2>/dev/null"),
      "ps":         g("ps 2>/dev/null"),
      "mounts":     g("cat /proc/mounts 2>/dev/null"),
    }

def extract_mac(info):
    for line in info.get("mac_conf","").splitlines():
        if line.strip().lower().startswith("mac="):
            return line.split("=",1)[1].strip()
    e=info.get("eth0","").strip()
    return e.upper() if e else ""

def do_camera(ip,pwd):
    out=os.path.join(BASE,ip); os.makedirs(out,exist_ok=True)
    print("\n==================== %s ===================="%ip)
    cam=Cam(ip,pwd); cam.login(); print("[%s] login OK"%ip)
    mtd,parts=get_layout(cam)
    devs=[d for d,_,_ in parts]; total=sum(s for _,_,s in parts)
    print("[%s] %d partitions, total %d B (0x%X)"%(ip,len(parts),total,total))
    for d,n,s in parts: print("        %-10s %-10s %8d B (0x%X)"%(d,n,s,s))
    info=recon(cam,mtd)
    print("[%s] dumping (pass 1/2)..."%ip); a=dump_once(cam,ip,devs,total)
    print("[%s] dumping (pass 2/2)..."%ip); b=dump_once(cam,ip,devs,total)
    if a!=b: raise RuntimeError("the two dumps differ — unreliable transfer, ABORTING %s"%ip)
    sha=hashlib.sha256(a).hexdigest()
    open(os.path.join(out,"flash_full.bin"),"wb").write(a)
    off=0; sums=["%s  flash_full.bin"%sha]
    for d,n,s in parts:
        safe="".join(c if c.isalnum() or c in "._-" else "_" for c in (d.split("/")[-1]+"_"+n))
        chunk=a[off:off+s]; off+=s
        fn=safe+".bin"; open(os.path.join(out,fn),"wb").write(chunk)
        sums.append("%s  %s"%(hashlib.sha256(chunk).hexdigest(),fn))
    mac=extract_mac(info)
    open(os.path.join(out,"MAC.txt"),"w").write(mac+"\n")
    with open(os.path.join(out,"sha256sums.txt"),"w") as f: f.write("\n".join(sums)+"\n")
    with open(os.path.join(out,"info.txt"),"w",encoding="utf-8") as f:
        f.write("# Recon %s  (dumped %s)\n"%(ip,time.strftime("%Y-%m-%d %H:%M:%S")))
        f.write("# flash_full.bin SHA256 %s  size %d B (0x%X)\n"%(sha,total,total))
        f.write("# MAC %s\n\n"%mac)
        for k in ("hardware","product","kernel","cmdline","meminfo","mtd",
                  "ipcam_ver","ipcam_log","sensor","mac_conf","eth0","mounts","ps","cpuinfo"):
            f.write("\n===== %s =====\n%s\n"%(k,info.get(k,"")))
    cam.close()
    print("[%s] DONE  MAC=%s  SHA256=%s"%(ip,mac,sha))
    print("[%s] saved -> %s"%(ip,out))
    return {"ip":ip,"mac":mac,"sha":sha,"total":total,"parts":parts,"info":info}

def main():
    print("Fleet dumper — telnet :%d as root. Cameras: %s"%(TELNET_PORT,", ".join(IPS)))
    if not os.path.exists(NCAT): sys.exit("ncat not found at %s"%NCAT)
    try: pwd=getpass.getpass("Telnet password for root (typed by you, not stored): ").encode()
    except Exception:
        sys.stdout.write("Telnet password for root: "); sys.stdout.flush(); pwd=sys.stdin.readline().strip().encode()
    if not pwd: sys.exit("no password entered")
    results=[]
    for ip in IPS:
        try: results.append(do_camera(ip,pwd))
        except Exception as e: print("[%s] FAILED: %s"%(ip,e))
    print("\n==================== SUMMARY ====================")
    for r in results:
        print("%-12s MAC=%-17s %d parts  0x%X  sha=%s"%(r["ip"],r["mac"],len(r["parts"]),r["total"],r["sha"][:16]))

if __name__=="__main__": main()
