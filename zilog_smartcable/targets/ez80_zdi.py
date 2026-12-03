"""Zilog eZ80 2-wire ZDI target backend over ``SmartCableSession``.

Register addresses and bitfields are verified against:
    - Zilog *eZ80L92 MCU Product Specification* (``PS0130``, Tables 90–98)
    - Linux ``usbmon`` captures of ZDS II (``02_zds_connect.pcap``,
      ``03_step_3_times.pcap``, ``04_zds_disconnect.pcap``)
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum, IntFlag

from zilog_smartcable.exceptions import TargetError
from zilog_smartcable.protocol import SmartCableSession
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


# Known eZ80 ZDI product IDs ({ZDI_ID_H, ZDI_ID_L}).
EZ80_PRODUCT_NAMES: dict[int, str] = {
    0x0006: "eZ80L92",
    0x0007: "eZ80F92 / eZ80F93",
    0x0008: "eZ80F91",
}

# Conservative chunk size so each bulk memory read response stays well inside a
# single 512-byte USB 2.0 High-Speed packet (128 B -> 256 hex chars + 9 B overhead).
DEFAULT_READ_CHUNK_BYTES: int = 128

# Map user-facing register names to ZDI_RW_CTL read command codes.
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


class Ez80ZdiTarget(TargetBackend):
    """eZ80 2-wire ZDI target controller driven through ``SmartCableSession``."""

    def __init__(
        self,
        session: SmartCableSession,
        *,
        read_chunk_bytes: int = DEFAULT_READ_CHUNK_BYTES,
    ) -> None:
        if read_chunk_bytes <= 0 or read_chunk_bytes > 0xFF:
            raise ValueError("read_chunk_bytes must be between 1 and 255.")
        self._session = session
        self._read_chunk_bytes = read_chunk_bytes

    @property
    def session(self) -> SmartCableSession:
        """Return the underlying ``SmartCableSession``."""
        return self._session

    def connect(self, *, reset: bool = True) -> ZdiStatus:
        """Initialize eZ80 ZDI mode on the cable, optionally reset, and halt CPU.

        Follows the exact initialization sequence captured from ZDS II
        (``02_zds_connect.pcap`` packets #08, #09, #12):
            1. Query cable capabilities (``.#$``).
            2. Configure eZ80 ZDI mode (``RED=01``) and timing (``REA=00000064``).
            3. Configure ZDI pin/interface registers (``RF0–RFD``), optionally
               assert ``ZDI_RESET`` (``R11=80``), wait for ``ZDI_STAT != 0xFF``,
               and assert ``BRK_NEXT`` (``R10=80``) to halt the eZ80.

        Returns:
            ``ZdiStatus`` read immediately after entering ZDI DEBUG mode.

        Raises:
            TargetError: If the target does not respond (``ZDI_STAT == 0xFF``)
                or fails to halt.
        """
        self._session.query_capabilities()
        self._session.configure_zdi_timing()

        reset_cmd = "R11=80" if reset else ""
        connect_script = (
            "RED=01RFB=1RFA=00RF0=0RF2=03RF3=40RF4=03RF5=80RFC=03RFD=20"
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
        return self.read_status()

    def disconnect(self) -> None:
        """Release ZDI break control and place the Smart Cable in idle state.

        Matches ``04_zds_disconnect.pcap`` packets #04 and #07:
        ``V04=V04&87R10=V04`` followed by ``RF0=0``.
        """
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
        """Assert ``BRK_NEXT`` (``ZDI_BRK_CTL = 0x80``) to halt the eZ80 CPU."""
        self._session.execute("V04=80R10=V04")
        return self.read_status()

    def read_pc(self) -> int:
        """Read the current 24-bit Program Counter (handling both ADL and Z80 modes).

        Engineering rationale:
            In Z80 mode (``ADL=0``), ``ZDI_RW_CTL=0x07`` returns the 16-bit PC in
            ``{R11, R10}`` while the upper address byte is governed by ``MBASE``
            (``ZDI_RW_CTL=0x00``, ``R12``). This matches the exact ZDS II script
            observed in ``02_zds_connect.pcap`` and ``03_step_3_times.pcap``.
        """
        script = (
            "V00=(R03&10)?08:09R16=08R16=07.[]=R10[]=R11[]=R12"
            "{:\\(V00==08)R16=00[2]=R12\\1}R16=V00$"
        )
        resp = self._session.execute(script)
        return _unpack_u24_le(resp.data)

    def read_register(self, name: str) -> int:
        """Read a single named CPU register (``af``, ``bc``, ``de``, ``hl``, ``ix``, ``iy``, ``sp``, ``pc``).

        Note:
            For ``af``, the returned 24-bit value is ``(MBASE << 16) | (F << 8) | A``
            per PS0130 Table 96 (``ZDI_RD_U=MBASE, ZDI_RD_H=F, ZDI_RD_L=A``).
        """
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

    def read_registers(self) -> Ez80Registers:
        """Read the full primary eZ80 register set in a single batched script.

        Reads ``ZDI_STAT`` (for ``ADL``), ``{MBASE, F, A}``, ``BC``, ``DE``,
        ``HL``, ``IX``, ``IY``, ``SPL`` (with ``ADL=1``), ``SPS`` (with ``ADL=0``),
        and ``PC``, then restores the CPU's original ``ADL`` mode.
        """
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
        # Expected payload: 1 (STAT) + 8*3 (AF..PC) + 2 (SPS) = 27 bytes.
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
        """Single-step one eZ80 instruction and return the updated 24-bit PC.

        Matches the exact ZDS II single-step script captured in
        ``03_step_3_times.pcap`` packets #04, #19, and #33:
            ``R10=81RFA=01R10=V04RFA=0`` followed by reading 24-bit PC.
        """
        script = (
            "R10=81RFA=01R10=V04RFA=0"
            "V00=(R03&10)?08:09R16=08R16=07.[]=R10[]=R11[]=R12"
            "{:\\(V00==08)R16=00[2]=R12\\1}R16=V00$"
        )
        resp = self._session.execute(script)
        return _unpack_u24_le(resp.data)

    def read_memory(self, address: int, length: int) -> bytes:
        """Read ``length`` bytes starting at 24-bit ``address`` via ``ZDI_RD_MEM`` (``0x20``).

        Preserves and restores the CPU's original ``PC`` and ``ADL`` mode across
        each chunked ZDI memory read.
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
        while remaining > 0:
            chunk_len = min(remaining, self._read_chunk_bytes)
            addr_l = cursor & 0xFF
            addr_h = (cursor >> 8) & 0xFF
            addr_u = (cursor >> 16) & 0xFF

            # Save PC -> V07 and ADL -> V06, switch to ADL=1, load start address
            # into PC, stream `chunk_len` bytes from R20 (ZDI_RD_MEM), then
            # restore original PC and ADL.
            script = (
                "R16=07V07=R10|(R11<<8)|(R12<<10)"
                "V06=(R03&10)>>4"
                "R16=08"
                f"R15={addr_u:02X}R14={addr_h:02X}R13={addr_l:02X}R16=87"
                f".[0:{chunk_len:X}]=R20"
                "R13=V07R14=V07>>8R15=V07>>10R16=87"
                "R16=(V06&1)?08:09$"
            )
            resp = self._session.execute(script)
            if len(resp.data) != chunk_len:
                raise TargetError(
                    f"Short memory read at 0x{cursor:06X}: expected {chunk_len} B, "
                    f"got {len(resp.data)} B."
                )
            result.extend(resp.data)
            cursor = (cursor + chunk_len) & 0xFFFFFF
            remaining -= chunk_len

        return bytes(result)
