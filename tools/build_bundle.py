#!/usr/bin/env python3
# Build a flat musl bundle for majestic from the OpenIPC rootfs (symlinks resolved to real files
# by DT_SONAME / version-prefix). Output: openipc_v200/bundle/<needed-name> copies.
import os, re, subprocess, shutil, sys

OIDIR = os.environ.get("OPENIPC_DIR", "openipc_v200")
ROOT = os.environ.get("ROOTFS_DIR", os.path.join(OIDIR, "rootfs"))
POOL = [os.path.join(ROOT,"usr","lib"), os.path.join(ROOT,"usr","lib","sensors"), os.path.join(ROOT,"lib")]
OUT  = os.environ.get("BUNDLE_DIR", os.path.join(OIDIR, "bundle"))
READELF = os.environ.get("READELF", "readelf")

def readelf_d(path):
    try:
        out = subprocess.run([READELF,"-d",path],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=30).stdout.decode("utf-8","replace")
    except Exception:
        return None,None,[]
    soname=None; needed=[]
    for ln in out.splitlines():
        m=re.search(r"\(SONAME\).*\[([^\]]+)\]",ln)
        if m: soname=m.group(1)
        m=re.search(r"\(NEEDED\).*\[([^\]]+)\]",ln)
        if m: needed.append(m.group(1))
    return soname,needed

# index the pool: real (non-zero) files only
by_soname={}; by_name={}; realfiles=[]
for d in POOL:
    if not os.path.isdir(d): continue
    for fn in os.listdir(d):
        p=os.path.join(d,fn)
        if not os.path.isfile(p): continue
        if os.path.getsize(p)==0: continue   # broken symlink from 7z
        by_name[fn]=p; realfiles.append((fn,p))
        so,_=readelf_d(p)
        if so and so not in by_soname: by_soname[so]=p

def resolve(name):
    # 1) exact soname match  2) exact filename  3) version-prefix (libz.so.1 -> libz.so.1.3.1)
    if name in by_soname: return by_soname[name]
    if name in by_name and os.path.getsize(by_name[name])>0: return by_name[name]
    cands=[p for fn,p in realfiles if fn==name or fn.startswith(name+".")]
    if cands:
        cands.sort(key=lambda p:len(os.path.basename(p)))
        return cands[-1]
    # base soname family: strip trailing version digits and match by prefix
    base=re.sub(r"(\.so).*$",r"\1",name)
    cands=[p for fn,p in realfiles if fn.startswith(base)]
    if cands:
        cands.sort(key=lambda p:len(os.path.basename(p)))
        return cands[-1]
    return None

majestic=os.path.join(ROOT,"usr","bin","majestic")
_,need0=readelf_d(majestic)
seen=set(); queue=list(need0); resolved={}; missing=[]
while queue:
    n=queue.pop(0)
    if n in seen: continue
    seen.add(n)
    if n in ("libc.so","ld-musl-arm.so.1"):   # provided as the loader
        continue
    p=resolve(n)
    if not p: missing.append(n); continue
    resolved[n]=p
    _,nn=readelf_d(p)
    for x in nn:
        if x not in seen: queue.append(x)

if os.path.isdir(OUT): shutil.rmtree(OUT)
os.makedirs(OUT)
# loader
libc=os.path.join(ROOT,"lib","libc.so")
shutil.copy2(libc, os.path.join(OUT,"ld-musl-arm.so.1"))
shutil.copy2(libc, os.path.join(OUT,"libc.so"))
# majestic
shutil.copy2(majestic, os.path.join(OUT,"majestic"))
# sensor lib for phase B
sens=os.path.join(ROOT,"usr","lib","sensors","libgc4653_mipi.so")
if os.path.isfile(sens) and os.path.getsize(sens)>0:
    shutil.copy2(sens, os.path.join(OUT,"libgc4653_mipi.so"))
# resolved deps under their NEEDED name
total=0
for name,p in sorted(resolved.items()):
    dst=os.path.join(OUT,name)
    shutil.copy2(p,dst); total+=os.path.getsize(dst)
# report
print("resolved %d libs; missing: %s"%(len(resolved), missing or "none"))
sz=sum(os.path.getsize(os.path.join(OUT,f)) for f in os.listdir(OUT))
print("bundle files: %d, total %.2f MB"%(len(os.listdir(OUT)), sz/1048576))
for f in sorted(os.listdir(OUT)):
    print("  %8d  %s"%(os.path.getsize(os.path.join(OUT,f)), f))
