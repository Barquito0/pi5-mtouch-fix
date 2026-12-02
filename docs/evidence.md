# Evidence: why the Pi 5 USB controller dies

Captured on a Raspberry Pi 5 Model B Rev 1.1, kernel `6.18.65+rpt-rpi-2712`, bootloader 2026-11-29, with xHCI tracing (`events/xhci-hcd`), `usbmon` and dynamic debug enabled. The touchscreen was plugged into bus 4 (`xhci-hcd.1`) at about 59 s.

## usbmon (bus 4, device 2 = touch chip)

```
59180011 S Ci:4:002:0 s 80 06 0100 0000 0012 18 <        GET_DESCRIPTOR device
59181818 C Ci:4:002:0 0 18 = 12010002 00000040 160468c1 00000102 0301
59181824 S Ci:4:002:0 s 80 06 0600 0000 000a 10 <        GET_DESCRIPTOR device qualifier
59183903 C Ci:4:002:0 -32 0                               (STALL, normal for full-speed)
59185908 S Ci:4:002:0 s 80 06 0200 0000 0009 9 <         GET_DESCRIPTOR config
59187824 C Ci:4:002:0 0 9 = 09024200 020100a0 32
59187831 S Ci:4:002:0 s 80 06 0200 0000 0042 66 <
59191816 C Ci:4:002:0 0 66 = ...                          (two HID interfaces)
59191822 .. 59203817                                      string descriptors, all OK
59236809 S Co:4:002:0 s 00 09 0001 0000 0000 0            SET_CONFIGURATION 1
59237822 C Co:4:002:0 0 0                                 OK
59240835 S Co:4:002:0 s 21 0a 0000 0000 0000 0            HID SET_IDLE, interface 0
69616236 C Co:4:002:0 -2 0                                never completed; killed 10.4 s later
```

## xHCI trace

```
59.241019 xhci_queue_trb: CTRL: bRequestType 21 bRequest 0a wValue 0000 wIndex 0000 wLength 0 ... 'Setup Stage'
59.241020 xhci_queue_trb: CTRL: ... 'Status Stage'
59.241020 xhci_ring_ep_doorbell: Ring doorbell for Slot 1 ep0in
          (no transfer event for 5.2 s: the device NAKs the status stage)
64.476216 xhci_dbg_cancel_urb: Cancel URB ..., dev 1, ep 0x0
64.476219 xhci_queue_trb: CMD: Stop Ring Command: slot 1 sp 0 ep 1
64.476220 xhci_ring_host_doorbell: Ring doorbell for Command Ring 0
          (no command completion event for 5.1 s)
69.596099 xhci_dbg_init: // Halt the HC
69.616271 xhci_dbg_cancel_urb: Killing URBs for slot ID 1, ep index 0
```

## dmesg

```
[   59.204014] usb 4-1: Product: MTouch
[   69.596087] xhci-hcd xhci-hcd.1: xHCI host not responding to stop endpoint command
[   69.616282] xhci-hcd xhci-hcd.1: HC died; cleaning up
```

## Conclusion

- The touch chip never completes HID `SET_IDLE`. `usbhid_parse()` sends it unconditionally (`drivers/hid/usbhid/hid-core.c`).
- The RP1 xHCI does not complete a **Stop Endpoint** command for a control endpoint whose transfer the device keeps NAKing. The kernel then halts the whole host controller.
- `HID_QUIRK_IGNORE` (`0x4`) makes `usbhid_parse()` return before `hid_set_idle()`. With it, the device stays enumerated and the controller stays alive. Verified: no `HC died`, and the device remained in `lsusb`.
- Plain interrupt-IN reads from endpoint `0x81` work without SET_IDLE or any feature report. The chip streams Windows-style multitouch reports (report ID 1, 10 contacts × 5 bytes, scan time, contact count).

## Device descriptors (from `lsusb -v`, read from sysfs without root)

```
Interface 0: HID, protocol 2 (Mouse), report descriptor 735 bytes
  EP 0x81 IN  interrupt, 64 bytes, interval 5
  EP 0x02 OUT interrupt, 64 bytes, interval 8
Interface 1: HID, protocol 1 (Keyboard), report descriptor 47 bytes
  EP 0x83 IN  interrupt, 8 bytes, interval 1
```

Input report 1 (from the HID report descriptor):

| Bytes | Field |
|---|---|
| 0 | report ID `0x01` |
| 1 + 5·n | bit 0: tip switch, bits 1–7: contact ID (n = 0..9) |
| 2 + 5·n | X, u16 little-endian, 0–1366 |
| 4 + 5·n | Y, u16 little-endian, 0–768 |
| 51–54 | scan time, u32 |
| 55 | contact count |

Tip: do **not** run `sudo lsusb -v` on a Pi 5 with this device connected. As root it requests the HID report descriptors from the device, which can trigger the same hang.
