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


def test_step_and_read_memory_discards_zdi_dummy_prefetch_byte() -> None:
    """Regression test: read_memory() sets PC=(addr-1)&0xFFFFFF and discards byte 0."""
    tx = MockCableTransport(
        responses=[
            encode_response_frame(bytes.fromhex("010000")),  # step 1 -> 0x000001
            encode_response_frame(bytes.fromhex("020000")),  # step 2 -> 0x000002
            encode_response_frame(bytes.fromhex("EE343F4B30")),  # dummy 0xEE + 4 B
            encode_response_frame(bytes.fromhex("DD3CA8")),  # dummy 0xDD + 2 B
        ]
    )
    with SmartCableSession(tx) as session:
        target = Ez80ZdiTarget(session, read_chunk_bytes=4)
        assert target.step() == 0x000001
        assert target.step() == 0x000002

        mem = target.read_memory(0x000000, 6)
        assert mem == bytes.fromhex("343F4B303CA8")
        # First chunk wraps 0x000000 - 1 -> 0xFFFFFF and reads 5 bytes (4 + 1 dummy).
        assert b"R15=FFR14=FFR13=FFR16=87.[0:5]=R20" in tx.sent_frames[2]
        # Second chunk uses 0x000004 - 1 = 0x000003 and reads 3 bytes (2 + 1 dummy).
        assert b"R15=00R14=00R13=03R16=87.[0:3]=R20" in tx.sent_frames[3]


def test_write_memory_chunks_and_verifies() -> None:
    """write_memory() uses inline binary literal + R30=[0:<len>] and optional verify."""
    payload = bytes.fromhex("DEADBEEF55AA")
    tx = MockCableTransport(
        responses=[
            encode_response_frame(b""),  # write chunk 1 (4 B)
            encode_response_frame(b""),  # write chunk 2 (2 B)
            encode_response_frame(bytes.fromhex("00DEADBEEF")),  # verify read chunk 1
            encode_response_frame(bytes.fromhex("0055AA")),  # verify read chunk 2
        ]
    )
    with SmartCableSession(tx) as session:
        target = Ez80ZdiTarget(session, read_chunk_bytes=4, write_chunk_bytes=4)
        target.write_memory(0x001000, payload, verify=True)
        assert b"R15=00R14=10R13=00R16=87.[]=4:\xde\xad\xbe\xefR30=[0:4]" in tx.sent_frames[0]
        assert b"R15=00R14=10R13=04R16=87.[]=2:\x55\xaaR30=[0:2]" in tx.sent_frames[1]


def test_write_memory_verify_raises_on_mismatch() -> None:
    """write_memory(verify=True) must raise TargetError identifying mismatch address."""
    tx = MockCableTransport(
        responses=[
            encode_response_frame(b""),
            encode_response_frame(bytes.fromhex("00DE00BEEF")),  # byte 1 mismatch
        ]
    )
    with SmartCableSession(tx) as session:
        target = Ez80ZdiTarget(session)
        with pytest.raises(TargetError, match="0x001001"):
            target.write_memory(0x001000, bytes.fromhex("DEADBEEF"), verify=True)


def test_write_register_io_stuff_and_go() -> None:
    """Verify write_register, stuff_instruction, write_io, read_io, and go scripts."""
    tx = MockCableTransport(
        responses=[
            encode_response_frame(b""),  # write_register("pc", 0x001234)
            encode_response_frame(b""),  # stuff_instruction(ED 39 A8)
            encode_response_frame(b""),  # write_io(0xA8, 0x10)
            encode_response_frame(bytes.fromhex("28")),  # read_io(0xAD)
            encode_response_frame(b""),  # go()
        ]
    )
    with SmartCableSession(tx) as session:
        target = Ez80ZdiTarget(session)
        target.write_register("pc", 0x001234)
        assert b"R15=00R14=12R13=34R16=87" in tx.sent_frames[0]

        target.stuff_instruction(bytes([0xED, 0x39, 0xA8]))
        # IS2=A8, IS1=39, IS0=ED (written last to execute)
        assert b"R23=A8R24=39R25=ED\x00" in tx.sent_frames[1]

        target.write_io(0xA8, 0x10)
        assert b"R24=10R25=3ER23=A8R24=39R25=ED" in tx.sent_frames[2]

        assert target.read_io(0xAD) == 0x28
        assert b".R23=ADR24=38R25=EDR16=00[]=R10" in tx.sent_frames[3]

        target.go()
        assert b"V04=00R10=V04\x00" in tx.sent_frames[4]


def test_hardware_breakpoints_and_wait_halt() -> None:
    """Breakpoints program ZDI_ADDRx, preserve enable bits on go(), and poll ZDI_STAT."""
    tx = MockCableTransport(
        responses=[
            encode_response_frame(b""),  # set_breakpoint(0, 0x001003)
            encode_response_frame(b""),  # set_breakpoint(1, 0x002000, ignore_low=True)
            encode_response_frame(b""),  # go() -> V04=1C (BRK_ADDR0|BRK_ADDR1|IGN_LOW_1)
            encode_response_frame(bytes.fromhex("00")),  # wait_halt poll 1: running
            encode_response_frame(bytes.fromhex("80")),  # wait_halt poll 2: ZDI_ACTIVE
            encode_response_frame(b""),  # clear_breakpoint(0)
            encode_response_frame(b""),  # clear_all_breakpoints()
        ]
    )
    with SmartCableSession(tx) as session:
        target = Ez80ZdiTarget(session)
        target.set_breakpoint(0, 0x001003)
        assert b"R00=03R01=10R02=00V04=88R10=V04" in tx.sent_frames[0]

        target.set_breakpoint(1, 0x002000, ignore_low=True)
        # 0x80 | 0x08 (slot 0) | 0x10 (slot 1) | 0x04 (IGN_LOW_1) = 0x9C
        assert b"R04=00R05=20R06=00V04=9CR10=V04" in tx.sent_frames[1]

        target.go()
        # BRK_NEXT cleared, breakpoint bits preserved: 0x1C
        assert b"V04=1CR10=V04" in tx.sent_frames[2]

        st = target.wait_halt(timeout_s=1.0, poll_interval_s=0.001)
        assert st is not None
        assert st.zdi_active is True

        target.clear_breakpoint(0)
        # Remaining slot 1 + IGN_LOW_1 + BRK_NEXT = 0x94
        assert b"V04=94R10=V04" in tx.sent_frames[5]

        target.clear_all_breakpoints()
        assert b"V04=80R10=V04" in tx.sent_frames[6]
        assert target.breakpoints == {}

        with pytest.raises(ValueError, match="slots 0 and 1"):
            target.set_breakpoint(2, 0x003000, ignore_low=True)


def test_connect_adapts_chunk_sizes_to_smaller_cable_buffers() -> None:
    """If a cable reports smaller TX/RX buffers (e.g. 1 KB / 512 B), chunks clamp safely."""
    tx = MockCableTransport(
        responses=[
            encode_response_frame(bytes.fromhex("0102FF04000200")),  # TX=1024, RX=512
            encode_response_frame(b""),  # configure_zdi_timing
            encode_response_frame(bytes.fromhex("00")),  # connect halted
            encode_response_frame(bytes.fromhex("80")),  # ZDI_STAT
        ]
    )
    with SmartCableSession(tx) as session:
        target = Ez80ZdiTarget(session)  # defaults: write=4096, read=2048
        target.connect()
        assert target.write_chunk_bytes == 1024 - 256  # 768 B
        assert target.read_chunk_bytes == (512 - 64) // 2  # 224 B


def test_write_io_batch_packs_multiple_ports_into_one_frame() -> None:
    """write_io_batch() sends all (port, value) OUT0 writes in a single USB script."""
    tx = MockCableTransport(responses=[encode_response_frame(b"")])
    with SmartCableSession(tx) as session:
        target = Ez80ZdiTarget(session)
        target.write_io_batch([(0xAB, 0x00), (0xAC, 0x07), (0xAD, 0x28)])
        assert len(tx.sent_frames) == 1
        frame = tx.sent_frames[0]
        assert b"R24=00R25=3ER23=ABR24=39R25=ED" in frame
        assert b"R24=07R25=3ER23=ACR24=39R25=ED" in frame
        assert b"R24=28R25=3ER23=ADR24=39R25=ED" in frame


def test_read_registers_reconstructs_z80_mode_pc_with_mbase() -> None:
    """In Z80 mode (ADL=0), read_registers() combines MBASE with 16-bit PC."""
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


def test_zdi_clock_divider_for_f_xtal() -> None:
    from zilog_smartcable.targets.ez80_zdi import zdi_clock_divider_for_f_xtal

    assert zdi_clock_divider_for_f_xtal(None) == 1
    assert zdi_clock_divider_for_f_xtal(50_000_000) == 1
    assert zdi_clock_divider_for_f_xtal(47_923_200) == 1
    assert zdi_clock_divider_for_f_xtal(5_000_000) == 8
    assert zdi_clock_divider_for_f_xtal(2_500_000) == 16


def test_connect_with_f_xtal_sets_rfb() -> None:
    caps_payload = bytes([0x01, 0x02, 0xFF, 0x20, 0x00, 0x20, 0x00])
    tx = MockCableTransport(
        responses=[
            encode_response_frame(caps_payload),  # .#$
            encode_response_frame(b""),  # configure_zdi_timing
            encode_response_frame(b"\x00"),  # connect_script
            encode_response_frame(b"\x90"),  # read_status
        ]
    )
    with SmartCableSession(tx) as session:
        Ez80ZdiTarget(session, f_xtal=5_000_000).connect(reset=True)
        connect_frame = tx.sent_frames[2]
        assert b"RFB=8" in connect_frame
