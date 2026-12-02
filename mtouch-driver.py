#!/usr/bin/env python3
"""
mtouch-driver: userspace driver for TSTP MTouch (USB 0416:c168) touchscreens.

Why this exists
---------------
On the Raspberry Pi 5, the kernel's usbhid driver sends HID SET_IDLE while it
sets the device up. This touch chip never completes that request, and the
Pi 5's USB controller (RP1 xHCI) then hangs on the cancel ("Stop Endpoint")
and is declared dead ("HC died"), taking every port on it down.

With the kernel parameter  usbhid.quirks=0x0416:0xc168:0x4  the kernel ignores
the touch chip entirely, so SET_IDLE is never sent. This program then reads
the touch reports straight from interrupt endpoint 0x81 and creates a normal
multitouch device through /dev/uinput that libinput / labwc / Chromium use.

Report format (report ID 1, 56 bytes), from the device's HID descriptor:
  byte 0        report ID (0x01)
  10 x 5 bytes  per contact: [bit0 tip, bits1-7 contact id] [X u16 LE] [Y u16 LE]
  4 bytes       scan time
  1 byte        contact count
X range 0..1366, Y range 0..768.

Usage:
  sudo mtouch-driver           run the driver
  sudo mtouch-driver --raw     also print every raw report (debug)

Project: https://github.com/Barquito0/pi5-mtouch-fix  (MIT License)
"""
import argparse
import struct
import sys
import time

import usb.core
import usb.util
from evdev import AbsInfo, UInput, ecodes as e

VID, PID = 0x0416, 0xC168  # overridable with --vid / --pid
INTERFACE = 0
EP_IN = 0x81
REPORT_ID = 0x01
REPORT_LEN = 56
N_CONTACTS = 10
X_MAX, Y_MAX = 1366, 768
RES = 6  # units per mm (1366 units over 8.80 in)
NAME = "TSTP MTouch (userspace)"
RAW = False


def log(*args):
    print(*args, flush=True)


def make_uinput():
    caps = {
        e.EV_KEY: [e.BTN_TOUCH],
        e.EV_ABS: [
            (e.ABS_X, AbsInfo(0, 0, X_MAX, 0, 0, RES)),
            (e.ABS_Y, AbsInfo(0, 0, Y_MAX, 0, 0, RES)),
            (e.ABS_MT_SLOT, AbsInfo(0, 0, N_CONTACTS - 1, 0, 0, 0)),
            (e.ABS_MT_TRACKING_ID, AbsInfo(0, 0, 65535, 0, 0, 0)),
            (e.ABS_MT_POSITION_X, AbsInfo(0, 0, X_MAX, 0, 0, RES)),
            (e.ABS_MT_POSITION_Y, AbsInfo(0, 0, Y_MAX, 0, 0, RES)),
        ],
    }
    return UInput(caps, name=NAME, vendor=VID, product=PID, version=1,
                  bustype=e.BUS_USB, input_props=[e.INPUT_PROP_DIRECT])


def parse(data):
    """Return (contacts, count) or None. contacts = [(tip, cid, x, y), ...]."""
    if len(data) < REPORT_LEN or data[0] != REPORT_ID:
        return None
    contacts = []
    for i in range(N_CONTACTS):
        off = 1 + i * 5
        b = data[off]
        x, y = struct.unpack_from("<HH", data, off + 1)
        contacts.append((b & 1, b >> 1, min(x, X_MAX), min(y, Y_MAX)))
    count = data[55]
    return contacts, count


class Tracker:
    """Turns per-report contact lists into Linux multitouch (type B) events."""

    def __init__(self, ui):
        self.ui = ui
        self.active = {}     # contact id -> slot
        self.next_tid = 1
        self.touching = False

    def _free_slot(self):
        used = set(self.active.values())
        for s in range(N_CONTACTS):
            if s not in used:
                return s
        return None

    def handle(self, contacts, count):
        if count == 0:
            entries = [c for c in contacts if c[0]]
        else:
            entries = contacts[:min(count, N_CONTACTS)]
        down = {}
        for tip, cid, x, y in entries:
            if tip:
                down[cid] = (x, y)

        w = self.ui.write
        # releases
        for cid in [c for c in self.active if c not in down]:
            w(e.EV_ABS, e.ABS_MT_SLOT, self.active.pop(cid))
            w(e.EV_ABS, e.ABS_MT_TRACKING_ID, -1)
        # new contacts and moves
        for cid, (x, y) in down.items():
            slot = self.active.get(cid)
            if slot is None:
                slot = self._free_slot()
                if slot is None:
                    continue
                self.active[cid] = slot
                w(e.EV_ABS, e.ABS_MT_SLOT, slot)
                w(e.EV_ABS, e.ABS_MT_TRACKING_ID, self.next_tid)
                self.next_tid = (self.next_tid + 1) % 65536 or 1
            else:
                w(e.EV_ABS, e.ABS_MT_SLOT, slot)
            w(e.EV_ABS, e.ABS_MT_POSITION_X, x)
            w(e.EV_ABS, e.ABS_MT_POSITION_Y, y)
        # single-touch pointer emulation (first active contact)
        if self.active:
            first = next(c for c in down if c in self.active)
            x, y = down[first]
            w(e.EV_ABS, e.ABS_X, x)
            w(e.EV_ABS, e.ABS_Y, y)
        touching = bool(self.active)
        if touching != self.touching:
            w(e.EV_KEY, e.BTN_TOUCH, 1 if touching else 0)
            self.touching = touching
        self.ui.syn()

    def release_all(self):
        self.handle([], 0)


def open_device():
    dev = usb.core.find(idVendor=VID, idProduct=PID)
    if dev is None:
        return None
    try:
        if dev.is_kernel_driver_active(INTERFACE):
            log("A kernel driver is bound to the touchscreen. Is "
                f"usbhid.quirks=0x{VID:04x}:0x{PID:04x}:0x4 in /boot/firmware/cmdline.txt?")
            return None
        # Note: no set_configuration(), no control requests at all.
        usb.util.claim_interface(dev, INTERFACE)
    except usb.core.USBError as ex:
        log(f"Could not claim touchscreen: {ex}")
        return None
    return dev


def main():
    global VID, PID, RAW
    ap = argparse.ArgumentParser(description="Userspace driver for TSTP MTouch touchscreens on Raspberry Pi 5")
    ap.add_argument("--raw", action="store_true", help="print every raw touch report (debug)")
    ap.add_argument("--vid", type=lambda v: int(v, 16), default=VID, help="USB vendor id in hex (default 0416)")
    ap.add_argument("--pid", type=lambda v: int(v, 16), default=PID, help="USB product id in hex (default c168)")
    args = ap.parse_args()
    VID, PID, RAW = args.vid, args.pid, args.raw
    ui = make_uinput()
    tracker = Tracker(ui)
    log(f"mtouch-driver started, input device '{NAME}'")
    waiting_logged = False
    while True:
        dev = open_device()
        if dev is None:
            if not waiting_logged:
                log(f"Waiting for touchscreen {VID:04x}:{PID:04x} ...")
                waiting_logged = True
            time.sleep(2)
            continue
        waiting_logged = False
        log("Touchscreen connected")
        try:
            while True:
                # timeout=0 means wait forever: never cancel a pending read,
                # because cancelling transfers is what trips the Pi 5 bug.
                data = dev.read(EP_IN, 64, timeout=0)
                if RAW:
                    log(bytes(data).hex(" "))
                parsed = parse(data)
                if parsed:
                    tracker.handle(*parsed)
        except usb.core.USBError as ex:
            log(f"Touchscreen disconnected ({ex}), waiting ...")
            tracker.release_all()
            usb.util.dispose_resources(dev)
            time.sleep(2)


if __name__ == "__main__":
    main()
