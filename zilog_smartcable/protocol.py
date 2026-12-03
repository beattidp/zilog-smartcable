"""Smart Cable wire framing and embedded script session layer.

Wire framing (verified from ``usbmon`` captures of ZDS II):
    Host -> Cable (``EP 0x02 OUT``):
        ``<uint24_le total_length><script_bytes>\x00``
        where ``total_length == 3 + len(script_bytes) + 1``.
    Cable -> Host (``EP 0x81 IN``):
        ``<uint24_le total_length><6 ASCII hex status><ASCII hex payload>``
        where status ``"000000"`` indicates success and ``payload`` contains
        the hex-encoded bytes flushed from the cable's ``[]`` output buffer by
        the ``$`` operator.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from zilog_smartcable.exceptions import CableProtocolError
from zilog_smartcable.transport import (
    DEFAULT_TIMEOUT_MS,
    FRAME_HEADER_LEN,
    CableTransport,
)

STATUS_HEX_LEN: int = 6
STATUS_OK: str = "000000"


@dataclass(frozen=True)
class CableCapabilities:
    """Decoded response from the Smart Cable ``.#$`` query."""

    raw_hex: str
    raw_bytes: bytes


@dataclass(frozen=True)
class CableResponse:
    """Parsed response from one Smart Cable script execution."""

    status_hex: str
    data_hex: str
    data: bytes

    @property
    def ok(self) -> bool:
        """Return ``True`` if the cable reported ``000000`` status."""
        return self.status_hex == STATUS_OK


def encode_script_frame(script: str | bytes) -> bytes:
    """Encode an ASCII/mixed Smart Cable script into a length-prefixed OUT frame.

    Args:
        script: Command script string (ASCII) or raw bytes (for scripts embedding
            inline binary literals such as ``.[]=4:<4 raw bytes>``). A trailing
            NUL terminator (``0x00``) is appended automatically if not present.

    Returns:
        Framed packet ready for ``EP 0x02 OUT``.
    """
    body = script.encode("ascii") if isinstance(script, str) else bytes(script)
    if not body.endswith(b"\x00"):
        body += b"\x00"
    total_len = FRAME_HEADER_LEN + len(body)
    if total_len > 0xFFFFFF:
        raise ValueError(f"Script frame too large ({total_len} B).")
    return total_len.to_bytes(FRAME_HEADER_LEN, "little") + body


def decode_response_frame(frame: bytes) -> CableResponse:
    """Decode a length-prefixed IN frame from ``EP 0x81 IN``.

    Raises:
        CableProtocolError: If the frame header length mismatches, the payload is
            too short to contain the 6-character status field, or hex decoding fails.
    """
    if len(frame) < FRAME_HEADER_LEN + STATUS_HEX_LEN:
        raise CableProtocolError(
            f"Response frame too short ({len(frame)} B).",
            raw_response=frame,
        )

    declared_len = int.from_bytes(frame[:FRAME_HEADER_LEN], "little")
    if declared_len != len(frame):
        raise CableProtocolError(
            f"Response length mismatch: header declares {declared_len} B, "
            f"received {len(frame)} B.",
            raw_response=frame,
        )

    try:
        ascii_body = frame[FRAME_HEADER_LEN:].decode("ascii")
    except UnicodeDecodeError as exc:
        raise CableProtocolError(
            f"Non-ASCII bytes in Smart Cable response: {exc}",
            raw_response=frame,
        ) from exc

    status_hex = ascii_body[:STATUS_HEX_LEN].upper()
    data_hex = ascii_body[STATUS_HEX_LEN:].upper()

    if len(data_hex) % 2 != 0:
        raise CableProtocolError(
            f"Odd-length hex payload ({len(data_hex)} chars) in cable response.",
            status_hex=status_hex,
            raw_response=frame,
        )

    try:
        data = bytes.fromhex(data_hex) if data_hex else b""
    except ValueError as exc:
        raise CableProtocolError(
            f"Invalid hex payload in Smart Cable response: {exc}",
            status_hex=status_hex,
            raw_response=frame,
        ) from exc

    return CableResponse(status_hex=status_hex, data_hex=data_hex, data=data)


def encode_response_frame(data: bytes = b"", status_hex: str = STATUS_OK) -> bytes:
    """Helper to build a valid framed IN response (used in tests and mocks)."""
    ascii_body = (status_hex.upper() + data.hex().upper()).encode("ascii")
    total_len = FRAME_HEADER_LEN + len(ascii_body)
    return total_len.to_bytes(FRAME_HEADER_LEN, "little") + ascii_body


class SmartCableSession:
    """High-level Smart Cable script session over a ``CableTransport``.

    Manages framing, status verification, and cable-internal register operations
    (``REA``, ``REC``, ``RED``, ``REE``, ``REF``, ``RF0``–``RFD``) independently
    of the target MCU architecture.
    """

    def __init__(
        self,
        transport: CableTransport,
        default_timeout_ms: int = DEFAULT_TIMEOUT_MS,
    ) -> None:
        self._transport = transport
        self._default_timeout_ms = default_timeout_ms

    @property
    def transport(self) -> CableTransport:
        """Return the underlying ``CableTransport`` instance."""
        return self._transport

    def open(self) -> None:
        """Open the underlying USB transport."""
        self._transport.open()

    def close(self) -> None:
        """Close the underlying USB transport."""
        self._transport.close()

    def __enter__(self) -> "SmartCableSession":
        self.open()
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()

    def execute(
        self,
        script: str | bytes,
        *,
        timeout_ms: Optional[int] = None,
        check_status: bool = True,
    ) -> CableResponse:
        """Send a Smart Cable script and return its parsed ``CableResponse``.

        Args:
            script: Smart Cable ASCII script (or raw bytes with inline binary).
            timeout_ms: Optional USB timeout override in milliseconds.
            check_status: If ``True`` (default), raise ``CableProtocolError``
                when the returned 6-hex-digit status is not ``"000000"``.
        """
        effective_timeout = (
            self._default_timeout_ms if timeout_ms is None else timeout_ms
        )
        out_frame = encode_script_frame(script)
        self._transport.write_frame(out_frame, timeout_ms=effective_timeout)
        in_frame = self._transport.read_frame(timeout_ms=effective_timeout)
        response = decode_response_frame(in_frame)
        if check_status and not response.ok:
            raise CableProtocolError(
                f"Smart Cable returned non-zero status {response.status_hex} "
                f"(payload={response.data_hex!r}).",
                status_hex=response.status_hex,
                raw_response=in_frame,
            )
        return response

    def query_capabilities(self) -> CableCapabilities:
        """Execute ``.#$`` to query cable capability bytes."""
        resp = self.execute(".#$")
        return CableCapabilities(raw_hex=resp.data_hex, raw_bytes=resp.data)

    def read_firmware_version(self) -> tuple[int, int]:
        """Read cable firmware version from ``REF`` (major) and ``REE`` (minor BCD).

        Verified on rev 1.80 hardware: ``.[]=REF[]=REE$`` returns ``01 80``.
        """
        resp = self.execute(".[]=REF[]=REE$")
        if len(resp.data) != 2:
            raise CableProtocolError(
                f"Expected 2 firmware version bytes from REF/REE, got {len(resp.data)}."
            )
        return resp.data[0], resp.data[1]

    def read_cable_status(self) -> int:
        """Read the cable/interface status byte from internal register ``REC``."""
        resp = self.execute(".[]=REC$")
        if len(resp.data) != 1:
            raise CableProtocolError(
                f"Expected 1 status byte from REC, got {len(resp.data)}."
            )
        return resp.data[0]

    def configure_zdi_timing(self, timing_hex: str = "00000064") -> None:
        """Initialize eZ80 ZDI mode (``RED=01``) and cable timing register ``REA``.

        Matches ZDS II capture ``02_zds_connect.pcap`` packet #09:
        ``RED=01RFA=00.[]="00000064"REA=[0:4]``.
        """
        if len(timing_hex) != 8:
            raise ValueError("timing_hex must be exactly 8 hex characters (4 bytes).")
        self.execute(f'RED=01RFA=00.[]="{timing_hex.upper()}"REA=[0:4]')
