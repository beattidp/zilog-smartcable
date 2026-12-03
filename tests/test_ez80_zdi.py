"""Unit tests for ``zilog_smartcable.targets.ez80_zdi``."""

from __future__ import annotations

import pytest

from zilog_smartcable.exceptions import TargetError
from zilog_smartcable.protocol import SmartCableSession, encode_response_frame
from zilog_smartcable.targets.ez80_zdi import Ez80ZdiTarget
from zilog_smartcable.transport import MockCableTransport


def test_connect_and_read_device_id_ez80l92() -> None:
    """connect() and read_device_id() match live eZ80L92 responses from captures."""
    tx = MockCableTransport(
        responses=[
            encode_response_frame(bytes.fromhex("0102FF20002000")),  # .#$
            encode_response_frame(b""),  # configure_zdi_timing
            encode_response_frame(bytes.fromhex("00")),  # connect code 0 = halted
            encode_response_frame(bytes.fromhex("90")),  # ZDI_STAT = ACTIVE + ADL
            encode_response_frame(bytes.fromhex("0600AA")),  # ZDI_ID = eZ80L92 rev AA
            encode_response_frame(b""),  # disconnect part 1
            encode_response_frame(b""),  # disconnect part 2
        ]
    )
    with SmartCableSession(tx) as session:
        target = Ez80ZdiTarget(session)
        status = target.connect(reset=True)
        assert status.zdi_active is True
        assert status.adl is True

        dev_id = target.read_device_id()
        assert dev_id.product_id == 0x0006
        assert dev_id.revision == 0xAA
        assert dev_id.family_name == "eZ80L92"

        target.disconnect()
        assert b"RF0=0\x00" in tx.sent_frames[-1]


def test_connect_raises_when_no_target_responds() -> None:
    """Connect return code 3 (ZDI_STAT == 0xFF) must raise TargetError."""
    tx = MockCableTransport(
        responses=[
            encode_response_frame(bytes.fromhex("0102FF20002000")),
            encode_response_frame(b""),
            encode_response_frame(bytes.fromhex("03")),
        ]
    )
    with SmartCableSession(tx) as session:
        with pytest.raises(TargetError, match="ZDI_STAT == 0xFF"):
            Ez80ZdiTarget(session).connect()


def test_step_and_read_memory_chunking() -> None:
    """step() unpacks 24-bit PC and read_memory() chunks reads cleanly."""
    tx = MockCableTransport(
        responses=[
            encode_response_frame(bytes.fromhex("010000")),  # step 1 -> 0x000001
            encode_response_frame(bytes.fromhex("020000")),  # step 2 -> 0x000002
            encode_response_frame(bytes.fromhex("343F4B30")),  # chunk 1 (4 B)
            encode_response_frame(bytes.fromhex("3CA8")),  # chunk 2 (2 B)
        ]
    )
    with SmartCableSession(tx) as session:
        target = Ez80ZdiTarget(session, read_chunk_bytes=4)
        assert target.step() == 0x000001
        assert target.step() == 0x000002

        mem = target.read_memory(0x000000, 6)
        assert mem == bytes.fromhex("343F4B303CA8")
        # Verify second chunk advanced the start address to 0x000004.
        assert b"R15=00R14=00R13=04R16=87.[0:2]=R20" in tx.sent_frames[-1]


def test_read_registers_reconstructs_z80_mode_pc_with_mbase() -> None:
    """In Z80 mode (ADL=0), read_registers() combines MBASE with 16-bit PC."""
    # Payload: STAT(1) + AF/MBASE(3) + BC(3) + DE(3) + HL(3) + IX(3) + IY(3) + SPL(3) + PC(3) + SPS(2)
    payload = (
        bytes([0x80])  # ZDI_ACTIVE=1, ADL=0
        + bytes([0x12, 0x34, 0x40])  # A=0x12, F=0x34, MBASE=0x40
        + bytes([0x01, 0x02, 0x03])  # BC=0x030201
        + bytes([0x04, 0x05, 0x06])  # DE=0x060504
        + bytes([0x07, 0x08, 0x09])  # HL=0x090807
        + bytes([0x55, 0x55, 0x55])  # IX=0x555555
        + bytes([0xAA, 0xBB, 0xCC])  # IY=0xCCBBAA
        + bytes([0x00, 0x00, 0xC0])  # SPL=0xC00000
        + bytes([0x34, 0x12, 0x00])  # raw PC=0x001234 -> with MBASE=0x40 -> 0x401234
        + bytes([0xFF, 0xFF])  # SPS=0xFFFF
    )
    tx = MockCableTransport(responses=[encode_response_frame(payload)])
    with SmartCableSession(tx) as session:
        regs = Ez80ZdiTarget(session).read_registers()
        assert regs.adl is False
        assert regs.a == 0x12
        assert regs.f == 0x34
        assert regs.mbase == 0x40
        assert regs.pc == 0x401234
        assert regs.spl == 0xC00000
        assert regs.sps == 0xFFFF
        assert "0x401234" in regs.format_table()
