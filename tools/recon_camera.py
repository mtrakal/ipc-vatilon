#!/usr/bin/env python3
# Read-only board-profile recon for the OpenIPC port handoff. Logs in over telnet
# (2360), runs a fixed set of READ commands (no writes), saves one text bundle per
# camera to D:\kamery\<ip>\port-recon.txt. Password typed by the operator at a prompt.
import socket, time, os, sys, getpass
TELNET_PORT=2360; USER=b"root"
IAC=255; DO,DONT,WILL,WONT,SB,SE=253,254,251,252,250,240
IPS=["10.2.1.253","10.2.1.250","10.2.1.251"]; BASE=r"D:\kamery"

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
    def run(self,cmd,timeout=60):
        m="___CE_%d___"%(int(time.time()*1e6)%1000000); sm=m[:4]+'""'+m[4:]
        self.s.sendall((cmd+" ; echo "+sm+"\n").encode())
        out,_=_recv_until(self.s,[m],timeout)
        txt=out.decode("utf-8","replace").split(m)[0]
        return txt.split("\n",1)[1].rstrip() if "\n" in txt else txt.rstrip()
    def close(self):
        try: self.s.sendall(b"exit\n"); self.s.close()
        except Exception: pass

CMDS=[
 ("product","cat /usr/app/product"),
 ("ipcam.conf","cat /tmp/etc/config/ipcam.conf 2>/dev/null"),
 ("config-dir","ls -la /tmp/etc/config/ 2>/dev/null"),
 ("all-config","for f in /tmp/etc/config/*.conf /tmp/etc/custom/*; do echo \"----- $f\"; cat \"$f\" 2>/dev/null; done"),
 ("lsmod","lsmod 2>/dev/null || cat /proc/modules"),
 ("gpio-export","ls /sys/class/gpio 2>/dev/null"),
 ("gpio-debug","cat /sys/kernel/debug/gpio 2>/dev/null"),
 ("i2c0","i2cdetect -y -r 0 2>/dev/null"),
 ("i2c1","i2cdetect -y -r 1 2>/dev/null"),
 ("i2c2","i2cdetect -y -r 2 2>/dev/null"),
 ("umap","for f in /proc/umap/*; do echo \"----- $f\"; cat \"$f\" 2>/dev/null; done"),
 ("meminfo","cat /proc/meminfo"),
 ("cmdline","cat /proc/cmdline"),
 ("mtd","cat /proc/mtd"),
 ("mmz","cat /proc/media-mem 2>/dev/null; cat /proc/mmz 2>/dev/null; cat /proc/jmem 2>/dev/null"),
 ("vpu","cat /proc/driver/vpu 2>/dev/null"),
 ("isp","cat /proc/driver/isp 2>/dev/null"),
 ("sadc","cat /proc/driver/sadc 2>/dev/null"),
 ("dmesg","dmesg 2>/dev/null"),
]
def main():
    try: pwd=getpass.getpass("Telnet password for root (typed by you, not stored): ").encode()
    except Exception:
        sys.stdout.write("Telnet password: "); sys.stdout.flush(); pwd=sys.stdin.readline().strip().encode()
    if not pwd: sys.exit("no password")
    for ip in IPS:
        out=os.path.join(BASE,ip); os.makedirs(out,exist_ok=True)
        print("==== %s ===="%ip)
        try:
            cam=Cam(ip,pwd); cam.login()
            parts=["# board-profile recon %s  %s\n"%(ip,time.strftime("%Y-%m-%d %H:%M:%S"))]
            for name,cmd in CMDS:
                print("   %s"%name)
                parts.append("\n===== %s =====\n%s\n"%(name,cam.run(cmd)))
            cam.close()
            open(os.path.join(out,"port-recon.txt"),"w",encoding="utf-8").write("\n".join(parts))
            print("   saved %s\\port-recon.txt"%out)
        except Exception as e: print("   FAILED: %s"%e)
if __name__=="__main__": main()
