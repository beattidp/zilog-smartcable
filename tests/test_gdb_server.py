"""Unit tests for ``zilog_smartcable.gdb_server`` (GDB RSP protocol handler)."""

from __future__ import annotations

from zilog_smartcable.gdb_server import (
    GdbRspHandler,
    encode_rsp_packet,
    rsp_checksum,
    unescape_rsp_binary,
)
from zilog_smartcable.protocol import SmartCableSession, encode_response_frame
from zilog_smartcable.targets.ez80_zdi import Ez80ZdiTarget
from zilog_smartcable.transport import MockCableTransport


def test_rsp_framing_checksum_and_binary_unescape() -> None:
    """Verify RSP packet framing and 0x7D binary escape decoding."""
    pkt = encode_rsp_packet("OK")
    assert pkt == b"$OK#9a"
    assert rsp_checksum(b"OK") == 0x9A
    assert unescape_rsp_binary(b"\x01\x7d\x03\x7d\x04\x02") == b"\x01\x23\x24\x02"


def test_gdb_handler_queries_regs_mem_and_breakpoints() -> None:
    """Verify ?, qSupported, g, m, M, X, Z1/z1 (4 slots + exhaustion), s, and monitor."""
    # Fake 27-byte read_registers response:
    # STAT=0x90 (ADL=1), A=0x12, F=0x34, MBASE=0x00, BC=0x030201, DE=0x060504,
    # HL=0x090807, IX=0x112233, IY=0x445566, SPL=0xC00000, PC=0x001000, SPS=0xFFFF
    regs_payload = (
        bytes([0x90, 0x12, 0x34, 0x00])
        + bytes([0x01, 0x02, 0x03])
        + bytes([0x04, 0x05, 0x06])
        + bytes([0x07, 0x08, 0x09])
        + bytes([0x33, 0x22, 0x11])
        + bytes([0x66, 0x55, 0x44])
        + bytes([0x00, 0x00, 0xC0])
        + bytes([0x00, 0x10, 0x00])
        + bytes([0xFF, 0xFF])
    )
    tx = MockCableTransport(
        responses=[
            encode_response_frame(regs_payload),  # g
            encode_response_frame(bytes.fromhex("00DEADBEEF")),  # m1000,4 (dummy + 4 B)
            encode_response_frame(b""),  # M1000,2:55AA
            encode_response_frame(b""),  # X1000,2:<bin>
            encode_response_frame(b""),  # Z1,1000,1 (slot 0)
            encode_response_frame(b""),  # Z1,1004,1 (slot 1)
            encode_response_frame(b""),  # Z1,1008,1 (slot 2)
            encode_response_frame(b""),  # Z1,100C,1 (slot 3)
            encode_response_frame(b""),  # z1,1004,1 (free slot 1)
            encode_response_frame(bytes.fromhex("011000")),  # s -> PC=0x001001
            encode_response_frame(bytes.fromhex("0600AA")),  # monitor id
            encode_response_frame(b""),  # D -> clear_all_breakpoints
        ]
    )
    with SmartCableSession(tx) as session:
        handler = GdbRspHandler(Ez80ZdiTarget(session))

        assert handler.handle_packet(b"?") == "S05"
        assert "hwbreak+" in handler.handle_packet(b"qSupported:multiprocess+")
        assert handler.handle_packet(b"QStartNoAckMode") == "OK"
        assert handler.no_ack_mode is True

        # g: AF(3412) BC(010203) DE(040506) HL(070809) SP(0000c0) PC(001000) IX(332211) IY(665544)
        g_reply = handler.handle_packet(b"g")
        assert g_reply == "34120102030405060708090000c0001000332211665544"

        assert handler.handle_packet(b"m1000,4") == "deadbeef"
        assert handler.handle_packet(b"M1000,2:55aa") == "OK"
        assert handler.handle_packet(b"X1000,2:\x7d\x03\x42") == "OK"

        # Hardware breakpoint slots 0..3 succeed; 5th slot returns E0E.
        assert handler.handle_packet(b"Z1,1000,1") == "OK"
        assert handler.handle_packet(b"Z1,1004,1") == "OK"
        assert handler.handle_packet(b"Z1,1008,1") == "OK"
        assert handler.handle_packet(b"Z1,100c,1") == "OK"
        assert handler.handle_packet(b"Z1,1010,1") == "E0E"
        assert handler.handle_packet(b"z1,1004,1") == "OK"

        # Single-step
        assert handler.handle_packet(b"s") == "S05"

        # Monitor `id`
        mon_hex = handler.handle_packet(b"qRcmd," + b"id".hex().encode("ascii"))
        assert "eZ80L92" in bytes.fromhex(mon_hex).decode("ascii")

        # Detach
        assert handler.handle_packet(b"D") == "OK"
        assert handler.should_detach is True


def test_gdb_handler_continue_and_ctrl_c_interrupt() -> None:
    """`c` resumes target and returns S02 when interrupted by Ctrl-C."""
    tx = MockCableTransport(
        responses=[
            encode_response_frame(b""),  # go()
            encode_response_frame(b""),  # halt() R10
            encode_response_frame(bytes.fromhex("80")),  # halt() read_status
        ]
    )
    with SmartCableSession(tx) as session:
        handler = GdbRspHandler(Ez80ZdiTarget(session))
        reply = handler.handle_packet(b"c", interrupt_check=lambda: True)
        assert reply == "S02"
