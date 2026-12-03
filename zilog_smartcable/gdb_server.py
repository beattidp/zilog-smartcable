"""GDB Remote Serial Protocol (RSP) server for ``Ez80ZdiTarget``.

Enables interactive debugging from ``ez80-gdb`` / ``z80-gdb`` and PlatformIO
(``debug_tool = custom`` / ``debug_server``) over TCP without coupling the
cable driver to any board-specific memory map.

Object-oriented design:
    - ``encode_rsp_packet()`` / ``decode_rsp_packet()`` / ``unescape_rsp_binary()``:
      Pure RSP wire framing helpers (``$<payload>#<cc>`` + ``0x7D`` escaping).
    - ``GdbRspHandler``: Stateless/session packet dispatcher operating directly on
      an ``Ez80ZdiTarget`` (decoupled from sockets for deterministic unit tests).
    - ``GdbRspServer``: Lightweight TCP server managing client connections,
      ``+``/``-`` ACKs (and ``QStartNoAckMode``), and async ``Ctrl-C`` (``0x03``)
      break interrupts while the eZ80 is running.
"""

from __future__ import annotations

import select
import socket
from typing import Callable, Optional

from zilog_smartcable.exceptions import SmartCableError
from zilog_smartcable.targets.ez80_zdi import Ez80Registers, Ez80ZdiTarget

# Standard GDB Z80/eZ80 primary register layout (little-endian):
#   0: AF (2 B: F low, A high), 1: BC (3 B), 2: DE (3 B), 3: HL (3 B),
#   4: SP (3 B: SPL in ADL mode / SPS in Z80 mode), 5: PC (3 B),
#   6: IX (3 B), 7: IY (3 B).
EZ80_GDB_REG_SPEC: tuple[tuple[str, int], ...] = (
    ("af", 2),
    ("bc", 3),
    ("de", 3),
    ("hl", 3),
    ("sp", 3),
    ("pc", 3),
    ("ix", 3),
    ("iy", 3),
)

SIGTRAP_REPLY: str = "S05"
SIGINT_REPLY: str = "S02"


def rsp_checksum(payload: bytes) -> int:
    """Compute the 8-bit modulo-256 GDB RSP packet checksum."""
    return sum(payload) & 0xFF


def encode_rsp_packet(payload: str | bytes) -> bytes:
    """Wrap ``payload`` in a framed GDB RSP packet ``$<payload>#<cc>``."""
    raw = payload.encode("ascii") if isinstance(payload, str) else bytes(payload)
    cc = rsp_checksum(raw)
    return b"$" + raw + f"#{cc:02x}".encode("ascii")


def unescape_rsp_binary(data: bytes) -> bytes:
    """Unescape GDB RSP binary payload bytes (``0x7D`` followed by ``byte ^ 0x20``)."""
    out = bytearray()
    i = 0
    n = len(data)
    while i < n:
        if data[i] == 0x7D and i + 1 < n:
            out.append(data[i + 1] ^ 0x20)
            i += 2
        else:
            out.append(data[i])
            i += 1
    return bytes(out)


def _pack_registers_hex(regs: Ez80Registers) -> str:
    """Serialize ``Ez80Registers`` into a GDB ``g`` packet hex string."""
    sp_val = regs.spl if regs.adl else regs.sps
    af_val = (regs.a << 8) | regs.f
    values = (
        (af_val, 2),
        (regs.bc, 3),
        (regs.de, 3),
        (regs.hl, 3),
        (sp_val, 3),
        (regs.pc, 3),
        (regs.ix, 3),
        (regs.iy, 3),
    )
    parts = [val.to_bytes(size, "little").hex() for val, size in values]
    return "".join(parts)


class GdbRspHandler:
    """Handles decoded GDB RSP command payloads against an ``Ez80ZdiTarget``."""

    def __init__(self, target: Ez80ZdiTarget) -> None:
        self._target = target
        self.no_ack_mode: bool = False
        self.should_detach: bool = False
        # Track GDB breakpoint address -> ZDI hardware slot (0..3).
        self._addr_to_slot: dict[int, int] = {}

    def handle_packet(
        self,
        payload: bytes,
        *,
        interrupt_check: Optional[Callable[[], bool]] = None,
    ) -> str:
        """Process one RSP command payload and return the response body string."""
        if not payload:
            return ""

        cmd = chr(payload[0])
        text = payload.decode("latin-1")

        try:
            if cmd == "?":
                return SIGTRAP_REPLY
            if text == "QStartNoAckMode":
                self.no_ack_mode = True
                return "OK"
            if text.startswith("qSupported"):
                return "PacketSize=400;QStartNoAckMode+;hwbreak+"
            if text == "qAttached":
                return "1"
            if text == "qC":
                return "QC1"
            if text == "qfThreadInfo":
                return "m1"
            if text == "qsThreadInfo":
                return "l"
            if text.startswith("qRcmd,"):
                return self._handle_monitor(text[6:])
            if cmd == "H":
                return "OK"
            if cmd == "g":
                return _pack_registers_hex(self._target.read_registers())
            if cmd == "G":
                return self._handle_write_all_regs(text[1:])
            if cmd == "p":
                return self._handle_read_one_reg(text[1:])
            if cmd == "P":
                return self._handle_write_one_reg(text[1:])
            if cmd == "m":
                return self._handle_read_mem(text[1:])
            if cmd == "M":
                return self._handle_write_mem_hex(text[1:])
            if cmd == "X":
                return self._handle_write_mem_bin(payload[1:])
            if cmd == "s":
                if len(text) > 1:
                    self._target.write_register("pc", int(text[1:], 16))
                self._target.step()
                return SIGTRAP_REPLY
            if cmd == "c":
                if len(text) > 1:
                    self._target.write_register("pc", int(text[1:], 16))
                return self._handle_continue(interrupt_check=interrupt_check)
            if cmd == "Z":
                return self._handle_insert_breakpoint(text[1:])
            if cmd == "z":
                return self._handle_remove_breakpoint(text[1:])
            if cmd in ("D", "k"):
                self._target.clear_all_breakpoints()
                self._addr_to_slot.clear()
                self.should_detach = True
                return "OK"
        except (SmartCableError, ValueError):
            return "E01"

        # Unrecognized/optional GDB packets return empty string per RSP spec.
        return ""

    def _handle_read_one_reg(self, arg: str) -> str:
        reg_idx = int(arg, 16)
        if not (0 <= reg_idx < len(EZ80_GDB_REG_SPEC)):
            return "E01"
        regs = self._target.read_registers()
        name, size = EZ80_GDB_REG_SPEC[reg_idx]
        reg_map = {
            "af": (regs.a << 8) | regs.f,
            "bc": regs.bc,
            "de": regs.de,
            "hl": regs.hl,
            "sp": regs.spl if regs.adl else regs.sps,
            "pc": regs.pc,
            "ix": regs.ix,
            "iy": regs.iy,
        }
        return reg_map[name].to_bytes(size, "little").hex()

    def _handle_write_one_reg(self, arg: str) -> str:
        idx_hex, val_hex = arg.split("=", 1)
        reg_idx = int(idx_hex, 16)
        if not (0 <= reg_idx < len(EZ80_GDB_REG_SPEC)):
            return "E01"
        name, _ = EZ80_GDB_REG_SPEC[reg_idx]
        raw = bytes.fromhex(val_hex)
        val = int.from_bytes(raw, "little")
        if name == "af":
            # GDB encodes AF as [F, A]; ZDI WRITE_AF expects {MBASE, F, A}.
            regs = self._target.read_registers()
            f_byte = val & 0xFF
            a_byte = (val >> 8) & 0xFF
            val = (regs.mbase << 16) | (f_byte << 8) | a_byte
        self._target.write_register(name, val)
        return "OK"

    def _handle_write_all_regs(self, hex_blob: str) -> str:
        raw = bytes.fromhex(hex_blob)
        expected = sum(size for _, size in EZ80_GDB_REG_SPEC)
        if len(raw) < expected:
            return "E01"
        regs = self._target.read_registers()
        offset = 0
        for name, size in EZ80_GDB_REG_SPEC:
            val = int.from_bytes(raw[offset : offset + size], "little")
            offset += size
            if name == "af":
                f_byte = val & 0xFF
                a_byte = (val >> 8) & 0xFF
                val = (regs.mbase << 16) | (f_byte << 8) | a_byte
            self._target.write_register(name, val)
        return "OK"

    def _handle_read_mem(self, arg: str) -> str:
        addr_hex, len_hex = arg.split(",", 1)
        addr = int(addr_hex, 16)
        length = int(len_hex, 16)
        return self._target.read_memory(addr, length).hex()

    def _handle_write_mem_hex(self, arg: str) -> str:
        header, data_hex = arg.split(":", 1)
        addr_hex, _len_hex = header.split(",", 1)
        addr = int(addr_hex, 16)
        self._target.write_memory(addr, bytes.fromhex(data_hex))
        return "OK"

    def _handle_write_mem_bin(self, arg: bytes) -> str:
        colon = arg.index(b":")
        header = arg[:colon].decode("ascii")
        addr_hex, _len_hex = header.split(",", 1)
        addr = int(addr_hex, 16)
        data = unescape_rsp_binary(arg[colon + 1 :])
        self._target.write_memory(addr, data)
        return "OK"

    def _handle_continue(
        self,
        *,
        interrupt_check: Optional[Callable[[], bool]] = None,
    ) -> str:
        self._target.go()
        status = self._target.wait_halt(
            timeout_s=None,
            poll_interval_s=0.02,
            stop_check=interrupt_check,
        )
        if status is None:
            # Aborted early by Ctrl-C from GDB client; force ZDI halt.
            self._target.halt()
            return SIGINT_REPLY
        return SIGTRAP_REPLY

    def _handle_insert_breakpoint(self, arg: str) -> str:
        parts = arg.split(",")
        bp_type = int(parts[0], 16)
        addr = int(parts[1], 16)
        # Support type 1 (hardware breakpoint) and map type 0 (software) to hardware
        # slot as well since ZDI provides 4 native hardware match slots.
        if bp_type not in (0, 1):
            return ""
        if addr in self._addr_to_slot:
            return "OK"
        free_slots = [s for s in range(4) if s not in self._addr_to_slot.values()]
        if not free_slots:
            return "E0E"
        slot = free_slots[0]
        self._target.set_breakpoint(slot, addr)
        self._addr_to_slot[addr] = slot
        return "OK"

    def _handle_remove_breakpoint(self, arg: str) -> str:
        parts = arg.split(",")
        bp_type = int(parts[0], 16)
        addr = int(parts[1], 16)
        if bp_type not in (0, 1):
            return ""
        slot = self._addr_to_slot.pop(addr, None)
        if slot is not None:
            self._target.clear_breakpoint(slot)
        return "OK"

    def _handle_monitor(self, cmd_hex: str) -> str:
        """Handle GDB ``monitor <cmd>`` (``qRcmd``) board-agnostic utility commands."""
        command = bytes.fromhex(cmd_hex).decode("ascii", errors="replace").strip()
        tokens = command.split()
        if not tokens:
            return self._mon_reply("Usage: reset | id | status | regs | io-read <p> | io-write <p> <v>\n")

        op = tokens[0].lower()
        if op == "reset":
            self._target.connect(reset=True)
            self._addr_to_slot.clear()
            return self._mon_reply("Target reset and halted.\n")
        if op == "id":
            dev_id = self._target.read_device_id()
            return self._mon_reply(
                f"{dev_id.family_name} (ID=0x{dev_id.product_id:04X}, Rev=0x{dev_id.revision:02X})\n"
            )
        if op == "status":
            st = self._target.read_status()
            return self._mon_reply(
                f"ZDI_STAT=0x{st.raw:02X} ACTIVE={int(st.zdi_active)} ADL={int(st.adl)}\n"
            )
        if op == "regs":
            return self._mon_reply(self._target.read_registers().format_table() + "\n")
        if op == "io-read" and len(tokens) == 2:
            port = int(tokens[1], 0)
            val = self._target.read_io(port)
            return self._mon_reply(f"IO[0x{port:02X}] = 0x{val:02X}\n")
        if op == "io-write" and len(tokens) == 3:
            port = int(tokens[1], 0)
            val = int(tokens[2], 0)
            self._target.write_io(port, val)
            return self._mon_reply(f"IO[0x{port:02X}] <- 0x{val:02X}\n")
        return self._mon_reply(f"Unknown monitor command: {command}\n")

    @staticmethod
    def _mon_reply(text: str) -> str:
        return text.encode("ascii").hex()


class GdbRspServer:
    """TCP server speaking GDB Remote Serial Protocol on top of ``Ez80ZdiTarget``."""

    def __init__(
        self,
        target: Ez80ZdiTarget,
        host: str = "127.0.0.1",
        port: int = 3333,
    ) -> None:
        self._target = target
        self._host = host
        self._port = port

    def serve_forever(self) -> None:
        """Listen on ``(host, port)`` and serve GDB client sessions until interrupted."""
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as srv:
            srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            srv.bind((self._host, self._port))
            srv.listen(1)
            print(
                f"zilog-smartcable GDB RSP server listening on {self._host}:{self._port} "
                "(Ctrl-C to exit)"
            )
            while True:
                conn, addr = srv.accept()
                print(f"GDB client connected from {addr[0]}:{addr[1]}")
                with conn:
                    self._serve_client(conn)
                print("GDB client disconnected.")

    def _serve_client(self, conn: socket.socket) -> None:
        handler = GdbRspHandler(self._target)
        rx_buf = bytearray()

        def has_ctrl_c() -> bool:
            readable, _, _ = select.select([conn], [], [], 0.0)
            if not readable:
                return False
            chunk = conn.recv(64)
            if not chunk:
                return True
            if 0x03 in chunk:
                return True
            rx_buf.extend(chunk)
            return False

        while not handler.should_detach:
            pkt = self._read_packet(conn, rx_buf, handler)
            if pkt is None:
                break
            if pkt == b"\x03":
                self._target.halt()
                conn.sendall(encode_rsp_packet(SIGINT_REPLY))
                continue

            reply = handler.handle_packet(pkt, interrupt_check=has_ctrl_c)
            conn.sendall(encode_rsp_packet(reply))

    @staticmethod
    def _read_packet(
        conn: socket.socket,
        rx_buf: bytearray,
        handler: GdbRspHandler,
    ) -> Optional[bytes]:
        while True:
            # Strip leading ACKs/NAKs.
            while rx_buf and rx_buf[0] in (ord("+"), ord("-")):
                del rx_buf[0]

            if rx_buf and rx_buf[0] == 0x03:
                del rx_buf[0]
                return b"\x03"

            start = rx_buf.find(b"$")
            if start != -1:
                if start > 0:
                    del rx_buf[:start]
                end = rx_buf.find(b"#", 1)
                if end != -1 and len(rx_buf) >= end + 3:
                    payload = bytes(rx_buf[1:end])
                    chk_hex = bytes(rx_buf[end + 1 : end + 3])
                    del rx_buf[: end + 3]
                    try:
                        expected_cc = int(chk_hex.decode("ascii"), 16)
                    except (UnicodeDecodeError, ValueError):
                        expected_cc = -1
                    if expected_cc == rsp_checksum(payload):
                        if not handler.no_ack_mode:
                            conn.sendall(b"+")
                        return payload
                    if not handler.no_ack_mode:
                        conn.sendall(b"-")
                    continue

            chunk = conn.recv(4096)
            if not chunk:
                return None
            rx_buf.extend(chunk)
