"""Zilog eZ80 2-wire ZDI target backend over ``SmartCableSession``.

This layer implements **board-agnostic** eZ80 silicon debug primitives:
    - Connection/reset/halt/step/go/disconnect
    - Silicon ID & ``ZDI_STAT`` inspection
    - Register reads and writes (``AF``/``MBASE``, ``BC``, ``DE``, ``HL``,
      ``IX``, ``IY``, ``SPL``, ``SPS``, ``PC``, ``ADL``)
    - Auto-incrementing memory reads (``ZDI_RD_MEM = 0x20``) and writes
      (``ZDI_WR_MEM = 0x30``)
    - Direct instruction stuffing (``ZDI_IS4..IS0 = 0x21..0x25``) and I/O port
      reads/writes (``IN0`` / ``OUT0``)

Board-specific memory maps, chip-select (``CS0–CS3``) policies, and external
flash algorithms intentionally live *above* this layer in a separate system
context / PlatformIO board layer.

Register addresses and bitfields are verified against:
    - Zilog *eZ80L92 MCU Product Specification* (``PS0130``, Tables 90–98)
    - Linux ``usbmon`` captures of ZDS II and live eZ80L92 hardware probes.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum, IntFlag
import math
import time
from typing import Callable, Optional, Sequence

from zilog_smartcable.exceptions import TargetError
from zilog_smartcable.protocol import CableCapabilities, SmartCableSession
from zilog_smartcable.targets.base import TargetBackend


class ZdiReg(IntEnum):
    """eZ80 ZDI 7-bit register addresses (PS0130 Tables 90 & 91).

    Note that several addresses are shared between distinct Write-Only and
    Read-Only registers in the eZ80 ZDI address space.
    """

    # Read-Only identification & status
    ID_L = 0x00
    ID_H = 0x01
    ID_REV = 0x02
    STAT = 0x03

    # Write-Only breakpoint match registers (4 x 24-bit)
    ADDR0_L = 0x00
    ADDR0_H = 0x01
    ADDR0_U = 0x02
    ADDR1_L = 0x04
    ADDR1_H = 0x05
    ADDR1_U = 0x06
    ADDR2_L = 0x08
    ADDR2_H = 0x09
    ADDR2_U = 0x0A
    ADDR3_L = 0x0C
    ADDR3_H = 0x0D
    ADDR3_U = 0x0E

    # Control (Write-Only) / Data Read (Read-Only)
    BRK_CTL = 0x10  # Write
    RD_L = 0x10  # Read
    MASTER_CTL = 0x11  # Write
    RD_H = 0x11  # Read
    RD_U = 0x12  # Read

    # 24-bit Write Data staging & Read/Write Control
    WR_DATA_L = 0x13
    WR_DATA_H = 0x14
    WR_DATA_U = 0x15
    RW_CTL = 0x16
    BUS_CTL = 0x17  # Write
    BUS_STAT = 0x17  # Read

    # Auto-incrementing memory access & Instruction Store
    RD_MEM = 0x20  # Read
    IS4 = 0x21
    IS3 = 0x22
    IS2 = 0x23
    IS1 = 0x24
    IS0 = 0x25  # Writing IS0 executes the stuffed instruction
    WR_MEM = 0x30  # Write


class ZdiRwCtl(IntEnum):
    """Command values for ``ZDI_RW_CTL`` (``0x16``, PS0130 Table 96)."""

    READ_AF = 0x00  # {MBASE, F, A}
    READ_BC = 0x01
    READ_DE = 0x02
    READ_HL = 0x03
    READ_IX = 0x04
    READ_IY = 0x05
    READ_SP = 0x06
    READ_PC = 0x07
    SET_ADL = 0x08
    RESET_ADL = 0x09
    EXX = 0x0A
    EX_AF = 0x0B

    WRITE_AF = 0x80
    WRITE_BC = 0x81
    WRITE_DE = 0x82
    WRITE_HL = 0x83
    WRITE_IX = 0x84
    WRITE_IY = 0x85
    WRITE_SP = 0x86
    WRITE_PC = 0x87


class ZdiStatBit(IntFlag):
    """Bit definitions for ``ZDI_STAT`` (``0x03``)."""

    IEF1 = 0x04
    MADL = 0x08
    ADL = 0x10
    HALT_SLP = 0x20
    ZDI_ACTIVE = 0x80


class ZdiBrkCtlBit(IntFlag):
    """Bit definitions for ``ZDI_BRK_CTL`` (``0x10``, PS0130 Table 93)."""

    SINGLE_STEP = 0x01
    IGN_LOW_0 = 0x02
    IGN_LOW_1 = 0x04
    BRK_ADDR0 = 0x08
    BRK_ADDR1 = 0x10
    BRK_ADDR2 = 0x20
    BRK_ADDR3 = 0x40
    BRK_NEXT = 0x80


# Hardware address-match breakpoint slot -> (L, H, U ZDI reg addresses, enable bit).
BREAKPOINT_SLOTS: dict[int, tuple[int, int, int, ZdiBrkCtlBit]] = {
    0: (int(ZdiReg.ADDR0_L), int(ZdiReg.ADDR0_H), int(ZdiReg.ADDR0_U), ZdiBrkCtlBit.BRK_ADDR0),
    1: (int(ZdiReg.ADDR1_L), int(ZdiReg.ADDR1_H), int(ZdiReg.ADDR1_U), ZdiBrkCtlBit.BRK_ADDR1),
    2: (int(ZdiReg.ADDR2_L), int(ZdiReg.ADDR2_H), int(ZdiReg.ADDR2_U), ZdiBrkCtlBit.BRK_ADDR2),
    3: (int(ZdiReg.ADDR3_L), int(ZdiReg.ADDR3_H), int(ZdiReg.ADDR3_U), ZdiBrkCtlBit.BRK_ADDR3),
}


@dataclass(frozen=True)
class HardwareBreakpoint:
    """Configuration for one eZ80 ZDI hardware address-match breakpoint."""

    slot: int
    address: int
    ignore_low: bool = False


# Known eZ80 ZDI product IDs ({ZDI_ID_H, ZDI_ID_L}).
EZ80_PRODUCT_NAMES: dict[int, str] = {
    0x0006: "eZ80L92",
    0x0007: "eZ80F92 / eZ80F93",
    0x0008: "eZ80F91",
}

# High-throughput default chunk sizes tuned from live eZ80L92 benchmarks on
# 8 KB-buffer cables (0x2000 TX/RX). During connect(), these are automatically
# clamped downward if an attached cable reports smaller TX/RX buffers in `.#$`.
DEFAULT_READ_CHUNK_BYTES: int = 2048
DEFAULT_WRITE_CHUNK_BYTES: int = 4096
MAX_READ_CHUNK_BYTES: int = 3584
MAX_WRITE_CHUNK_BYTES: int = 7168
TX_SCRIPT_HEADROOM_BYTES: int = 256
RX_RESPONSE_HEADROOM_BYTES: int = 64
MIN_ADAPTIVE_CHUNK_BYTES: int = 64

# Map user-facing register names to ZDI_RW_CTL read/write command codes.
READABLE_REGISTERS: dict[str, ZdiRwCtl] = {
    "af": ZdiRwCtl.READ_AF,
    "bc": ZdiRwCtl.READ_BC,
    "de": ZdiRwCtl.READ_DE,
    "hl": ZdiRwCtl.READ_HL,
    "ix": ZdiRwCtl.READ_IX,
    "iy": ZdiRwCtl.READ_IY,
    "sp": ZdiRwCtl.READ_SP,
    "pc": ZdiRwCtl.READ_PC,
}

WRITABLE_REGISTERS: dict[str, ZdiRwCtl] = {
    "af": ZdiRwCtl.WRITE_AF,
    "bc": ZdiRwCtl.WRITE_BC,
    "de": ZdiRwCtl.WRITE_DE,
    "hl": ZdiRwCtl.WRITE_HL,
    "ix": ZdiRwCtl.WRITE_IX,
    "iy": ZdiRwCtl.WRITE_IY,
    "sp": ZdiRwCtl.WRITE_SP,
    "spl": ZdiRwCtl.WRITE_SP,
    "sps": ZdiRwCtl.WRITE_SP,
    "pc": ZdiRwCtl.WRITE_PC,
}


@dataclass(frozen=True)
class Ez80DeviceId:
    """Decoded eZ80 ZDI silicon identification (``ZDI_ID_L/H/REV``)."""

    id_low: int
    id_high: int
    revision: int

    @property
    def product_id(self) -> int:
        """Return 16-bit product ID ``(id_high << 8) | id_low``."""
        return (self.id_high << 8) | self.id_low

    @property
    def family_name(self) -> str:
        """Return human-readable eZ80 part family name if known."""
        return EZ80_PRODUCT_NAMES.get(
            self.product_id, f"Unknown eZ80 (0x{self.product_id:04x})"
        )


@dataclass(frozen=True)
class ZdiStatus:
    """Decoded ``ZDI_STAT`` (``0x03``) flags."""

    raw: int

    @property
    def zdi_active(self) -> bool:
        """True when CPU is halted in ZDI DEBUG mode."""
        return bool(self.raw & ZdiStatBit.ZDI_ACTIVE)

    @property
    def halt_sleep(self) -> bool:
        """True when CPU is in HALT or SLEEP mode."""
        return bool(self.raw & ZdiStatBit.HALT_SLP)

    @property
    def adl(self) -> bool:
        """True when CPU is executing in 24-bit ADL mode (False = 16-bit Z80 mode)."""
        return bool(self.raw & ZdiStatBit.ADL)

    @property
    def madl(self) -> bool:
        """True when Mixed-ADL mode bit is set."""
        return bool(self.raw & ZdiStatBit.MADL)

    @property
    def ief1(self) -> bool:
        """True when maskable interrupts (IEF1) are enabled."""
        return bool(self.raw & ZdiStatBit.IEF1)


@dataclass(frozen=True)
class Ez80Registers:
    """Snapshot of the primary eZ80 CPU register set."""

    a: int
    f: int
    mbase: int
    bc: int
    de: int
    hl: int
    ix: int
    iy: int
    spl: int
    sps: int
    pc: int
    adl: bool

    def format_table(self) -> str:
        """Render a compact human-readable register dump."""
        mode = "ADL (24-bit)" if self.adl else "Z80 (16-bit)"
        return "\n".join(
            [
                f"Mode  : {mode}   MBASE=0x{self.mbase:02X}",
                f"PC    : 0x{self.pc:06X}   AF=0x{self.a:02X}{self.f:02X} (A=0x{self.a:02X}, F=0x{self.f:02X})",
                f"BC    : 0x{self.bc:06X}   DE=0x{self.de:06X}   HL=0x{self.hl:06X}",
                f"IX    : 0x{self.ix:06X}   IY=0x{self.iy:06X}",
                f"SPL   : 0x{self.spl:06X}   SPS=0x{self.sps:04X}",
            ]
        )


def _unpack_u24_le(data: bytes) -> int:
    """Unpack 3 little-endian bytes ``(L, H, U)`` into a 24-bit integer."""
    if len(data) != 3:
        raise TargetError(f"Expected 3 bytes for 24-bit register, got {len(data)}.")
    return data[0] | (data[1] << 8) | (data[2] << 16)


def zdi_clock_divider_for_f_xtal(f_xtal_hz: Optional[int]) -> int:
    """Compute the Smart Cable ``RFB`` ZDI clock divider for a target crystal frequency.

    eZ80 silicon requires ``f_ZCL <= 0.4 * f_SCLK``. At 50 MHz (or when
    unspecified) ``RFB=1``; at 5 MHz ``RFB=8`` (matching ZDS II captures).
    """
    if f_xtal_hz is None:
        return 1
    if f_xtal_hz <= 0:
        raise ValueError(f"f_xtal_hz must be positive, got {f_xtal_hz}.")
    return max(1, min(0xFF, math.ceil(40_000_000 / f_xtal_hz)))


class Ez80ZdiTarget(TargetBackend):
    """Board-agnostic eZ80 2-wire ZDI target controller over ``SmartCableSession``."""

    def __init__(
        self,
        session: SmartCableSession,
        *,
        read_chunk_bytes: int = DEFAULT_READ_CHUNK_BYTES,
        write_chunk_bytes: int = DEFAULT_WRITE_CHUNK_BYTES,
        f_xtal: Optional[int] = None,
    ) -> None:
        if read_chunk_bytes <= 0 or read_chunk_bytes > MAX_READ_CHUNK_BYTES:
            raise ValueError(
                f"read_chunk_bytes must be between 1 and {MAX_READ_CHUNK_BYTES}."
            )
        if write_chunk_bytes <= 0 or write_chunk_bytes > MAX_WRITE_CHUNK_BYTES:
            raise ValueError(
                f"write_chunk_bytes must be between 1 and {MAX_WRITE_CHUNK_BYTES}."
            )
        self._session = session
        self._f_xtal = f_xtal
        self._rfb = zdi_clock_divider_for_f_xtal(f_xtal)
        self._requested_read_chunk_bytes = read_chunk_bytes
        self._requested_write_chunk_bytes = write_chunk_bytes
        self._read_chunk_bytes = read_chunk_bytes
        self._write_chunk_bytes = write_chunk_bytes
        self._capabilities: Optional[CableCapabilities] = None
        self._breakpoints: dict[int, HardwareBreakpoint] = {}

    @property
    def session(self) -> SmartCableSession:
        """Return the underlying ``SmartCableSession``."""
        return self._session

    @property
    def read_chunk_bytes(self) -> int:
        """Return the active (cable-adapted) ZDI memory read chunk size in bytes."""
        return self._read_chunk_bytes

    @property
    def write_chunk_bytes(self) -> int:
        """Return the active (cable-adapted) ZDI memory write chunk size in bytes."""
        return self._write_chunk_bytes

    @property
    def capabilities(self) -> Optional[CableCapabilities]:
        """Return the cable capabilities parsed during ``connect()``, if available."""
        return self._capabilities

    def _adapt_chunk_sizes(self, caps: CableCapabilities) -> None:
        """Clamp read/write chunk sizes to stay safely inside the cable's TX/RX buffers.

        Engineering rationale:
            - Outbound write frames carry raw binary data plus <=256 B of framing
              and ZDI script overhead inside the cable's TX buffer.
            - Inbound read frames hex-encode each byte (2x worst-case without RLE)
              plus framing/status/dummy-byte overhead inside the cable's RX buffer.
            Clamping to ``min(requested, cable_limit)`` maximizes throughput on
            8 KB cables while automatically staying safe on smaller-buffer cables.
        """
        self._capabilities = caps
        max_write = max(
            MIN_ADAPTIVE_CHUNK_BYTES,
            caps.tx_buffer_size - TX_SCRIPT_HEADROOM_BYTES,
        )
        max_read = max(
            MIN_ADAPTIVE_CHUNK_BYTES,
            (caps.rx_buffer_size - RX_RESPONSE_HEADROOM_BYTES) // 2,
        )
        self._write_chunk_bytes = min(self._requested_write_chunk_bytes, max_write)
        self._read_chunk_bytes = min(self._requested_read_chunk_bytes, max_read)

    @property
    def breakpoints(self) -> dict[int, HardwareBreakpoint]:
        """Return a copy of currently armed hardware breakpoints keyed by slot (0..3)."""
        return dict(self._breakpoints)

    def _breakpoint_enable_mask(self) -> int:
        """Compute ``ZDI_BRK_CTL`` bits [6:1] for all currently armed breakpoints."""
        mask = 0
        for slot, bp in self._breakpoints.items():
            mask |= int(BREAKPOINT_SLOTS[slot][3])
            if bp.ignore_low:
                if slot == 0:
                    mask |= int(ZdiBrkCtlBit.IGN_LOW_0)
                elif slot == 1:
                    mask |= int(ZdiBrkCtlBit.IGN_LOW_1)
        return mask

    def connect(self, *, reset: bool = True) -> ZdiStatus:
        """Initialize eZ80 ZDI mode on the cable, adapt buffer limits, and halt CPU."""
        caps = self._session.query_capabilities()
        self._adapt_chunk_sizes(caps)
        self._session.configure_zdi_timing()

        reset_cmd = "R11=80" if reset else ""
        connect_script = (
            f"RED=01RFB={self._rfb:X}RFA=00RF0=0RF2=03RF3=40RF4=03RF5=80RFC=03RFD=20"
            f"{reset_cmd}"
            "V00=0{A:_100V00=R03\\(V00!=FF)}"
            "V04=80R10=V04V00=R03V01=!(V00>>7)"
            ".[]=(V00!=FF)?((V00&20)?2:V01):3$"
        )
        resp = self._session.execute(connect_script, timeout_ms=4000)
        if len(resp.data) != 1:
            raise TargetError(
                f"Unexpected connect result length ({len(resp.data)} B)."
            )
        code = resp.data[0]
        if code == 3:
            raise TargetError(
                "No response from eZ80 target over ZDI (ZDI_STAT == 0xFF). "
                "Check target power and 6-pin ZDI header orientation."
            )
        if code == 2:
            raise TargetError("eZ80 target is in HALT/SLEEP mode and did not break.")
        if code != 0:
            raise TargetError(
                f"eZ80 target failed to enter ZDI DEBUG halt state (code={code})."
            )
        self._breakpoints.clear()
        return self.read_status()

    def disconnect(self) -> None:
        """Release ZDI break control and place the Smart Cable in idle state."""
        self._breakpoints.clear()
        self._session.execute("V04=V04&87R10=V04")
        self._session.execute("RF0=0")

    def read_device_id(self) -> Ez80DeviceId:
        """Read ``ZDI_ID_L`` (``0x00``), ``ZDI_ID_H`` (``0x01``), and ``ZDI_ID_REV`` (``0x02``)."""
        resp = self._session.execute(".[]=R00[]=R01[]=R02$")
        if len(resp.data) != 3:
            raise TargetError(
                f"Expected 3 ZDI ID bytes, got {len(resp.data)}."
            )
        return Ez80DeviceId(
            id_low=resp.data[0],
            id_high=resp.data[1],
            revision=resp.data[2],
        )

    def read_status(self) -> ZdiStatus:
        """Read ``ZDI_STAT`` (``0x03``)."""
        resp = self._session.execute(".[]=R03$")
        if len(resp.data) != 1:
            raise TargetError(f"Expected 1 ZDI_STAT byte, got {len(resp.data)}.")
        return ZdiStatus(raw=resp.data[0])

    def halt(self) -> ZdiStatus:
        """Assert ``BRK_NEXT`` (bit 7 of ``ZDI_BRK_CTL``) while preserving armed breakpoints."""
        ctl = int(ZdiBrkCtlBit.BRK_NEXT) | self._breakpoint_enable_mask()
        self._session.execute(f"V04={ctl:02X}R10=V04")
        return self.read_status()

    def go(self) -> None:
        """Clear ``BRK_NEXT`` (bit 7) and ``SINGLE_STEP`` (bit 0) to resume CPU execution.

        Preserves bits ``[6:1]`` (``BRK_ADDR3..0`` and ``IGN_LOW_1..0``) so any
        armed hardware breakpoints remain active while the target runs.
        """
        ctl = self._breakpoint_enable_mask() & 0x7E
        self._session.execute(f"V04={ctl:02X}R10=V04")

    def set_breakpoint(
        self,
        slot: int,
        address: int,
        *,
        ignore_low: bool = False,
    ) -> HardwareBreakpoint:
        """Program and enable one eZ80 ZDI hardware breakpoint (slots ``0..3``).

        Args:
            slot: Hardware match slot ``0..3`` (``ZDI_ADDR0..3``).
            address: 24-bit target address to match.
            ignore_low: If ``True`` (valid for slots ``0`` and ``1`` only per
                PS0130 Table 93), match on upper 16 bits ``ADDR[23:8]`` (256 B page).
        """
        if slot not in BREAKPOINT_SLOTS:
            raise ValueError(f"Breakpoint slot must be 0..3, got {slot}.")
        if address < 0 or address > 0xFFFFFF:
            raise ValueError(f"Breakpoint address 0x{address:X} out of 24-bit range.")
        if ignore_low and slot not in (0, 1):
            raise ValueError("ignore_low is only supported on hardware slots 0 and 1.")

        reg_l, reg_h, reg_u, _ = BREAKPOINT_SLOTS[slot]
        addr_l = address & 0xFF
        addr_h = (address >> 8) & 0xFF
        addr_u = (address >> 16) & 0xFF

        bp = HardwareBreakpoint(slot=slot, address=address, ignore_low=ignore_low)
        self._breakpoints[slot] = bp
        ctl = int(ZdiBrkCtlBit.BRK_NEXT) | self._breakpoint_enable_mask()
        script = (
            f"R{reg_l:02X}={addr_l:02X}"
            f"R{reg_h:02X}={addr_h:02X}"
            f"R{reg_u:02X}={addr_u:02X}"
            f"V04={ctl:02X}R10=V04"
        )
        self._session.execute(script)
        return bp

    def clear_breakpoint(self, slot: int) -> None:
        """Disable a single hardware breakpoint slot (``0..3``)."""
        if slot not in BREAKPOINT_SLOTS:
            raise ValueError(f"Breakpoint slot must be 0..3, got {slot}.")
        self._breakpoints.pop(slot, None)
        ctl = int(ZdiBrkCtlBit.BRK_NEXT) | self._breakpoint_enable_mask()
        self._session.execute(f"V04={ctl:02X}R10=V04")

    def clear_all_breakpoints(self) -> None:
        """Disable all 4 hardware breakpoint slots while keeping the CPU halted."""
        self._breakpoints.clear()
        ctl = int(ZdiBrkCtlBit.BRK_NEXT)
        self._session.execute(f"V04={ctl:02X}R10=V04")

    def wait_halt(
        self,
        *,
        timeout_s: Optional[float] = None,
        poll_interval_s: float = 0.02,
        stop_check: Optional[Callable[[], bool]] = None,
    ) -> Optional[ZdiStatus]:
        """Poll ``ZDI_STAT`` until ``ZDI_ACTIVE`` becomes set, timeout, or ``stop_check``.

        Args:
            timeout_s: Maximum wall-clock seconds to wait (``None`` = wait forever).
            poll_interval_s: Delay between ``ZDI_STAT`` polls in seconds.
            stop_check: Optional callback returning ``True`` to abort waiting early
                (e.g., when a GDB client sends async ``Ctrl-C`` ``0x03``).

        Returns:
            ``ZdiStatus`` when ``ZDI_ACTIVE`` is observed, or ``None`` if aborted
            by ``stop_check`` or ``timeout_s``.
        """
        deadline = None if timeout_s is None else (time.monotonic() + timeout_s)
        while True:
            if stop_check is not None and stop_check():
                return None
            status = self.read_status()
            if status.zdi_active:
                return status
            if deadline is not None and time.monotonic() >= deadline:
                return None
            time.sleep(poll_interval_s)

    def set_adl(self, enabled: bool) -> None:
        """Set (``ZDI_RW_CTL=0x08``) or clear (``ZDI_RW_CTL=0x09``) 24-bit ADL mode."""
        cmd = ZdiRwCtl.SET_ADL if enabled else ZdiRwCtl.RESET_ADL
        self._session.execute(f"R16={int(cmd):02X}")

    def read_pc(self) -> int:
        """Read the current 24-bit Program Counter (handling both ADL and Z80 modes)."""
        script = (
            "V00=(R03&10)?08:09R16=08R16=07.[]=R10[]=R11[]=R12"
            "{:\\(V00==08)R16=00[2]=R12\\1}R16=V00$"
        )
        resp = self._session.execute(script)
        return _unpack_u24_le(resp.data)

    def read_register(self, name: str) -> int:
        """Read a single named CPU register (``af``, ``bc``, ``de``, ``hl``, ``ix``, ``iy``, ``sp``, ``pc``)."""
        key = name.lower()
        if key == "pc":
            return self.read_pc()
        if key not in READABLE_REGISTERS:
            valid = ", ".join(sorted(READABLE_REGISTERS))
            raise ValueError(f"Unknown eZ80 register {name!r}; expected one of: {valid}.")

        rw_cmd = int(READABLE_REGISTERS[key])
        script = (
            f"V00=(R03&10)?08:09R16=08R16={rw_cmd:02X}"
            ".[]=R10[]=R11[]=R12R16=V00$"
        )
        resp = self._session.execute(script)
        return _unpack_u24_le(resp.data)

    def write_register(self, name: str, value: int) -> None:
        """Write a 24-bit (or 16-bit for ``sps``) value to a named eZ80 register.

        Register notes (PS0130 Table 96):
            - ``af`` writes ``{MBASE=value[23:16], F=value[15:8], A=value[7:0]}``.
            - ``spl`` forces ``ADL=1`` during the write, ``sps`` forces ``ADL=0``,
              and ``sp`` writes whichever stack pointer matches the current ``ADL``
              mode; original ``ADL`` is restored afterward.
        """
        key = name.lower()
        if key not in WRITABLE_REGISTERS:
            valid = ", ".join(sorted(WRITABLE_REGISTERS))
            raise ValueError(f"Unknown eZ80 register {name!r}; expected one of: {valid}.")
        if value < 0 or value > 0xFFFFFF:
            raise ValueError(f"Register value 0x{value:X} out of 24-bit range.")

        val_l = value & 0xFF
        val_h = (value >> 8) & 0xFF
        val_u = (value >> 16) & 0xFF
        rw_cmd = int(WRITABLE_REGISTERS[key])

        if key == "sps":
            mode_prefix = "R16=09"
        elif key == "sp":
            mode_prefix = ""
        else:
            mode_prefix = "R16=08"

        script = (
            "V00=(R03&10)?08:09"
            f"{mode_prefix}"
            f"R15={val_u:02X}R14={val_h:02X}R13={val_l:02X}"
            f"R16={rw_cmd:02X}"
            "R16=V00"
        )
        self._session.execute(script)

    def read_registers(self) -> Ez80Registers:
        """Read the full primary eZ80 register set in a single batched script."""
        script = (
            "V00=R03V01=(V00&10)?08:09"
            ".[]=V00"
            "R16=08"
            "R16=00[]=R10[]=R11[]=R12"
            "R16=01[]=R10[]=R11[]=R12"
            "R16=02[]=R10[]=R11[]=R12"
            "R16=03[]=R10[]=R11[]=R12"
            "R16=04[]=R10[]=R11[]=R12"
            "R16=05[]=R10[]=R11[]=R12"
            "R16=06[]=R10[]=R11[]=R12"
            "R16=07[]=R10[]=R11[]=R12"
            "R16=09R16=06[]=R10[]=R11"
            "R16=V01$"
        )
        resp = self._session.execute(script)
        if len(resp.data) != 27:
            raise TargetError(
                f"Expected 27 bytes from read_registers(), got {len(resp.data)}."
            )
        d = resp.data
        adl = bool(d[0] & ZdiStatBit.ADL)
        a_reg, f_reg, mbase = d[1], d[2], d[3]
        bc = _unpack_u24_le(d[4:7])
        de = _unpack_u24_le(d[7:10])
        hl = _unpack_u24_le(d[10:13])
        ix = _unpack_u24_le(d[13:16])
        iy = _unpack_u24_le(d[16:19])
        spl = _unpack_u24_le(d[19:22])
        pc_raw = _unpack_u24_le(d[22:25])
        pc = pc_raw if adl else ((mbase << 16) | (pc_raw & 0xFFFF))
        sps = d[25] | (d[26] << 8)
        return Ez80Registers(
            a=a_reg,
            f=f_reg,
            mbase=mbase,
            bc=bc,
            de=de,
            hl=hl,
            ix=ix,
            iy=iy,
            spl=spl,
            sps=sps,
            pc=pc,
            adl=adl,
        )

    def step(self) -> int:
        """Single-step one eZ80 instruction and return the updated 24-bit PC."""
        script = (
            "R10=81RFA=01R10=V04RFA=0"
            "V00=(R03&10)?08:09R16=08R16=07.[]=R10[]=R11[]=R12"
            "{:\\(V00==08)R16=00[2]=R12\\1}R16=V00$"
        )
        resp = self._session.execute(script)
        return _unpack_u24_le(resp.data)

    def stuff_instruction(self, opcode_bytes: bytes) -> None:
        """Execute a 1–5 byte eZ80 instruction directly via ``ZDI_IS4..IS0``.

        Engineering rationale (PS0130 Table 98):
            ``ZDI_IS0`` (``0x25``) holds the first opcode byte and triggers
            immediate execution when written; remaining operand bytes are staged
            in descending order into ``ZDI_IS1`` (``0x24``) .. ``ZDI_IS4``
            (``0x21``) *before* writing ``ZDI_IS0``.
        """
        if not (1 <= len(opcode_bytes) <= 5):
            raise ValueError(
                f"ZDI instruction store accepts 1..5 bytes, got {len(opcode_bytes)}."
            )
        # Stage operand bytes from highest IS register down to IS0 (0x25) last.
        parts: list[str] = []
        for idx in range(len(opcode_bytes) - 1, -1, -1):
            reg_addr = int(ZdiReg.IS0) - idx
            parts.append(f"R{reg_addr:02X}={opcode_bytes[idx]:02X}")
        self._session.execute("".join(parts))

    def write_io(self, port: int, value: int) -> None:
        """Write one byte to an eZ80 internal/external I/O port (``0x00..0xFF``).

        Preserves ``AF``, ``PC``, and ``ADL`` by saving them in Smart Cable VM
        variables, stuffing ``LD A, value`` (``3E <val>``) and
        ``OUT0 (port), A`` (``ED 39 <port>``) via ``ZDI_IS2..IS0``, then
        restoring ``AF``, ``PC``, and ``ADL``.
        """
        self.write_io_batch([(port, value)])

    def write_io_batch(self, writes: Sequence[tuple[int, int]]) -> None:
        """Write multiple ``(port, value)`` I/O pairs in a single Smart Cable script.

        Saves and restores ``PC``, ``AF``, and ``ADL`` once across the entire
        batch, cutting multi-register board initialization (such as ``CS0–CS3``)
        from ~800 ms down to a single ~60 ms USB round trip.
        """
        if not writes:
            return
        ops: list[str] = []
        for port, value in writes:
            if not (0 <= port <= 0xFF):
                raise ValueError(
                    f"I/O port 0x{port:X} out of 8-bit range (0x00..0xFF)."
                )
            if not (0 <= value <= 0xFF):
                raise ValueError(
                    f"I/O value 0x{value:X} out of 8-bit range (0x00..0xFF)."
                )
            ops.append(f"R24={value:02X}R25=3ER23={port:02X}R24=39R25=ED")

        script = (
            "V00=R03R16=08"
            "R16=07V07=R10|(R11<<8)|(R12<<10)"
            "R16=00V06=R10|(R11<<8)|(R12<<10)"
            + "".join(ops)
            + "R13=V07R14=V07>>8R15=V07>>10R16=87"
            "R13=V06R14=V06>>8R15=V06>>10R16=80"
            "R16=(V00&10)?08:09"
        )
        self._session.execute(script)

    def read_io(self, port: int) -> int:
        """Read one byte from an eZ80 internal/external I/O port (``0x00..0xFF``).

        Matches the exact ``IN0 A, (port)`` (``ED 38 <port>``) sequence observed
        in ``02_zds_connect.pcap`` packet #56 while preserving ``AF``, ``PC``,
        and ``ADL``.
        """
        if not (0 <= port <= 0xFF):
            raise ValueError(f"I/O port 0x{port:X} out of 8-bit range (0x00..0xFF).")

        script = (
            "V00=R03R16=08"
            "R16=07V07=R10|(R11<<8)|(R12<<10)"
            "R16=00V06=R10|(R11<<8)|(R12<<10)"
            f".R23={port:02X}R24=38R25=EDR16=00[]=R10"
            "R13=V07R14=V07>>8R15=V07>>10R16=87"
            "R13=V06R14=V06>>8R15=V06>>10R16=80"
            "R16=(V00&10)?08:09$"
        )
        resp = self._session.execute(script)
        if len(resp.data) != 1:
            raise TargetError(
                f"Expected 1 byte from read_io(0x{port:02X}), got {len(resp.data)}."
            )
        return resp.data[0]

    def read_memory(self, address: int, length: int) -> bytes:
        """Read ``length`` bytes starting at 24-bit ``address`` via ``ZDI_RD_MEM`` (``0x20``).

        Engineering rationale (verified on live eZ80L92 silicon and ZDS II captures):
            ``ZDI_RD_MEM`` (``0x20``) is pipelined: the first byte shifted out
            after setting ``PC`` via ``ZDI_RW_CTL=0x87`` is a stale dummy byte,
            while subsequent reads return ``mem[PC+1], mem[PC+2], ...``. Setting
            ``PC = (address - 1) & 0xFFFFFF``, reading ``chunk_len + 1`` bytes,
            and discarding byte 0 yields exact byte-aligned memory contents while
            preserving and restoring the CPU's original ``PC`` and ``ADL`` mode.
        """
        if address < 0 or address > 0xFFFFFF:
            raise ValueError(f"Address 0x{address:X} out of 24-bit range.")
        if length < 0:
            raise ValueError("length must be non-negative.")
        if length == 0:
            return b""

        result = bytearray()
        cursor = address
        remaining = length
        is_first = True
        while remaining > 0:
            chunk_len = min(remaining, self._read_chunk_bytes)
            is_last = remaining <= chunk_len
            prefetch_addr = (cursor - 1) & 0xFFFFFF
            addr_l = prefetch_addr & 0xFF
            addr_h = (prefetch_addr >> 8) & 0xFF
            addr_u = (prefetch_addr >> 16) & 0xFF
            read_count = chunk_len + 1

            # Save PC/ADL once on the first chunk and restore once on the last chunk.
            save_prefix = (
                "R16=07V07=R10|(R11<<8)|(R12<<10)V06=(R03&10)>>4R16=08"
                if is_first
                else ""
            )
            restore_suffix = (
                "R13=V07R14=V07>>8R15=V07>>10R16=87R16=(V06&1)?08:09$"
                if is_last
                else "$"
            )
            script = (
                f"{save_prefix}"
                f"R15={addr_u:02X}R14={addr_h:02X}R13={addr_l:02X}R16=87"
                f".[0:{read_count:X}]=R20"
                f"{restore_suffix}"
            )
            resp = self._session.execute(script, timeout_ms=5000)
            if len(resp.data) != read_count:
                raise TargetError(
                    f"Short memory read at 0x{cursor:06X}: expected {read_count} B "
                    f"(incl. 1 dummy byte), got {len(resp.data)} B."
                )
            result.extend(resp.data[1:])
            cursor = (cursor + chunk_len) & 0xFFFFFF
            remaining -= chunk_len
            is_first = False

        return bytes(result)

    def write_memory(
        self, address: int, data: bytes, *, verify: bool = False
    ) -> None:
        """Write ``data`` starting at 24-bit ``address`` via ``ZDI_WR_MEM`` (``0x30``).

        Uses the Smart Cable's inline binary literal ``.[]=<hex_len>:<raw>`` and
        block register write ``R30=[0:<hex_len>]`` (verified byte-exact on live
        eZ80L92 SRAM), saving ``PC``/``ADL`` on the first chunk and restoring
        them on the final chunk.
        """
        if address < 0 or address > 0xFFFFFF:
            raise ValueError(f"Address 0x{address:X} out of 24-bit range.")
        if not data:
            return

        payload = bytes(data)
        cursor = address
        offset = 0
        total = len(payload)
        while offset < total:
            chunk = payload[offset : offset + self._write_chunk_bytes]
            chunk_len = len(chunk)
            is_first = offset == 0
            is_last = (offset + chunk_len) >= total
            addr_l = cursor & 0xFF
            addr_h = (cursor >> 8) & 0xFF
            addr_u = (cursor >> 16) & 0xFF

            save_prefix = (
                "R16=07V07=R10|(R11<<8)|(R12<<10)V06=(R03&10)>>4R16=08"
                if is_first
                else ""
            )
            restore_suffix = (
                "R13=V07R14=V07>>8R15=V07>>10R16=87R16=(V06&1)?08:09"
                if is_last
                else ""
            )
            prefix = (
                f"{save_prefix}"
                f"R15={addr_u:02X}R14={addr_h:02X}R13={addr_l:02X}R16=87"
                f".[]={chunk_len:X}:"
            ).encode("ascii")
            suffix = f"R30=[0:{chunk_len:X}]{restore_suffix}".encode("ascii")
            self._session.execute(prefix + chunk + suffix, timeout_ms=5000)

            cursor = (cursor + chunk_len) & 0xFFFFFF
            offset += chunk_len

        if verify:
            actual = self.read_memory(address, len(payload))
            if actual != payload:
                for idx, (exp_b, act_b) in enumerate(zip(payload, actual)):
                    if exp_b != act_b:
                        mismatch_addr = (address + idx) & 0xFFFFFF
                        raise TargetError(
                            f"Memory verify mismatch at 0x{mismatch_addr:06X}: "
                            f"wrote 0x{exp_b:02X}, read back 0x{act_b:02X}."
                        )
                raise TargetError("Memory verify failed due to length mismatch.")
