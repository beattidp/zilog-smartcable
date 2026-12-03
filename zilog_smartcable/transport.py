"""USB Smart Cable discovery and low-level bulk transport layer.

Hardware facts (verified via ``lsusb -v`` and Linux ``usbmon`` captures):
    - VID:PID ``0x04E3:0x0001`` (ZiLOG, Inc. USB Smart Cable, USB 2.0 High-Speed)
    - Interface 0: Vendor-Specific (Class ``0xFF``, SubClass ``0x01``, Protocol ``0x01``)
    - Bulk IN endpoint:  ``0x81`` (max packet size 512 B)
    - Bulk OUT endpoint: ``0x02`` (max packet size 512 B)
    - No proprietary EP0 vendor control transfers are used; all commands and
      responses flow over Bulk OUT/IN with a 3-byte little-endian length header.

Object-oriented design:
    - ``SmartCableEnumerator`` discovers attached cables and reads descriptors
      (with Linux ``sysfs`` string fallback when non-root access is blocked).
    - ``CableTransport`` defines the abstract framed I/O contract.
    - ``PyUsbCableTransport`` implements live ``libusb-1.0`` / ``pyusb`` I/O,
      automatically reassembling multi-packet (>512 B) bulk IN frames using the
      3-byte total-length prefix.
    - ``MockCableTransport`` provides a deterministic in-memory transport for
      unit and regression tests without physical hardware.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections import deque
from dataclasses import dataclass, field
import errno
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

import usb.core
import usb.util

from zilog_smartcable.exceptions import (
    CableAccessError,
    CableNotFoundError,
    CableTransportError,
)

# USB identifiers and endpoint constants for the Zilog USB Smart Cable.
ZILOG_VID: int = 0x04E3
SMART_CABLE_PID: int = 0x0001
DEFAULT_INTERFACE: int = 0
EP_BULK_IN: int = 0x81
EP_BULK_OUT: int = 0x02
MAX_PACKET_SIZE: int = 512
FRAME_HEADER_LEN: int = 3
DEFAULT_TIMEOUT_MS: int = 2000

USB_SPEED_NAMES: dict[int, str] = {
    0: "Unknown",
    1: "Low-Speed (1.5 Mbps)",
    2: "Full-Speed (12 Mbps)",
    3: "High-Speed (480 Mbps)",
    4: "SuperSpeed (5 Gbps)",
    5: "SuperSpeed+ (10 Gbps)",
}

ENDPOINT_TYPE_NAMES: dict[int, str] = {
    usb.util.ENDPOINT_TYPE_CTRL: "Control",
    usb.util.ENDPOINT_TYPE_ISO: "Isochronous",
    usb.util.ENDPOINT_TYPE_BULK: "Bulk",
    usb.util.ENDPOINT_TYPE_INTR: "Interrupt",
}

RECOMMENDED_UDEV_RULE: str = (
    'SUBSYSTEM=="usb", ATTR{idVendor}=="04e3", ATTR{idProduct}=="0001", '
    'MODE="0660", GROUP="plugdev", TAG+="uaccess"'
)


@dataclass(frozen=True)
class EndpointInfo:
    """Descriptor summary for one USB endpoint on Interface 0."""

    address: int
    transfer_type: str
    direction: str
    max_packet_size: int
    interval: int

    def format_short(self) -> str:
        """Format a concise one-line description of this endpoint."""
        return (
            f"0x{self.address:02x} ({self.transfer_type} {self.direction}, "
            f"max {self.max_packet_size} B)"
        )


@dataclass(frozen=True)
class SmartCableInfo:
    """Metadata snapshot for one attached Zilog USB Smart Cable."""

    bus: int
    address: int
    vid: int
    pid: int
    bcd_device: int
    speed: str
    manufacturer: Optional[str] = None
    product: Optional[str] = None
    serial_number: Optional[str] = None
    interface_class: Optional[int] = None
    interface_subclass: Optional[int] = None
    interface_protocol: Optional[int] = None
    endpoints: tuple[EndpointInfo, ...] = field(default_factory=tuple)
    access_error: Optional[str] = None

    @property
    def bcd_device_str(self) -> str:
        """Format ``bcd_device`` (e.g. ``0x0180``) as ``'1.80'``."""
        major = (self.bcd_device >> 8) & 0xFF
        minor = self.bcd_device & 0xFF
        return f"{major:x}.{minor:02x}"

    def format_report(self) -> str:
        """Render a human-readable multi-line descriptor report."""
        lines = [
            f"Zilog USB Smart Cable  Bus {self.bus:03d} Device {self.address:03d}  "
            f"({self.vid:04x}:{self.pid:04x}, rev {self.bcd_device_str})",
            f"  Manufacturer : {self.manufacturer or '<unavailable>'}",
            f"  Product      : {self.product or '<unavailable>'}",
            f"  Serial       : {self.serial_number or '<unavailable>'}",
            f"  Link Speed   : {self.speed}",
        ]
        if self.interface_class is not None:
            lines.append(
                f"  Interface 0  : Class 0x{self.interface_class:02x} / "
                f"SubClass 0x{self.interface_subclass or 0:02x} / "
                f"Protocol 0x{self.interface_protocol or 0:02x}"
            )
        if self.endpoints:
            ep_str = ", ".join(ep.format_short() for ep in self.endpoints)
            lines.append(f"  Endpoints    : {ep_str}")
        if self.access_error:
            lines.append(f"  Access Note  : {self.access_error}")
            lines.append(f"  udev Rule    : {RECOMMENDED_UDEV_RULE}")
        return "\n".join(lines)


class SmartCableEnumerator:
    """Discovers and inspects attached Zilog USB Smart Cables (``04e3:0001``)."""

    def __init__(
        self,
        vid: int = ZILOG_VID,
        pid: int = SMART_CABLE_PID,
        find_devices_fn: Any = None,
        sysfs_root: Path = Path("/sys/bus/usb/devices"),
    ) -> None:
        self._vid = vid
        self._pid = pid
        self._find_devices = find_devices_fn or usb.core.find
        self._sysfs_root = sysfs_root

    def list_cables(
        self,
        serial: Optional[str] = None,
        bus: Optional[int] = None,
        address: Optional[int] = None,
    ) -> list[SmartCableInfo]:
        """Return ``SmartCableInfo`` entries for all matching attached cables."""
        raw_devices: Iterable[Any] = (
            self._find_devices(
                find_all=True,
                idVendor=self._vid,
                idProduct=self._pid,
            )
            or []
        )

        cables: list[SmartCableInfo] = []
        for dev in raw_devices:
            info = self._inspect_device(dev)
            if serial is not None and info.serial_number != serial:
                continue
            if bus is not None and info.bus != bus:
                continue
            if address is not None and info.address != address:
                continue
            cables.append(info)

        cables.sort(key=lambda item: (item.bus, item.address))
        return cables

    def find_raw_device(
        self,
        serial: Optional[str] = None,
        bus: Optional[int] = None,
        address: Optional[int] = None,
    ) -> Any:
        """Locate and return the raw ``pyusb`` device object for one cable.

        Raises:
            CableNotFoundError: If no cable matches the requested filter, or if
                multiple cables are attached and no selector was specified.
        """
        raw_devices = list(
            self._find_devices(
                find_all=True,
                idVendor=self._vid,
                idProduct=self._pid,
            )
            or []
        )
        matches: list[tuple[SmartCableInfo, Any]] = []
        for dev in raw_devices:
            info = self._inspect_device(dev)
            if serial is not None and info.serial_number != serial:
                continue
            if bus is not None and info.bus != bus:
                continue
            if address is not None and info.address != address:
                continue
            matches.append((info, dev))

        if not matches:
            raise CableNotFoundError(
                "No matching Zilog USB Smart Cable (04e3:0001) found "
                f"(serial={serial!r}, bus={bus!r}, address={address!r})."
            )
        if len(matches) > 1:
            serials = ", ".join(
                info.serial_number or f"bus {info.bus}:dev {info.address}"
                for info, _ in matches
            )
            raise CableNotFoundError(
                f"Multiple Zilog USB Smart Cables detected ({serials}). "
                "Specify --serial (or --bus/--address) to select one."
            )
        return matches[0][1]

    def _inspect_device(self, dev: Any) -> SmartCableInfo:
        """Inspect descriptors/endpoints with Linux ``sysfs`` string fallback."""
        bus_num = int(getattr(dev, "bus", 0) or 0)
        dev_addr = int(getattr(dev, "address", 0) or 0)
        speed_code = int(getattr(dev, "speed", 0) or 0)
        speed_label = USB_SPEED_NAMES.get(speed_code, f"Code {speed_code}")

        access_error: Optional[str] = None
        manufacturer = self._read_usb_string(dev, getattr(dev, "iManufacturer", 0))
        product = self._read_usb_string(dev, getattr(dev, "iProduct", 0))
        serial = self._read_usb_string(dev, getattr(dev, "iSerialNumber", 0))

        if manufacturer is None and product is None and serial is None:
            access_error = self._probe_access_error(dev)

        if manufacturer is None or product is None or serial is None:
            sysfs_strings = self._read_sysfs_strings(bus_num, dev_addr)
            manufacturer = manufacturer or sysfs_strings.get("manufacturer")
            product = product or sysfs_strings.get("product")
            serial = serial or sysfs_strings.get("serial")

        iface_class, iface_subclass, iface_protocol, endpoints = (
            self._extract_interface_and_endpoints(dev)
        )

        return SmartCableInfo(
            bus=bus_num,
            address=dev_addr,
            vid=int(dev.idVendor),
            pid=int(dev.idProduct),
            bcd_device=int(getattr(dev, "bcdDevice", 0)),
            speed=speed_label,
            manufacturer=manufacturer,
            product=product,
            serial_number=serial,
            interface_class=iface_class,
            interface_subclass=iface_subclass,
            interface_protocol=iface_protocol,
            endpoints=tuple(endpoints),
            access_error=access_error,
        )

    @staticmethod
    def _read_usb_string(dev: Any, index: int) -> Optional[str]:
        if not index:
            return None
        try:
            value = usb.util.get_string(dev, index)
            return value.strip() if isinstance(value, str) else None
        except (usb.core.USBError, ValueError, NotImplementedError):
            return None

    @staticmethod
    def _probe_access_error(dev: Any) -> Optional[str]:
        idx = getattr(dev, "iSerialNumber", 0) or getattr(dev, "iProduct", 0)
        if not idx:
            return None
        try:
            usb.util.get_string(dev, idx)
            return None
        except usb.core.USBError as exc:
            if exc.errno == errno.EACCES:
                return (
                    "Permission denied opening USB device node (install "
                    "udev/70-zilog-smartcable.rules for non-root access)."
                )
            return f"USB access error: {exc}"
        except (ValueError, NotImplementedError) as exc:
            return f"USB descriptor access error (likely missing udev rule): {exc}"

    @staticmethod
    def _extract_interface_and_endpoints(
        dev: Any,
    ) -> tuple[Optional[int], Optional[int], Optional[int], list[EndpointInfo]]:
        try:
            cfg = dev.get_active_configuration()
        except (usb.core.USBError, NotImplementedError):
            try:
                cfg = dev[0]
            except Exception:
                return None, None, None, []

        try:
            iface = cfg[(DEFAULT_INTERFACE, 0)]
        except Exception:
            return None, None, None, []

        endpoints: list[EndpointInfo] = []
        for ep in iface:
            addr = int(ep.bEndpointAddress)
            ep_type_code = usb.util.endpoint_type(ep.bmAttributes)
            direction = (
                "IN"
                if usb.util.endpoint_direction(addr) == usb.util.ENDPOINT_IN
                else "OUT"
            )
            endpoints.append(
                EndpointInfo(
                    address=addr,
                    transfer_type=ENDPOINT_TYPE_NAMES.get(
                        ep_type_code, f"Type {ep_type_code}"
                    ),
                    direction=direction,
                    max_packet_size=int(ep.wMaxPacketSize),
                    interval=int(ep.bInterval),
                )
            )
        return (
            int(iface.bInterfaceClass),
            int(iface.bInterfaceSubClass),
            int(iface.bInterfaceProtocol),
            endpoints,
        )

    def _read_sysfs_strings(self, bus: int, address: int) -> dict[str, str]:
        """Read world-readable cached USB string attributes from Linux ``sysfs``."""
        result: dict[str, str] = {}
        if not self._sysfs_root.exists():
            return result

        for dev_dir in self._sysfs_root.iterdir():
            bus_file = dev_dir / "busnum"
            dev_file = dev_dir / "devnum"
            if not (bus_file.is_file() and dev_file.is_file()):
                continue
            try:
                if (
                    int(bus_file.read_text().strip()) == bus
                    and int(dev_file.read_text().strip()) == address
                ):
                    for attr in ("manufacturer", "product", "serial"):
                        attr_file = dev_dir / attr
                        if attr_file.is_file():
                            result[attr] = attr_file.read_text().strip()
                    break
            except (OSError, ValueError):
                continue
        return result


class CableTransport(ABC):
    """Abstract transport interface for sending/receiving framed Smart Cable packets."""

    @abstractmethod
    def open(self) -> None:
        """Open and claim the underlying cable interface."""

    @abstractmethod
    def close(self) -> None:
        """Release the underlying cable interface."""

    @abstractmethod
    def write_frame(self, frame: bytes, timeout_ms: int = DEFAULT_TIMEOUT_MS) -> None:
        """Transmit one complete length-prefixed frame over ``EP 0x02 OUT``."""

    @abstractmethod
    def read_frame(self, timeout_ms: int = DEFAULT_TIMEOUT_MS) -> bytes:
        """Receive one complete length-prefixed frame from ``EP 0x81 IN``."""

    def __enter__(self) -> "CableTransport":
        self.open()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()


class PyUsbCableTransport(CableTransport):
    """Live ``libusb-1.0`` / ``pyusb`` bulk transport for ``04e3:0001``."""

    def __init__(
        self,
        serial: Optional[str] = None,
        bus: Optional[int] = None,
        address: Optional[int] = None,
        enumerator: Optional[SmartCableEnumerator] = None,
    ) -> None:
        self._serial = serial
        self._bus = bus
        self._address = address
        self._enumerator = enumerator or SmartCableEnumerator()
        self._device: Any = None
        self._claimed: bool = False

    def open(self) -> None:
        """Locate the cable, ensure configuration 1 is active, and claim Interface 0."""
        if self._device is not None:
            return

        dev = self._enumerator.find_raw_device(
            serial=self._serial,
            bus=self._bus,
            address=self._address,
        )
        try:
            try:
                if dev.is_kernel_driver_active(DEFAULT_INTERFACE):
                    dev.detach_kernel_driver(DEFAULT_INTERFACE)
            except (NotImplementedError, usb.core.USBError):
                # Some platforms/backends do not implement kernel-driver checks.
                pass

            # Only call set_configuration if no active configuration is set yet;
            # calling set_configuration unnecessarily can reset endpoint toggles.
            try:
                cfg = dev.get_active_configuration()
            except usb.core.USBError:
                cfg = None
            if cfg is None or int(cfg.bConfigurationValue) != 1:
                dev.set_configuration(1)

            usb.util.claim_interface(dev, DEFAULT_INTERFACE)
        except usb.core.USBError as exc:
            if exc.errno == errno.EACCES:
                raise CableAccessError(
                    "Permission denied opening Zilog USB Smart Cable. "
                    "Install udev/70-zilog-smartcable.rules and reload udev."
                ) from exc
            raise CableTransportError(f"Failed to open USB Smart Cable: {exc}") from exc

        self._device = dev
        self._claimed = True

    def close(self) -> None:
        """Release Interface 0 and dispose of libusb handles."""
        if self._device is None:
            return
        try:
            if self._claimed:
                usb.util.release_interface(self._device, DEFAULT_INTERFACE)
        except usb.core.USBError:
            pass
        finally:
            usb.util.dispose_resources(self._device)
            self._device = None
            self._claimed = False

    def write_frame(self, frame: bytes, timeout_ms: int = DEFAULT_TIMEOUT_MS) -> None:
        """Write ``frame`` to Bulk OUT endpoint ``0x02``."""
        if self._device is None:
            raise CableTransportError("Transport is not open.")
        try:
            written = self._device.write(EP_BULK_OUT, frame, timeout=timeout_ms)
        except usb.core.USBError as exc:
            raise CableTransportError(
                f"USB bulk write failed on EP 0x{EP_BULK_OUT:02x}: {exc}"
            ) from exc
        if written != len(frame):
            raise CableTransportError(
                f"Short USB bulk write: expected {len(frame)} B, wrote {written} B."
            )

    def read_frame(self, timeout_ms: int = DEFAULT_TIMEOUT_MS) -> bytes:
        """Read one complete 3-byte-length-prefixed frame from Bulk IN ``0x81``.

        Engineering rationale:
            USB 2.0 High-Speed bulk packets are capped at 512 bytes, whereas a
            single Smart Cable memory read response can exceed 512 bytes (e.g.,
            the 611-byte response observed in ``02_zds_connect.pcap``). We read
            the first chunk, inspect the 24-bit little-endian total length in
            bytes ``0..2``, and continue reading until the entire frame arrives.
        """
        if self._device is None:
            raise CableTransportError("Transport is not open.")
        try:
            first = bytes(
                self._device.read(EP_BULK_IN, MAX_PACKET_SIZE, timeout=timeout_ms)
            )
        except usb.core.USBError as exc:
            raise CableTransportError(
                f"USB bulk read failed on EP 0x{EP_BULK_IN:02x}: {exc}"
            ) from exc

        if len(first) < FRAME_HEADER_LEN:
            raise CableTransportError(
                f"Truncated Smart Cable frame header ({len(first)} B)."
            )

        expected_len = int.from_bytes(first[:FRAME_HEADER_LEN], "little")
        buf = bytearray(first)
        while len(buf) < expected_len:
            remaining = expected_len - len(buf)
            read_size = max(MAX_PACKET_SIZE, remaining)
            try:
                chunk = bytes(
                    self._device.read(EP_BULK_IN, read_size, timeout=timeout_ms)
                )
            except usb.core.USBError as exc:
                raise CableTransportError(
                    f"USB bulk continuation read failed ({len(buf)}/{expected_len} B): {exc}"
                ) from exc
            if not chunk:
                break
            buf.extend(chunk)

        return bytes(buf[:expected_len])


class MockCableTransport(CableTransport):
    """Deterministic in-memory transport for unit and regression testing."""

    def __init__(
        self,
        responses: Optional[Iterable[bytes]] = None,
        handler: Optional[Callable[[bytes], bytes]] = None,
    ) -> None:
        self.is_open: bool = False
        self.sent_frames: list[bytes] = []
        self._responses: deque[bytes] = deque(responses or [])
        self._handler = handler

    def open(self) -> None:
        self.is_open = True

    def close(self) -> None:
        self.is_open = False

    def write_frame(self, frame: bytes, timeout_ms: int = DEFAULT_TIMEOUT_MS) -> None:
        if not self.is_open:
            raise CableTransportError("Mock transport is not open.")
        self.sent_frames.append(frame)
        if self._handler is not None:
            self._responses.append(self._handler(frame))

    def read_frame(self, timeout_ms: int = DEFAULT_TIMEOUT_MS) -> bytes:
        if not self.is_open:
            raise CableTransportError("Mock transport is not open.")
        if not self._responses:
            raise CableTransportError("Mock transport has no queued response.")
        return self._responses.popleft()
