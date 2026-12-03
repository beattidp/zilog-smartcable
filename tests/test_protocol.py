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
