"""Unit tests for ``zilog_smartcable.protocol``."""

from __future__ import annotations

import pytest

from zilog_smartcable.exceptions import CableProtocolError
from zilog_smartcable.protocol import (
    SmartCableSession,
    decode_response_frame,
    encode_response_frame,
    encode_script_frame,
)
from zilog_smartcable.transport import MockCableTransport


def test_encode_script_frame_matches_captured_wire_bytes() -> None:
    """Encoded `.#$` frame must match packet #08 of 02_zds_connect.pcap exactly."""
    frame = encode_script_frame(".#$")
    assert frame == bytes.fromhex("07 00 00 2e 23 24 00")


def test_decode_response_frame_matches_captured_capabilities() -> None:
    """Decoded `.#$` response must match packet #07 of 02_zds_connect.pcap."""
    raw = bytes.fromhex("17 00 00") + b"0000000102FF20002000"
    resp = decode_response_frame(raw)
    assert resp.ok
    assert resp.status_hex == "000000"
    assert resp.data_hex == "0102FF20002000"
    assert resp.data == bytes.fromhex("0102FF20002000")


def test_session_raises_on_nonzero_status() -> None:
    """Non-zero 6-hex status codes must raise CableProtocolError."""
    tx = MockCableTransport(responses=[encode_response_frame(b"", status_hex="000001")])
    with SmartCableSession(tx) as session:
        with pytest.raises(CableProtocolError) as exc_info:
            session.execute(".[]=R03$")
        assert exc_info.value.status_hex == "000001"


def test_session_firmware_version_and_status() -> None:
    """read_firmware_version and read_cable_status decode exact captured responses."""
    tx = MockCableTransport(
        responses=[
            encode_response_frame(bytes.fromhex("0180")),
            encode_response_frame(bytes.fromhex("20")),
        ]
    )
    with SmartCableSession(tx) as session:
        assert session.read_firmware_version() == (0x01, 0x80)
        assert session.read_cable_status() == 0x20
        assert tx.sent_frames[0] == encode_script_frame(".[]=REF[]=REE$")
        assert tx.sent_frames[1] == encode_script_frame(".[]=REC$")


def test_decode_response_frame_handles_short_and_extended_rle() -> None:
    """Regression test for live Smart Cable RLE tokens (0x01..0x0F, 0x81, 0x82)."""
    # Exact live response from `regs`: 15 repeated 0x55 bytes encoded as \x0f55
    regs_raw = b"$\x00\x0000000080005500\x0f550000C0000000FFFF"
    regs_resp = decode_response_frame(regs_raw)
    assert regs_resp.ok
    assert len(regs_resp.data) == 27
    assert regs_resp.data[4:19] == b"\x55" * 15

    # Exact live response from `read 0x000000 32`: 29 repeated 0xC9 encoded as \x81\x1dC9
    mem32_body = b"000000000001\x81\x1dC9"
    mem32_raw = (3 + len(mem32_body)).to_bytes(3, "little") + mem32_body
    mem32_resp = decode_response_frame(mem32_raw)
    assert mem32_resp.data == b"\x00\x00\x01" + (b"\xC9" * 29)

    # Exact live response for 300 (0x012C) repeated 0xAA encoded as \x82\x01\x2cAA
    rle300_body = b"000000\x82\x01,AA"
    rle300_raw = (3 + len(rle300_body)).to_bytes(3, "little") + rle300_body
    rle300_resp = decode_response_frame(rle300_raw)
    assert rle300_resp.data == b"\xAA" * 300


def test_cable_capabilities_parses_tx_rx_buffers_with_fallback() -> None:
    """CableCapabilities parses big-endian TX/RX buffer sizes from `.#$` bytes 3..6."""
    tx = MockCableTransport(
        responses=[
            encode_response_frame(bytes.fromhex("0102FF20002000")),  # 8192 / 8192
            encode_response_frame(bytes.fromhex("0102FF04000200")),  # 1024 / 512
            encode_response_frame(bytes.fromhex("0102")),  # short -> 512 fallback
        ]
    )
    with SmartCableSession(tx) as session:
        c1 = session.query_capabilities()
        assert (c1.tx_buffer_size, c1.rx_buffer_size) == (8192, 8192)
        c2 = session.query_capabilities()
        assert (c2.tx_buffer_size, c2.rx_buffer_size) == (1024, 512)
        c3 = session.query_capabilities()
        assert (c3.tx_buffer_size, c3.rx_buffer_size) == (512, 512)
