"""macOS launcher for the patched mtkclient (used by bin/mtkp on Darwin only; Linux never runs this).

    python3 mtkp_darwin.py /path/to/mtkclient/mtk.py <mtkclient arguments ...>

Why: pyusb claims the target interface before every control transfer addressed to an interface. On macOS
the unit's CDC control interface (interface 0) belongs to the system serial driver, a normal user cannot
take it away, and the claim fails with '[Errno 13] Access denied' before anything is sent. That stopped
kamakiri2 at its first request (GET_LINE_CODING) on 2026-12-20. macOS does not need the claim: control
transfers go through the device, not the interface (checked on other devices: the same request without
the claim reaches the device). mtkclient itself already ignores the failed claim of interface 0 at
connect time (usblib.py), and upstream kamakiri.py disables the automatic claim the same way.

What this does: from the exploit's first request on (an IN class request to an interface, 0xA1: nothing
in the connect/handshake path sends one), a control transfer that fails with EACCES is repeated once with
pyusb's automatic claim turned off for that call. Before that point nothing is changed: mtkclient's
handshake also sends SET_LINE_CODING / SET_CONTROL_LINE_STATE, which fail the same way and are ignored
by mtkclient, and the handshake was seen to work on macOS exactly like that (first run, 2026-12-20).
A first version of this launcher let those two through as well; that run never completed the handshake
(battery was low too, so the cause is open). One change at a time. Nothing else changes; the pinned mtkclient tree is not modified, so its
hashes (mtkclient/PIN.json) still hold.
"""
import errno
import os
import runpy
import sys

import usb.core

_orig_ctrl_transfer = usb.core.Device.ctrl_transfer
_told = []
_armed = []        # set by the first 0xA1 request (the exploit has started)


def _ctrl_transfer(self, *args, **kwargs):
    try:
        return _orig_ctrl_transfer(self, *args, **kwargs)
    except usb.core.USBError as e:
        req_type = args[0] if args else kwargs.get("bmRequestType")
        if e.errno != errno.EACCES or not (_armed or req_type == 0xA1):
            raise
        _armed.append(1)
        if not _told:
            _told.append(1)
            print("mtkp(macOS): interface claim refused (Errno 13); sending the control transfer without "
                  "the claim", flush=True)
        ctx = self._ctx
        ctx.managed_claim_interface = lambda *a, **k: None       # instance attribute hides the method
        try:
            return _orig_ctrl_transfer(self, *args, **kwargs)
        finally:
            del ctx.managed_claim_interface


def install():
    usb.core.Device.ctrl_transfer = _ctrl_transfer


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit("usage: mtkp_darwin.py /path/to/mtkclient/mtk.py [arguments ...]")
    install()
    script = sys.argv[1]
    sys.argv = sys.argv[1:]
    sys.path.insert(0, os.path.dirname(os.path.abspath(script)))
    runpy.run_path(script, run_name="__main__")
