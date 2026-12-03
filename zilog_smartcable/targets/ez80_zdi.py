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

# Conservative chunk sizes so each bulk transfer stays well within the Smart
# Cable's internal buffer and USB 2.0 High-Speed 512 B packet boundary.
DEFAULT_READ_CHUNK_BYTES: int = 128
DEFAULT_WRITE_CHUNK_BYTES: int = 128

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


class Ez80ZdiTarget(TargetBackend):
    """Board-agnostic eZ80 2-wire ZDI target controller over ``SmartCableSession``."""

    def __init__(
        self,
        session: SmartCableSession,
        *,
        read_chunk_bytes: int = DEFAULT_READ_CHUNK_BYTES,
        write_chunk_bytes: int = DEFAULT_WRITE_CHUNK_BYTES,
    ) -> None:
        if read_chunk_bytes <= 0 or read_chunk_bytes > 0xFE:
            raise ValueError("read_chunk_bytes must be between 1 and 254.")
        if write_chunk_bytes <= 0 or write_chunk_bytes > 0xFF:
            raise ValueError("write_chunk_bytes must be between 1 and 255.")
        self._session = session
        self._read_chunk_bytes = read_chunk_bytes
        self._write_chunk_bytes = write_chunk_bytes

    @property
    def session(self) -> SmartCableSession:
        """Return the underlying ``SmartCableSession``."""
        return self._session

    def connect(self, *, reset: bool = True) -> ZdiStatus:
        """Initialize eZ80 ZDI mode on the cable, optionally reset, and halt CPU."""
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
        """Release ZDI break control and place the Smart Cable in idle state."""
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

    def go(self) -> None:
        """Clear ``BRK_NEXT`` (bit 7 of ``ZDI_BRK_CTL``) to resume CPU execution."""
        self._session.execute("V04=V04&7FR10=V04")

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
        if not (0 <= port <= 0xFF):
            raise ValueError(f"I/O port 0x{port:X} out of 8-bit range (0x00..0xFF).")
        if not (0 <= value <= 0xFF):
            raise ValueError(f"I/O value 0x{value:X} out of 8-bit range (0x00..0xFF).")

        script = (
            "V00=R03R16=08"
            "R16=07V07=R10|(R11<<8)|(R12<<10)"
            "R16=00V06=R10|(R11<<8)|(R12<<10)"
            f"R24={value:02X}R25=3E"
            f"R23={port:02X}R24=39R25=ED"
            "R13=V07R14=V07>>8R15=V07>>10R16=87"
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
        while remaining > 0:
            chunk_len = min(remaining, self._read_chunk_bytes)
            prefetch_addr = (cursor - 1) & 0xFFFFFF
            addr_l = prefetch_addr & 0xFF
            addr_h = (prefetch_addr >> 8) & 0xFF
            addr_u = (prefetch_addr >> 16) & 0xFF
            read_count = chunk_len + 1

            script = (
                "R16=07V07=R10|(R11<<8)|(R12<<10)"
                "V06=(R03&10)>>4"
                "R16=08"
                f"R15={addr_u:02X}R14={addr_h:02X}R13={addr_l:02X}R16=87"
                f".[0:{read_count:X}]=R20"
                "R13=V07R14=V07>>8R15=V07>>10R16=87"
                "R16=(V06&1)?08:09$"
            )
            resp = self._session.execute(script)
            if len(resp.data) != read_count:
                raise TargetError(
                    f"Short memory read at 0x{cursor:06X}: expected {read_count} B "
                    f"(incl. 1 dummy byte), got {len(resp.data)} B."
                )
            result.extend(resp.data[1:])
            cursor = (cursor + chunk_len) & 0xFFFFFF
            remaining -= chunk_len

        return bytes(result)

    def write_memory(
        self, address: int, data: bytes, *, verify: bool = False
    ) -> None:
        """Write ``data`` starting at 24-bit ``address`` via ``ZDI_WR_MEM`` (``0x30``).

        Uses the Smart Cable's inline binary literal ``.[]=<hex_len>:<raw>`` and
        block register write ``R30=[0:<hex_len>]`` (verified byte-exact on live
        eZ80L92 SRAM), preserving and restoring ``PC`` and ``ADL`` across chunks.
        """
        if address < 0 or address > 0xFFFFFF:
            raise ValueError(f"Address 0x{address:X} out of 24-bit range.")
        if not data:
            return

        payload = bytes(data)
        cursor = address
        offset = 0
        while offset < len(payload):
            chunk = payload[offset : offset + self._write_chunk_bytes]
            chunk_len = len(chunk)
            addr_l = cursor & 0xFF
            addr_h = (cursor >> 8) & 0xFF
            addr_u = (cursor >> 16) & 0xFF

            prefix = (
                "R16=07V07=R10|(R11<<8)|(R12<<10)"
                "V06=(R03&10)>>4"
                "R16=08"
                f"R15={addr_u:02X}R14={addr_h:02X}R13={addr_l:02X}R16=87"
                f".[]={chunk_len:X}:"
            ).encode("ascii")
            suffix = (
                f"R30=[0:{chunk_len:X}]"
                "R13=V07R14=V07>>8R15=V07>>10R16=87"
                "R16=(V06&1)?08:09"
            ).encode("ascii")
            self._session.execute(prefix + chunk + suffix)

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
