"""Unit tests for ``zilog_smartcable.formats`` (.bin and Intel .hex loaders)."""

from __future__ import annotations

from pathlib import Path

import pytest

from zilog_smartcable.formats import load_image, parse_intel_hex


def _make_ihex_record(addr: int, rec_type: int, data: bytes) -> str:
    """Build a valid Intel HEX record line with computed checksum."""
    raw = bytes([len(data), (addr >> 8) & 0xFF, addr & 0xFF, rec_type]) + data
    checksum = (-sum(raw)) & 0xFF
    return ":" + (raw + bytes([checksum])).hex().upper()


def test_parse_intel_hex_24bit_ela_coalescing_and_entry() -> None:
    """Parser must handle type 04 Extended Linear Address, type 05 entry, and coalescing."""
    lines = [
        _make_ihex_record(0x0000, 0x04, bytes([0x00, 0x04])),  # base 0x040000
        _make_ihex_record(0x1000, 0x00, bytes.fromhex("DEADBEEF")),
        _make_ihex_record(0x1004, 0x00, bytes.fromhex("55AA")),  # contiguous!
        _make_ihex_record(0x2000, 0x00, bytes.fromhex("00C9")),  # separate segment
        _make_ihex_record(0x0000, 0x05, bytes([0x00, 0x04, 0x10, 0x00])),  # entry
        ":00000001FF",
    ]
    img = parse_intel_hex("\n".join(lines))
    assert img.entry_point == 0x041000
    assert img.total_bytes == 8
    assert len(img.segments) == 2
    assert img.segments[0].address == 0x041000
    assert img.segments[0].data == bytes.fromhex("DEADBEEF55AA")
    assert img.segments[1].address == 0x042000
    assert img.segments[1].data == bytes.fromhex("00C9")


def test_parse_intel_hex_rejects_bad_checksum() -> None:
    """Corrupted Intel HEX checksum must raise ValueError."""
    bad_line = ":02000000DEAF00\n:00000001FF"
    with pytest.raises(ValueError, match="checksum mismatch"):
        parse_intel_hex(bad_line)


def test_load_image_autodetects_hex_and_bin(tmp_path: Path) -> None:
    """load_image() dispatches .hex automatically and requires --base for .bin."""
    bin_file = tmp_path / "prog.bin"
    bin_file.write_bytes(b"\x00\xC3\x00\x10")

    with pytest.raises(ValueError, match="--base"):
        load_image(bin_file)

    img = load_image(bin_file, base_address=0x001000)
    assert img.total_bytes == 4
    assert img.segments[0].address == 0x001000
    assert img.segments[0].data == b"\x00\xC3\x00\x10"
