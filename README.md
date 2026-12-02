# pi5-mtouch-fix

**Fix for USB touchscreens with the TSTP MTouch controller (`0416:c168`) that kill the USB ports on a Raspberry Pi 5.**

If you plug one of these touchscreens into a Pi 5 and about 10 seconds later your keyboard and mouse stop working and touch never works, this repo is for you. It works around [raspberrypi/linux#6079](https://github.com/raspberrypi/linux/issues/6079) without a hub, a firmware downgrade or a second computer.

## Symptoms

`dmesg` shows the touchscreen connecting, then the USB controller dying about 10 seconds later:

```
usb 3-1: New USB device found, idVendor=0416, idProduct=c168, bcdDevice= 0.00
usb 3-1: Product: MTouch
usb 3-1: Manufacturer: TSTP
usb 3-1: SerialNumber: CMTP_1.0
xhci-hcd xhci-hcd.1: xHCI host not responding to stop endpoint command
xhci-hcd xhci-hcd.1: xHCI host controller not responding, assume dead
xhci-hcd xhci-hcd.1: HC died; cleaning up
```

Every device on that pair of USB ports disconnects until you reboot. The same screen works fine on a Pi 3, a Pi 4 or a PC.

Things that **don't** fix it (all tested): USB hubs, `usbcore.autosuspend=-1`, `usbhid.quirks` with `NO_INIT_REPORTS`/`ALWAYS_POLL`/`NOGET`, blacklisting `hid_multitouch`, `usbcore.quirks=…:rng`, the RP1 register change suggested in #6079, other ports, other cables, a separately powered screen.

## What's actually going on

A USB capture (`usbmon` + xHCI trace, see [docs/evidence.md](docs/evidence.md)) shows the exact sequence:

1. The touch chip enumerates normally. All descriptors are read fine.
2. The kernel's `usbhid` driver sends the standard HID **SET_IDLE** request (`21 0a 0000 0000`) while setting the device up.
3. **The touch chip never completes SET_IDLE.** It NAKs it forever.
4. After 5 s the kernel times out and asks the controller to cancel the transfer (*Stop Endpoint* command).
5. **The Pi 5's RP1 xHCI controller never completes the Stop Endpoint command** for that stuck control transfer.
6. After another 5 s the kernel declares the whole controller dead.

So it takes two faults: a touch chip that ignores a basic HID request, and an RP1 USB controller that can't cancel a transfer to a device in that state. Other USB controllers cancel it and carry on, which is why the screen works everywhere else.

## The fix

1. Add `usbhid.quirks=0x0416:0xc168:0x4` (`HID_QUIRK_IGNORE`) to the kernel command line. `usbhid` then skips the device **before** sending SET_IDLE, so the controller never gets stuck.
2. A small userspace driver (`mtouch-driver`, Python) reads the touch reports straight from the interrupt endpoint and creates a normal multitouch input device through `/dev/uinput`. It never sends any control request to the chip. libinput, labwc, Wayfire, X11 and Chromium see it as an ordinary touchscreen called **`TSTP MTouch (userspace)`**.

It supports up to 10 fingers, re-attaches automatically if the cable is unplugged and plugged back in, and starts at boot as a systemd service.

## Tested on

| | |
|---|---|
| Board | Raspberry Pi 5 Model B Rev 1.1 |
| OS | Raspberry Pi OS (Debian 13 "trixie"), labwc / Wayland |
| Kernel | 6.18.65+rpt-rpi-2712 |
| Bootloader | 2026-11-29 (latest at the time) |
| Screen | CX101TP-C 10.1" HDMI touch monitor (touch over USB-C) |
| Touch controller | `0416:c168` TSTP MTouch, serial `CMTP_1.0` |

Other screens with the same `0416:c168` TSTP MTouch controller should work. Many cheap 7"–15.6" HDMI touch monitors use it. Check with `lsusb` (on another computer, or before the Pi 5's controller dies) and look for `0416:c168`. If yours works, or doesn't, please open an issue with your screen model.

## Install

```bash
git clone https://github.com/Barquito0/pi5-mtouch-fix.git
cd pi5-mtouch-fix
sudo ./install.sh
sudo reboot
```

The installer:
- installs `python3-usb` and `python3-evdev`
- installs the driver as `/usr/local/bin/mtouch-driver` and enables the `mtouch` service
- adds `usbhid.quirks=0x0416:0xc168:0x4` to `/boot/firmware/cmdline.txt`, keeping a backup at `cmdline.txt.before-mtouch` (if you already have a `usbhid.quirks=` entry, it adds to it)

After the reboot, plug in the touch cable and check:

```bash
systemctl status mtouch          # should say "Touchscreen connected"
sudo dmesg | grep "HC died"      # should print nothing
```

## Rotated screen (labwc)

If your screen is rotated, map touch to the screen so taps follow the rotation:

```bash
sudo ./install.sh --map-output HDMI-A-1
```

Run it with `sudo` from the desktop user's account. It adds this line to `~/.config/labwc/rc.xml`:

```xml
<touch deviceName="TSTP MTouch (userspace)" mapToOutput="HDMI-A-1" />
```

Use `wlr-randr` to find your output name. On Wayfire or X11, use *Screen Configuration → Touchscreen* and pick `TSTP MTouch (userspace)` instead.

## Troubleshooting

**See the raw touch data** (stop the service first):
```bash
sudo systemctl stop mtouch
sudo mtouch-driver --raw
```
Touch the screen and you should see lines starting with `01 01 …` while touching and `01 00 …` when you lift your finger. To exit, press **Ctrl+C, then tap the screen once**. The program exits after its next read, which avoids cancelling a pending transfer.

**Different USB ID?** If your screen's controller is a close relative with another ID, try:
```bash
sudo mtouch-driver --raw --vid 0416 --pid c169
```
You also need a matching `usbhid.quirks=0x0416:0xc169:0x4` entry in `cmdline.txt`.

## Known limitation

The bug is still in the RP1 controller. **Stopping or restarting the driver** (`systemctl restart mtouch`, shutdown) cancels its pending read, and that can still crash the controller the touch cable is on. In normal use the driver just keeps running, so this doesn't come up. Keep your keyboard and mouse on the **other** pair of USB ports from the touch cable (each Pi 5 controller drives one black and one blue port), and they stay safe either way.

## Uninstall

```bash
sudo ./uninstall.sh
sudo reboot
```

## Credits and links

- Root-cause analysis and driver: [SyntraTech](https://syntraxtech.com)
- Raspberry Pi bug report: [raspberrypi/linux#6079 – USB Touchscreen kills xHCI Controller](https://github.com/raspberrypi/linux/issues/6079)
- Related fix for a sibling controller (`eeef:2828` / `0416:c169`) that fails differently: [DolbsK/uperfect-touch-linux](https://github.com/DolbsK/uperfect-touch-linux)

## License

MIT, see [LICENSE](LICENSE).
