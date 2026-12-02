#!/bin/bash
# Removes the TSTP MTouch workaround.  Run: sudo ./uninstall.sh
set -euo pipefail

QUIRK="0x0416:0xc168:0x4"
CMDLINE=/boot/firmware/cmdline.txt
[ -f "$CMDLINE" ] || CMDLINE=/boot/cmdline.txt

if [ "$(id -u)" -ne 0 ]; then
  echo "Please run with sudo: sudo ./uninstall.sh"; exit 1
fi

systemctl disable --now mtouch.service 2>/dev/null || true
rm -f /etc/systemd/system/mtouch.service /usr/local/bin/mtouch-driver /etc/modules-load.d/mtouch-uinput.conf
systemctl daemon-reload

# Remove the quirk whether it is alone or part of a comma-separated list.
sed -i -e "s/,$QUIRK//" -e "s/usbhid.quirks=$QUIRK,/usbhid.quirks=/" -e "s/ usbhid.quirks=$QUIRK//" "$CMDLINE"

echo "Removed. If you added a labwc mapping, delete the 'TSTP MTouch (userspace)' line"
echo "from ~/.config/labwc/rc.xml. Reboot to finish:  sudo reboot"
echo "WARNING: without this workaround, plugging the touchscreen into a Pi 5 USB port"
echo "will crash that USB controller again."
