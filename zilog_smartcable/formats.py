"""Executable image loaders for ``eZ80 binutils`` outputs (raw ``.bin`` and Intel ``.hex``).

Supports:
    - Raw flat binary images (``.bin``) with an explicit 24-bit base load address.
    - Intel HEX (``.hex`` / ``.ihx``) including:
        - Record ``00``: Data
        - Record ``01``: End of File
        - Record ``02``: Extended Segment Address (bits [19:4])
        - Record ``03``: Start Segment Address
        - Record ``04``: Extended Linear Address (bits [31:16], standard for 24-bit eZ80)
        - Record ``05``: Start Linear Address (32-bit entry point)
    - Checksum verification on every Intel HEX line and automatic coalescing of
      contiguous data records into minimal ``MemorySegment`` blocks for fast ZDI writes.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Optional


@dataclass(frozen=True)
class MemorySegment:
    """One contiguous block of bytes targeted at a 24-bit eZ80 memory address."""

    address: int
    data: bytes

    @property
    def end_address(self) -> int:
        """Exclusive end address ``address + len(data)``."""
        return self.address + len(self.data)


@dataclass(frozen=True)
class LoadedImage:
    """Collection of contiguous ``MemorySegment`` blocks plus optional entry PC."""

    segments: tuple[MemorySegment, ...]
    entry_point: Optional[int] = None

    @property
    def total_bytes(self) -> int:
        """Total byte count across all segments."""
        return sum(len(seg.data) for seg in self.segments)


def _coalesce_segments(raw_segments: list[tuple[int, bytes]]) -> tuple[MemorySegment, ...]:
    """Sort by address and merge adjacent non-overlapping segments."""
    if not raw_segments:
        return ()
    ordered = sorted(raw_segments, key=lambda item: item[0])
    merged: list[tuple[int, bytearray]] = []
    for addr, payload in ordered:
        if not payload:
            continue
        if merged and merged[-1][0] + len(merged[-1][1]) == addr:
            merged[-1][1].extend(payload)
        else:
            merged.append((addr, bytearray(payload)))
    return tuple(MemorySegment(address=a, data=bytes(buf)) for a, buf in merged)


def load_binary(path: Path | str, base_address: int) -> LoadedImage:
    """Load a raw flat binary file at ``base_address``."""
    if base_address < 0 or base_address > 0xFFFFFF:
        raise ValueError(f"Base address 0x{base_address:X} out of 24-bit range.")
    data = Path(path).read_bytes()
    segments = (MemorySegment(address=base_address, data=data),) if data else ()
    return LoadedImage(segments=segments, entry_point=None)


def parse_intel_hex(text: str) -> LoadedImage:
    """Parse Intel HEX text into coalesced 24-bit ``MemorySegment`` blocks."""
    upper_linear: int = 0
    upper_segment: int = 0
    entry_point: Optional[int] = None
    raw_segments: list[tuple[int, bytes]] = []
    saw_eof = False

    for line_no, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.strip()
        if not line:
            continue
        if not line.startswith(":"):
            raise ValueError(f"Intel HEX line {line_no}: missing leading ':'.")

        hex_part = line[1:]
        if len(hex_part) < 10 or len(hex_part) % 2 != 0:
            raise ValueError(f"Intel HEX line {line_no}: invalid record length.")
        try:
            record = bytes.fromhex(hex_part)
        except ValueError as exc:
            raise ValueError(f"Intel HEX line {line_no}: invalid hex: {exc}") from exc

        byte_count = record[0]
        if len(record) != byte_count + 5:
            raise ValueError(
                f"Intel HEX line {line_no}: byte count {byte_count} does not match "
                f"record length {len(record)}."
            )

        # Intel HEX checksum: sum of all bytes (including checksum) == 0 (mod 256).
        if (sum(record) & 0xFF) != 0:
            raise ValueError(f"Intel HEX line {line_no}: checksum mismatch.")

        offset = (record[1] << 8) | record[2]
        rec_type = record[3]
        payload = record[4 : 4 + byte_count]

        if rec_type == 0x00:  # Data record
            abs_addr = upper_linear + upper_segment + offset
            if abs_addr > 0xFFFFFF:
                raise ValueError(
                    f"Intel HEX line {line_no}: address 0x{abs_addr:X} exceeds 24-bit eZ80 range."
                )
            raw_segments.append((abs_addr, payload))
        elif rec_type == 0x01:  # End of File
            saw_eof = True
            break
        elif rec_type == 0x02:  # Extended Segment Address
            if byte_count != 2:
                raise ValueError(f"Intel HEX line {line_no}: type 02 requires 2 bytes.")
            upper_segment = ((payload[0] << 8) | payload[1]) << 4
            upper_linear = 0
        elif rec_type == 0x03:  # Start Segment Address
            if byte_count == 4:
                cs = (payload[0] << 8) | payload[1]
                ip = (payload[2] << 8) | payload[3]
                entry_point = ((cs << 4) + ip) & 0xFFFFFF
        elif rec_type == 0x04:  # Extended Linear Address (bits [31:16])
            if byte_count != 2:
                raise ValueError(f"Intel HEX line {line_no}: type 04 requires 2 bytes.")
            upper_linear = ((payload[0] << 8) | payload[1]) << 16
            upper_segment = 0
        elif rec_type == 0x05:  # Start Linear Address (32-bit entry point)
            if byte_count == 4:
                entry_point = int.from_bytes(payload, "big") & 0xFFFFFF
        else:
            raise ValueError(
                f"Intel HEX line {line_no}: unsupported record type 0x{rec_type:02X}."
            )

    if not saw_eof:
        raise ValueError("Intel HEX image missing End-Of-File (:00000001FF) record.")

    return LoadedImage(
        segments=_coalesce_segments(raw_segments),
        entry_point=entry_point,
    )


def load_intel_hex(path: Path | str) -> LoadedImage:
    """Load and parse an Intel HEX file from disk."""
    return parse_intel_hex(Path(path).read_text(encoding="ascii"))


def load_image(path: Path | str, base_address: Optional[int] = None) -> LoadedImage:
    """Load either an Intel HEX (``.hex``/``.ihx``) or raw binary (``.bin``) image.

    If ``path`` has suffix ``.hex`` or ``.ihx``, it is parsed as Intel HEX
    (``base_address`` is optional and ignored for HEX). Otherwise it is loaded
    as a raw binary image and ``base_address`` must be supplied.
    """
    p = Path(path)
    if p.suffix.lower() in (".hex", ".ihx", ".ihex"):
        return load_intel_hex(p)
    if base_address is None:
        raise ValueError(
            f"Raw binary image '{p.name}' requires an explicit --base address."
        )
    return load_binary(p, base_address)
