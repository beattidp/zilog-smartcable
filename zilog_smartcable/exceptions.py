"""Typed exception hierarchy for ``zilog_smartcable``.

Separating transport, protocol, and target errors lets CLI tools and caller
scripts distinguish host USB permission/connection issues from wire-protocol
framing errors and target CPU/ZDI faults.
"""

from __future__ import annotations


class SmartCableError(Exception):
    """Base exception for all Zilog USB Smart Cable errors."""


class CableNotFoundError(SmartCableError):
    """Raised when no matching Zilog USB Smart Cable (04e3:0001) is attached."""


class CableAccessError(SmartCableError):
    """Raised when opening the USB device node fails due to host permissions."""


class CableTransportError(SmartCableError):
    """Raised on low-level USB bulk I/O errors or timeouts."""


class CableProtocolError(SmartCableError):
    """Raised when a framed cable response is malformed or reports a non-zero status."""

    def __init__(
        self,
        message: str,
        *,
        status_hex: str | None = None,
        raw_response: bytes | None = None,
    ) -> None:
        super().__init__(message)
        self.status_hex = status_hex
        self.raw_response = raw_response


class TargetError(SmartCableError):
    """Raised when the connected target MCU (e.g. eZ80 ZDI) fails an operation."""
