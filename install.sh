#!/bin/bash
# Installs the TSTP MTouch workaround for Raspberry Pi 5.
#
#   sudo ./install.sh                         install driver + kernel setting
#   sudo ./install.sh --map-output HDMI-A-1   also map touch to that screen in labwc
#
set -euo pipefail

QUIRK="0x0416:0xc168:0x4"
CMDLINE=/boot/firmware/cmdline.txt
[ -f "$CMDLINE" ] || CMDLINE=/boot/cmdline.txt
DIR="$(cd "$(dirname "$0")" && pwd)"
MAP_OUTPUT=""

while [ $# -gt 0 ]; do
  case "$1" in
    --map-output) MAP_OUTPUT="${2:-}"; shift 2 ;;
    -h|--help) sed -n '2,6p' "$0"; exit 0 ;;
    *) echo "Unknown option: $1"; exit 1 ;;
  esac
done

if [ "$(id -u)" -ne 0 ]; then
  echo "Please run with sudo: sudo ./install.sh"; exit 1
fi

model="$(tr -d '\0' < /proc/device-tree/model 2>/dev/null || echo unknown)"
echo "==> Board: $model"
case "$model" in
  *"Raspberry Pi 5"*|*"Raspberry Pi 500"*|*"Compute Module 5"*) ;;
  *) echo "    Note: this workaround is meant for the Pi 5 family. Continuing anyway." ;;
esac

echo "==> Installing dependencies (python3-usb, python3-evdev)"
apt-get install -y python3-usb python3-evdev >/dev/null

echo "==> Installing driver to /usr/local/bin/mtouch-driver"
install -m 755 "$DIR/mtouch-driver.py" /usr/local/bin/mtouch-driver

echo "==> Installing systemd service"
install -m 644 "$DIR/systemd/mtouch.service" /etc/systemd/system/mtouch.service
echo uinput > /etc/modules-load.d/mtouch-uinput.conf
systemctl daemon-reload
systemctl enable mtouch.service >/dev/null

echo "==> Adding usbhid.quirks=$QUIRK to $CMDLINE"
if grep -q "$QUIRK" "$CMDLINE"; then
  echo "    already present"
else
  cp "$CMDLINE" "$CMDLINE.before-mtouch"
  if grep -q "usbhid.quirks=" "$CMDLINE"; then
    sed -i "1 s/usbhid.quirks=\([^ ]*\)/usbhid.quirks=\1,$QUIRK/" "$CMDLINE"
  else
    sed -i "1 s/\$/ usbhid.quirks=$QUIRK/" "$CMDLINE"
  fi
  echo "    done (backup: $CMDLINE.before-mtouch)"
fi

if [ -n "$MAP_OUTPUT" ]; then
  USER_NAME="${SUDO_USER:-}"
  if [ -z "$USER_NAME" ] || [ "$USER_NAME" = root ]; then
    echo "    Skipping labwc mapping: run with sudo from the desktop user's account."
  else
    HOME_DIR="$(getent passwd "$USER_NAME" | cut -d: -f6)"
    RC="$HOME_DIR/.config/labwc/rc.xml"
    echo "==> Mapping touch to $MAP_OUTPUT in $RC"
    mkdir -p "$(dirname "$RC")"
    if [ ! -f "$RC" ]; then
      if [ -f /etc/xdg/labwc/rc.xml ]; then cp /etc/xdg/labwc/rc.xml "$RC"
      else printf '<?xml version="1.0"?>\n<labwc_config>\n</labwc_config>\n' > "$RC"; fi
    fi
    if grep -q 'deviceName="TSTP MTouch (userspace)"' "$RC"; then
      sed -i "s#\(deviceName=\"TSTP MTouch (userspace)\" mapToOutput=\"\)[^\"]*#\1$MAP_OUTPUT#" "$RC"
    else
      sed -i "s#</\(labwc\|openbox\)_config>#  <touch deviceName=\"TSTP MTouch (userspace)\" mapToOutput=\"$MAP_OUTPUT\" />\n&#" "$RC"
    fi
    chown -R "$USER_NAME:" "$HOME_DIR/.config/labwc"
  fi
fi

echo
echo "Installed. Reboot to apply:  sudo reboot"
echo "After the reboot:  systemctl status mtouch   (should say 'Touchscreen connected')"
