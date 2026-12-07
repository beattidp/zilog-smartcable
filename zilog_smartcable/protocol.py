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


DEFAULT_FALLBACK_BUFFER_SIZE: int = 512


@dataclass(frozen=True)
class CableCapabilities:
    """Decoded response from the Smart Cable ``.#$`` query.

    Observed 7-byte payload on firmware v1.80: ``01 02 FF 20 00 20 00``:
        - ``raw_bytes[0:3]``: protocol/hardware capability flags
        - ``raw_bytes[3:5]``: big-endian TX (Host -> Cable) buffer size (``0x2000`` = 8192 B)
        - ``raw_bytes[5:7]``: big-endian RX (Cable -> Host) buffer size (``0x2000`` = 8192 B)
    """

    raw_hex: str
    raw_bytes: bytes
    tx_buffer_size: int = DEFAULT_FALLBACK_BUFFER_SIZE
    rx_buffer_size: int = DEFAULT_FALLBACK_BUFFER_SIZE

    @classmethod
    def from_bytes(cls, data: bytes) -> "CableCapabilities":
        """Parse ``.#$`` response bytes, falling back safely if shorter than 7 B."""
        tx_buf = DEFAULT_FALLBACK_BUFFER_SIZE
        rx_buf = DEFAULT_FALLBACK_BUFFER_SIZE
        if len(data) >= 7:
            parsed_tx = int.from_bytes(data[3:5], "big")
            parsed_rx = int.from_bytes(data[5:7], "big")
            if parsed_tx >= 128:
                tx_buf = parsed_tx
            if parsed_rx >= 128:
                rx_buf = parsed_rx
        return cls(
            raw_hex=data.hex().upper(),
            raw_bytes=data,
            tx_buffer_size=tx_buf,
            rx_buffer_size=rx_buf,
        )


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


def _parse_hex_byte(buf: bytes, pos: int, *, status_hex: str, raw_frame: bytes) -> int:
    """Decode two ASCII hexadecimal characters at ``buf[pos:pos+2]`` into a byte."""
    if pos + 2 > len(buf):
        raise CableProtocolError(
            f"Truncated hex byte at payload offset {pos}.",
            status_hex=status_hex,
            raw_response=raw_frame,
        )
    try:
        return int(buf[pos : pos + 2].decode("ascii"), 16)
    except (UnicodeDecodeError, ValueError) as exc:
        raise CableProtocolError(
            f"Invalid ASCII hex byte at payload offset {pos}: {buf[pos : pos + 2]!r}",
            status_hex=status_hex,
            raw_response=raw_frame,
        ) from exc


def decode_rle_hex_payload(
    payload: bytes,
    *,
    status_hex: str = STATUS_OK,
    raw_frame: bytes = b"",
) -> bytes:
    """Decode the Smart Cable's RLE-compressed ASCII-hex payload stream.

    Wire format (verified directly against firmware v1.80 on live hardware):
        - Standard byte: 2 ASCII hex chars (``'0'-'9'``, ``'A'-'F'``) -> 1 byte.
        - Short RLE (``0x01 <= b <= 0x0F``): repeat count = ``b`` (1..15),
          followed immediately by 2 ASCII hex chars for the repeated byte.
        - Extended RLE (``b >= 0x80``): ``n = b & 0x7F`` following bytes form a
          big-endian unsigned repeat count (e.g., ``0x81 0x40`` = 64,
          ``0x82 0x01 0x2C`` = 300), followed by 2 ASCII hex chars for the
          repeated byte.
    """
    out = bytearray()
    i = 0
    n = len(payload)
    while i < n:
        b = payload[i]
        if 0x01 <= b <= 0x1F:
            count = b
            val = _parse_hex_byte(
                payload, i + 1, status_hex=status_hex, raw_frame=raw_frame
            )
            out.extend(bytes([val]) * count)
            i += 3
        elif b >= 0x80:
            count_len = b & 0x7F
            if count_len == 0 or i + 1 + count_len > n:
                raise CableProtocolError(
                    f"Malformed extended RLE token 0x{b:02X} at payload offset {i}.",
                    status_hex=status_hex,
                    raw_response=raw_frame,
                )
            count = int.from_bytes(payload[i + 1 : i + 1 + count_len], "big")
            val = _parse_hex_byte(
                payload,
                i + 1 + count_len,
                status_hex=status_hex,
                raw_frame=raw_frame,
            )
            out.extend(bytes([val]) * count)
            i += 1 + count_len + 2
        else:
            val = _parse_hex_byte(
                payload, i, status_hex=status_hex, raw_frame=raw_frame
            )
            out.append(val)
            i += 2
    return bytes(out)


def decode_response_frame(frame: bytes) -> CableResponse:
    """Decode a length-prefixed IN frame from ``EP 0x81 IN``.

    Supports both plain ASCII-hex payloads and Smart Cable RLE-compressed
    ASCII-hex runs (short ``0x01..0x0F`` and extended ``0x81``/``0x82``).

    Raises:
        CableProtocolError: If the frame header length mismatches, the status
            prefix is non-ASCII or truncated, or payload decoding fails.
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

    status_raw = frame[FRAME_HEADER_LEN : FRAME_HEADER_LEN + STATUS_HEX_LEN]
    try:
        status_hex = status_raw.decode("ascii").upper()
    except UnicodeDecodeError as exc:
        raise CableProtocolError(
            f"Non-ASCII bytes in Smart Cable status prefix: {exc}",
            raw_response=frame,
        ) from exc

    payload_raw = frame[FRAME_HEADER_LEN + STATUS_HEX_LEN :]
    data = decode_rle_hex_payload(
        payload_raw, status_hex=status_hex, raw_frame=frame
    )
    return CableResponse(
        status_hex=status_hex,
        data_hex=data.hex().upper(),
        data=data,
    )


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
        """Execute ``.#$`` to query cable capability bytes and TX/RX buffer sizes."""
        resp = self.execute(".#$")
        return CableCapabilities.from_bytes(resp.data)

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
