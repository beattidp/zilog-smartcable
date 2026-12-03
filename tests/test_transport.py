"""Unit tests for ``zilog_smartcable.transport``."""

from __future__ import annotations

import errno
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
import usb.core

from zilog_smartcable.exceptions import CableNotFoundError
from zilog_smartcable.transport import (
    EP_BULK_IN,
    EP_BULK_OUT,
    SMART_CABLE_PID,
    ZILOG_VID,
    PyUsbCableTransport,
    SmartCableEnumerator,
)


def _fake_usb_device(bus: int = 3, address: int = 12) -> SimpleNamespace:
    ep_in = SimpleNamespace(
        bEndpointAddress=EP_BULK_IN, bmAttributes=0x02, wMaxPacketSize=512, bInterval=0
    )
    ep_out = SimpleNamespace(
        bEndpointAddress=EP_BULK_OUT, bmAttributes=0x02, wMaxPacketSize=512, bInterval=0
    )

    class FakeInterface(list):
        bInterfaceClass = 0xFF
        bInterfaceSubClass = 0x01
        bInterfaceProtocol = 0x01

    cfg = {(0, 0): FakeInterface([ep_in, ep_out])}
    return SimpleNamespace(
        bus=bus,
        address=address,
        idVendor=ZILOG_VID,
        idProduct=SMART_CABLE_PID,
        bcdDevice=0x0180,
        speed=3,
        iManufacturer=1,
        iProduct=2,
        iSerialNumber=3,
        get_active_configuration=lambda: cfg,
    )


def test_enumerator_disambiguates_multiple_cables_by_serial() -> None:
    """Multiple attached cables require --serial when opening, and filter cleanly."""
    dev_a = _fake_usb_device(bus=3, address=12)
    dev_b = _fake_usb_device(bus=3, address=14)
    strings = {
        (id(dev_a), 1): "ZiLOG, Inc.",
        (id(dev_a), 2): "USB Smart Cable",
        (id(dev_a), 3): "101202-000F",
        (id(dev_b), 1): "ZiLOG, Inc.",
        (id(dev_b), 2): "USB Smart Cable",
        (id(dev_b), 3): "101202-0010",
    }

    with patch(
        "zilog_smartcable.transport.usb.util.get_string",
        side_effect=lambda dev, idx: strings[(id(dev), idx)],
    ):
        enum = SmartCableEnumerator(find_devices_fn=lambda **_kw: [dev_b, dev_a])
        cables = enum.list_cables()
        assert [c.serial_number for c in cables] == ["101202-000F", "101202-0010"]

        with pytest.raises(CableNotFoundError, match="Multiple Zilog USB Smart Cables"):
            enum.find_raw_device()

        selected = enum.find_raw_device(serial="101202-0010")
        assert selected is dev_b


def test_enumerator_sysfs_fallback_on_eacces(tmp_path: Path) -> None:
    """EACCES during string descriptor read falls back to sysfs and sets access_error."""
    dev = _fake_usb_device(bus=3, address=12)
    d = tmp_path / "3-1.4"
    d.mkdir()
    (d / "busnum").write_text("3\n")
    (d / "devnum").write_text("12\n")
    (d / "manufacturer").write_text("ZiLOG, Inc.\n")
    (d / "product").write_text("USB Smart Cable\n")
    (d / "serial").write_text("101202-000F\n")

    def deny(_dev: object, _idx: int) -> str:
        raise usb.core.USBError("Access denied", errno=errno.EACCES)

    with patch("zilog_smartcable.transport.usb.util.get_string", side_effect=deny):
        enum = SmartCableEnumerator(
            find_devices_fn=lambda **_kw: [dev],
            sysfs_root=tmp_path,
        )
        cables = enum.list_cables()
        assert len(cables) == 1
        assert cables[0].serial_number == "101202-000F"
        assert cables[0].access_error is not None
        assert "99-zilog-smartcable.rules" in cables[0].access_error


def test_pyusb_transport_reassembles_multipacket_response() -> None:
    """read_frame must accumulate multiple 512-byte bulk IN packets until total_len."""
    body = b"000000" + (b"AB" * 300)  # 606 ASCII chars -> 609 B total (>512 B)
    full_frame = len(body + b"\x00\x00\x00").to_bytes(3, "little") + body
    chunks = [full_frame[:512], full_frame[512:]]

    class FakeOpenedDevice:
        def read(self, ep: int, size: int, timeout: int = 2000) -> bytes:
            assert ep == EP_BULK_IN
            return chunks.pop(0)

    tx = PyUsbCableTransport()
    tx._device = FakeOpenedDevice()  # noqa: SLF001 - intentional white-box transport test
    received = tx.read_frame()
    assert received == full_frame
    assert len(received) == 609
