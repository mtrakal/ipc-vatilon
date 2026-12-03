#!/bin/sh
# Retrofit the two recovery hooks onto the bootcmd of an ALREADY-RUNNING OpenIPC camera that
# kept the VENDOR U-Boot (Vatilon PB1 / IF56N / FH8856 V100). Run it ON the camera (SSH).
# Idempotent: it strips any existing leading `bootupdate;` / `sleep N;` and prepends
#
#     bootupdate; sleep N; <the rest of the current bootcmd>
#
#  * bootupdate -- the vendor U-Boot's network flasher (UDP 10088, HSBTUPV1): UART-free
#                  recovery with tools/fh_bootupdate.py from a PC in the same L2 segment.
#                  It only works while the factory product info (magic 0x12345678 at flash
#                  0x7FF000) is in flash -- this script checks for it and warns.
#  * sleep N    -- this U-Boot ignores keys at "Hit any key to stop autoboot"; Ctrl-C during
#                  `sleep` (or during bootupdate) is the way to the U-Boot> prompt over UART.
#
# Usage on the camera:   sh retrofit_bootcmd.sh [seconds]      (default 3)
# Refs: pb1/OPENIPC_PORT.md, pb4/OPENIPC_PORT.md ("Network flashing without UART").
# The PB4 (V200) is different: Linux fw_setenv cannot write its env -- do not run it there.

SLEEP="${1:-3}"

cur=$(fw_printenv -n bootcmd 2>/dev/null)
[ -n "$cur" ] || { echo "ERROR: cannot read bootcmd (fw_printenv / env not readable)"; exit 1; }
echo "current bootcmd: $cur"

rest="$cur"
while :; do
    case "$rest" in
        bootupdate\;*) rest="${rest#bootupdate;}" ;;
        sleep\ [0-9]*\;*) rest="${rest#*;}" ;;
        " "*) rest="${rest# }" ;;
        *) break ;;
    esac
done
want="bootupdate; sleep $SLEEP; $rest"

if [ "$cur" = "$want" ]; then
    echo "OK: bootcmd already starts with 'bootupdate; sleep $SLEEP;' -- nothing to do"
else
    fw_setenv bootcmd "$want" || { echo "ERROR: fw_setenv failed"; exit 1; }
    new=$(fw_printenv -n bootcmd 2>/dev/null)
    echo "new bootcmd:     $new"
    [ "$new" = "$want" ] || { echo "ERROR: verification failed -- bootcmd NOT updated"; exit 1; }
fi

# product info check: the last 64 KiB of the 8 MB flash, magic at +0xF000
part=$(awk -F: '/"factory"/ {print $1}' /proc/mtd)
if [ -n "$part" ]; then
    magic=$(dd if=/dev/$part bs=4096 skip=15 count=1 2>/dev/null | hexdump -n 4 -e '1/4 "%08x"')
    if [ "$magic" = "12345678" ]; then
        echo "OK: factory product info present on /dev/$part -> bootupdate will ask the network at boot"
    else
        echo "WARNING: /dev/$part has no product info (magic '$magic') -> bootupdate returns at once."
        echo "         Restore 0x7F0000-0x7FFFFF from THIS camera's stock backup (flashcp to /dev/$part)."
    fi
else
    echo "WARNING: no 'factory' partition in /proc/mtd. If rootfs_data runs to the end of the flash,"
    echo "         the factory product info at 0x7FF000 is gone and bootupdate returns at once."
    echo "         See pb1/OPENIPC_PORT.md: mtdparts ...,640k(rootfs_data),64k(factory) + restore the block."
fi
