#!/usr/bin/env python3
# =============================================================================
# fw_setenv_livetest.py -- LIVE test of the fw_setenv WRITE path on a stock PB1 / IF56N.
#
# Touches only a HARMLESS scratch variable (never bootargs/bootcmd). Goal: prove that
# the OpenIPC fw_setenv (uploaded to /tmp, run through the musl loader) can really
# WRITE the U-Boot env on the vendor system, before trusting it in a flash.
#
# Steps: back up mtd0 -> upload tools -> set testvar -> read back -> CRC check
#        -> U-Boot code (0x0-0x40000) unchanged? -> unset testvar -> read back
#        -> final comparison with the original -> cleanup.
#
# Reuses flash_openipc_pb1.py (same folder). On the PB1 it passed (2026-11-29).
# On the PB4 (V200) the same write FAILS by design: see pb4/OPENIPC_PORT.md.
#
# Usage: python fw_setenv_livetest.py --ip <camera-ip> --openipc-dir ./openipc
# =============================================================================
import argparse, os, sys, time, binascii, struct, io

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import flash_openipc_pb1 as F

TESTVAR = "zz_livetest"
TESTVAL = "hello_%d" % int(time.time())

def dump_mtd0(cam, ip):
    cam.run("printf 'exec cat /dev/mtd0\\n' > /tmp/d0.sh")
    F.inetd_start(cam, ["29050 stream tcp nowait root /bin/sh sh /tmp/d0.sh"])
    data = F.pull_bytes(ip, 29050)
    F.inetd_stop(cam); cam.run("rm -f /tmp/d0.sh")
    if len(data) != 0x50000:
        raise RuntimeError("mtd0 dump is %d B, expected 0x50000" % len(data))
    return data

def env_crc_ok(mtd0_bytes):
    env = mtd0_bytes[F.ENV_OFF:F.ENV_OFF+F.ENV_SIZE]
    stored = struct.unpack("<I", env[:4])[0]
    calc = binascii.crc32(env[4:]) & 0xffffffff
    return stored == calc, stored, calc

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ip", required=True)
    ap.add_argument("--openipc-dir", required=True)
    ap.add_argument("--ncat", default=r"C:\Program Files (x86)\Nmap\ncat")
    a = ap.parse_args()
    F.NCAT = F.find_ncat(a.ncat)

    fails = []
    def check(label, cond):
        print("[check] %-4s %s" % ("OK " if cond else "FAIL", label))
        if not cond: fails.append(label)
        return cond

    cam = F.Cam(a.ip); cam.login()
    try:
        F.recon(cam)

        print("\n== 1) back up mtd0 (before the test) ==")
        mtd0_before = dump_mtd0(cam, a.ip)
        ok, stored, calc = env_crc_ok(mtd0_before)
        check("env CRC valid BEFORE the test (0x%08X==0x%08X)" % (stored, calc), ok)

        print("\n== 2) upload tools (flashcp/libc.so/fw_printenv) ==")
        env0 = F.upload_tools(cam, a.ip, a.openipc_dir)
        check("test variable %r does NOT exist beforehand" % TESTVAR, F.fw_getvar(env0, TESTVAR) is None)
        oba0, obc0 = F.fw_getvar(env0, "bootargs"), F.fw_getvar(env0, "bootcmd")
        print("   bootargs (original): %s" % oba0)
        print("   bootcmd  (original): %s" % obc0)

        print("\n== 3) fw_setenv %s=%s ==" % (TESTVAR, TESTVAL))
        out = cam.run("/tmp/libc.so /tmp/fw_setenv -c /tmp/fw_env.config %s '%s'; echo SETRC=$?"
                      % (TESTVAR, TESTVAL), timeout=30)
        print("   " + out.replace("\n", "\n   "))
        check("fw_setenv exit 0", "SETRC=0" in out)

        print("\n== 4) read back after SET ==")
        env1 = F.fw_printenv(cam)
        check("%s=%s is in the env" % (TESTVAR, TESTVAL), F.fw_getvar(env1, TESTVAR) == TESTVAL)
        check("bootargs UNCHANGED after SET", F.fw_getvar(env1, "bootargs") == oba0)
        check("bootcmd UNCHANGED after SET", F.fw_getvar(env1, "bootcmd") == obc0)

        print("\n== 5) mtd0 dump after SET + CRC and U-Boot code check ==")
        mtd0_afterset = dump_mtd0(cam, a.ip)
        ok, stored, calc = env_crc_ok(mtd0_afterset)
        check("env CRC valid AFTER set (0x%08X==0x%08X)" % (stored, calc), ok)
        check("U-Boot code (0x0-0x40000) unchanged", mtd0_afterset[:F.BOOT_LEN] == mtd0_before[:F.BOOT_LEN])
        changed = sum(1 for x, y in zip(mtd0_before[F.ENV_OFF:], mtd0_afterset[F.ENV_OFF:]) if x != y)
        print("   bytes changed in the env region: %d / %d" % (changed, F.ENV_SIZE))

        print("\n== 6) fw_setenv %s (remove the test variable) ==" % TESTVAR)
        out = cam.run("/tmp/libc.so /tmp/fw_setenv -c /tmp/fw_env.config %s; echo UNSETRC=$?"
                      % TESTVAR, timeout=30)
        print("   " + out.replace("\n", "\n   "))
        check("fw_setenv (unset) exit 0", "UNSETRC=0" in out)

        print("\n== 7) read back after UNSET ==")
        env2 = F.fw_printenv(cam)
        check("%s is GONE from the env" % TESTVAR, F.fw_getvar(env2, TESTVAR) is None)
        check("bootargs UNCHANGED after UNSET", F.fw_getvar(env2, "bootargs") == oba0)
        check("bootcmd UNCHANGED after UNSET", F.fw_getvar(env2, "bootcmd") == obc0)

        print("\n== 8) final mtd0 dump + comparison with the original ==")
        mtd0_final = dump_mtd0(cam, a.ip)
        ok, stored, calc = env_crc_ok(mtd0_final)
        check("env CRC valid at the end (0x%08X==0x%08X)" % (stored, calc), ok)
        check("U-Boot code (0x0-0x40000) unchanged at the end", mtd0_final[:F.BOOT_LEN] == mtd0_before[:F.BOOT_LEN])
        byte_identical = mtd0_final == mtd0_before
        print("   mtd0 byte-identical to the original: %s" % byte_identical)
        if not byte_identical:
            d = sum(1 for x, y in zip(mtd0_before, mtd0_final) if x != y)
            print("   (%d bytes differ -- may be only env entry order/padding; content verified above via fw_printenv)" % d)

        print("\n== 9) cleanup ==")
        F.cleanup_tmp(cam)
        print("   done")
    finally:
        cam.close()

    print("\n" + "=" * 60)
    if fails:
        print("TEST FAILED (%d):" % len(fails))
        for f in fails: print("   - " + f)
        sys.exit(1)
    print("ALL CHECKS PASSED -- fw_setenv WRITE works on this hardware.")

if __name__ == "__main__":
    main()
