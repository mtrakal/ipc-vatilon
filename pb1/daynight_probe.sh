#!/bin/sh
# Day/Night sensor pin probe for OpenIPC on PB1 / IF56N (FH8856).
# Usage on the camera (via SSH):   sh /tmp/daynight_probe.sh LABEL
#   run once with lens UNCOVERED (bright):   sh daynight_probe.sh light
#   run once with lens COVERED  (dark):      sh daynight_probe.sh dark
# Compare the two outputs. READ-ONLY on outputs (never drives IR-cut/LEDs).
LBL="${1:-run}"
echo "================ daynight-probe label=$LBL $(date) ================"

echo "--- GPIO inputs (sense lines) ---"
# Candidate pins from vendor ipcam pin table. Only inputs are meaningful for sensing.
for g in 0 1 2 3 7 11 13 20 26; do
  d=/sys/class/gpio/gpio$g
  [ -d "$d" ] || echo $g > /sys/class/gpio/export 2>/dev/null
  [ -d "$d" ] || d=/sys/class/gpio/GPIO$g            # vendor-style name fallback
  dir=$(cat "$d/direction" 2>/dev/null)
  val=$(cat "$d/value" 2>/dev/null)
  printf "GPIO%-3s dir=%-4s val=%s\n" "$g" "${dir:-NA}" "${val:-NA}"
done

echo "--- SAR-ADC / photoresistor (analog path) ---"
found=0
for f in /sys/bus/iio/devices/*/in_voltage*_raw; do
  [ -e "$f" ] && { echo "$f = $(cat "$f" 2>/dev/null)"; found=1; }
done
for p in /proc/fh_sadc /proc/driver/sadc /proc/sadc /sys/class/sadc/*/value; do
  [ -e "$p" ] && { echo "$p:"; cat "$p" 2>/dev/null; found=1; }
done
[ "$found" = 0 ] && echo "(no sysfs/proc ADC node exposed by this OpenIPC build)"

echo "--- what majestic currently thinks ---"
grep -iE 'night|ircut|gpio|backlight|light' /etc/majestic.yaml 2>/dev/null
echo "--- current night state ---"
cli -g .nightMode 2>/dev/null
echo "================ end $LBL ================"
