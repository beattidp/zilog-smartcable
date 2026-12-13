"""Command-line interface for ``zilog-smartcable`` (board-agnostic USB Smart Cable & eZ80 ZDI).

All target commands accept ``--serial``, ``--bus``, and ``--address`` so multiple
attached Zilog USB Smart Cables can be addressed deterministically.

Note on layering:
    This CLI exposes board-agnostic silicon debug primitives (memory R/W, I/O R/W,
    register R/W, image load/verify, step/go/halt). Higher-level system/board
    context (memory maps, chip-select initialization, PlatformIO board configs)
    invokes these primitives from above.
"""

from __future__ import annotations

import argparse
from pathlib import Path
import sys
from typing import Optional, Sequence

from zilog_smartcable.exceptions import SmartCableError
from zilog_smartcable.formats import load_image
from zilog_smartcable.gdb_server import GdbRspServer
from zilog_smartcable.protocol import SmartCableSession
from zilog_smartcable.targets.ez80_zdi import WRITABLE_REGISTERS, Ez80ZdiTarget
from zilog_smartcable.transport import PyUsbCableTransport, SmartCableEnumerator


def _parse_int(value: str) -> int:
    """Parse decimal or ``0x``-prefixed hex integer CLI arguments."""
    return int(value, 0)


def _format_hexdump(base_addr: int, data: bytes, width: int = 16) -> str:
    """Format memory bytes with 24-bit eZ80 addresses and ASCII preview."""
    lines: list[str] = []
    for offset in range(0, len(data), width):
        chunk = data[offset : offset + width]
        hex_part = " ".join(f"{b:02X}" for b in chunk)
        ascii_part = "".join(chr(b) if 32 <= b <= 126 else "." for b in chunk)
        addr = (base_addr + offset) & 0xFFFFFF
        lines.append(f"{addr:06X}: {hex_part:<{width * 3 - 1}}  |{ascii_part}|")
    return "\n".join(lines)


def _add_reset_flags(cmd_parser: argparse.ArgumentParser) -> None:
    """Add non-destructive default ``--reset`` / ``--no-reset`` flags to a subcommand.

    Engineering rationale:
        Inspecting a running or already-configured eZ80 (e.g. ``regs``, ``read``,
        ``io-read``, ``status``) must be non-destructive by default so it does not
        assert ``ZDI_RESET`` and wipe ``CS0–CS3`` or SRAM execution state. Callers
        who explicitly want a hardware reset pass ``--reset``; ``--no-reset`` is
        retained as a backwards-compatible alias for the default behavior.
    """
    group = cmd_parser.add_mutually_exclusive_group()
    group.add_argument(
        "--reset",
        dest="reset",
        action="store_true",
        default=False,
        help="Assert ZDI_RESET on connect (default: attach without resetting).",
    )
    group.add_argument(
        "--no-reset",
        dest="reset",
        action="store_false",
        help="Attach without asserting ZDI_RESET (default; kept for compatibility).",
    )


def build_parser() -> argparse.ArgumentParser:
    """Construct the ``zilog-smartcable`` CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="zilog-smartcable",
        description="Native Linux userspace driver CLI for Zilog USB Smart Cables (04e3:0001).",
    )
    parser.add_argument(
        "--serial",
        help="Select a specific USB Smart Cable by its USB iSerial string.",
    )
    parser.add_argument(
        "--bus",
        type=int,
        help="Select a cable by USB bus number.",
    )
    parser.add_argument(
        "--address",
        type=int,
        help="Select a cable by USB device address.",
    )
    parser.add_argument(
        "--f-xtal",
        type=int,
        default=None,
        help="Target crystal/startup clock frequency in Hz (e.g. 5000000 for 5 MHz; computes Smart Cable RFB ZDI clock divider).",
    )

    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("list", help="List all attached Zilog USB Smart Cables (04e3:0001).")
    sub.add_parser("info", help="Query cable firmware version, capabilities, and status.")
    sub.add_parser("reset", help="Assert ZDI_RESET on the eZ80 target and leave it halted.")

    id_cmd = sub.add_parser("id", help="Connect to eZ80 target and read ZDI silicon ID.")
    _add_reset_flags(id_cmd)

    status_cmd = sub.add_parser("status", help="Read eZ80 ZDI_STAT flags.")
    _add_reset_flags(status_cmd)

    regs_cmd = sub.add_parser("regs", help="Connect and dump primary eZ80 CPU registers.")
    _add_reset_flags(regs_cmd)

    set_reg_cmd = sub.add_parser("set-reg", help="Write a named eZ80 CPU register.")
    set_reg_cmd.add_argument(
        "register",
        choices=sorted(WRITABLE_REGISTERS),
        help="Target register name.",
    )
    set_reg_cmd.add_argument(
        "value",
        type=_parse_int,
        help="24-bit (or 16-bit for sps) integer value (e.g. 0x001000).",
    )
    _add_reset_flags(set_reg_cmd)

    read_cmd = sub.add_parser("read", help="Read a block of eZ80 memory and print a hex dump.")
    read_cmd.add_argument("addr", type=_parse_int, help="Start 24-bit address (e.g. 0x000000).")
    read_cmd.add_argument("length", type=_parse_int, help="Number of bytes to read.")
    _add_reset_flags(read_cmd)

    write_cmd = sub.add_parser("write", help="Write hex bytes directly to eZ80 memory.")
    write_cmd.add_argument("addr", type=_parse_int, help="Start 24-bit address (e.g. 0x001000).")
    write_cmd.add_argument("hex_bytes", help="Hex byte string to write (e.g. DEADBEEF).")
    write_cmd.add_argument("--verify", action="store_true", help="Read back and verify.")
    _add_reset_flags(write_cmd)

    load_cmd = sub.add_parser(
        "load",
        help="Load a .hex (Intel HEX) or .bin image into eZ80 memory via ZDI_WR_MEM.",
    )
    load_cmd.add_argument("image", type=Path, help="Path to .hex/.ihx or .bin file.")
    load_cmd.add_argument(
        "--base",
        type=_parse_int,
        default=None,
        help="24-bit base load address (required for raw .bin files).",
    )
    load_cmd.add_argument(
        "--verify",
        action="store_true",
        help="Read back every loaded segment to verify contents.",
    )
    load_cmd.add_argument(
        "--entry",
        type=_parse_int,
        default=None,
        help="Set PC to this 24-bit entry address after loading.",
    )
    load_cmd.add_argument(
        "--run",
        action="store_true",
        help="Release CPU execution (go) after loading.",
    )
    _add_reset_flags(load_cmd)

    verify_cmd = sub.add_parser(
        "verify",
        help="Verify eZ80 memory contents against a .hex or .bin image.",
    )
    verify_cmd.add_argument("image", type=Path, help="Path to .hex/.ihx or .bin file.")
    verify_cmd.add_argument("--base", type=_parse_int, default=None)
    _add_reset_flags(verify_cmd)

    io_read_cmd = sub.add_parser("io-read", help="Read one byte from an eZ80 I/O port (0x00..0xFF).")
    io_read_cmd.add_argument("port", type=_parse_int, help="8-bit I/O port address.")
    _add_reset_flags(io_read_cmd)

    io_write_cmd = sub.add_parser("io-write", help="Write one byte to an eZ80 I/O port (0x00..0xFF).")
    io_write_cmd.add_argument("port", type=_parse_int, help="8-bit I/O port address.")
    io_write_cmd.add_argument("value", type=_parse_int, help="8-bit value to write.")
    _add_reset_flags(io_write_cmd)

    step_cmd = sub.add_parser("step", help="Single-step N eZ80 instructions and print PC.")
    step_cmd.add_argument("-n", "--count", type=int, default=1)
    _add_reset_flags(step_cmd)

    go_cmd = sub.add_parser("go", help="Release the eZ80 CPU from debug halt to run.")
    go_cmd.add_argument("--entry", type=_parse_int, default=None, help="Optional PC to set before running.")
    _add_reset_flags(go_cmd)

    gdb_cmd = sub.add_parser(
        "gdbserver",
        help="Start a GDB Remote Serial Protocol (RSP) TCP server for ez80-gdb / PlatformIO.",
    )
    gdb_cmd.add_argument("--host", default="127.0.0.1", help="Bind address (default: 127.0.0.1).")
    gdb_cmd.add_argument("--port", type=int, default=3333, help="TCP port (default: 3333).")
    _add_reset_flags(gdb_cmd)

    return parser


def _open_session(args: argparse.Namespace) -> SmartCableSession:
    transport = PyUsbCableTransport(
        serial=args.serial,
        bus=args.bus,
        address=args.address,
    )
    return SmartCableSession(transport)


def main(argv: Optional[Sequence[str]] = None) -> int:
    """CLI entry point."""
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        if args.command == "list":
            cables = SmartCableEnumerator().list_cables(
                serial=args.serial,
                bus=args.bus,
                address=args.address,
            )
            if not cables:
                print("No Zilog USB Smart Cables (04e3:0001) found.")
                return 1
            for idx, cable in enumerate(cables):
                if idx > 0:
                    print()
                print(cable.format_report())
            return 0

        if args.command == "info":
            with _open_session(args) as session:
                caps = session.query_capabilities()
                major, minor = session.read_firmware_version()
                cable_stat = session.read_cable_status()
            print(f"Firmware Rev : {major}.{minor:02x}")
            print(f"Capabilities : {caps.raw_hex}")
            print(f"Cable Status : 0x{cable_stat:02X}")
            return 0

        reset_flag = True if args.command == "reset" else bool(getattr(args, "reset", False))
        with _open_session(args) as session:
            target = Ez80ZdiTarget(session, f_xtal=args.f_xtal)
            status = target.connect(reset=reset_flag)
            should_disconnect = True
            try:
                if args.command == "reset":
                    print(f"Target reset and halted (ZDI_STAT=0x{status.raw:02X}).")
                elif args.command == "id":
                    dev_id = target.read_device_id()
                    print(
                        f"Target : {dev_id.family_name} "
                        f"(ID=0x{dev_id.product_id:04X}, Rev=0x{dev_id.revision:02X})"
                    )
                elif args.command == "status":
                    print(
                        f"ZDI_STAT=0x{status.raw:02X}  "
                        f"ACTIVE={int(status.zdi_active)} "
                        f"HALT_SLP={int(status.halt_sleep)} "
                        f"ADL={int(status.adl)} "
                        f"MADL={int(status.madl)} "
                        f"IEF1={int(status.ief1)}"
                    )
                elif args.command == "regs":
                    regs = target.read_registers()
                    print(regs.format_table())
                elif args.command == "set-reg":
                    target.write_register(args.register, args.value)
                    print(f"Wrote {args.register.upper()} = 0x{args.value:06X}")
                elif args.command == "read":
                    data = target.read_memory(args.addr, args.length)
                    print(_format_hexdump(args.addr, data))
                elif args.command == "write":
                    payload = bytes.fromhex(args.hex_bytes)
                    target.write_memory(args.addr, payload, verify=args.verify)
                    suffix = " (verified)" if args.verify else ""
                    print(f"Wrote {len(payload)} bytes at 0x{args.addr:06X}{suffix}")
                elif args.command == "load":
                    img = load_image(args.image, base_address=args.base)
                    for seg in img.segments:
                        target.write_memory(seg.address, seg.data, verify=args.verify)
                        print(
                            f"Loaded {len(seg.data)} bytes at 0x{seg.address:06X}"
                            + (" (verified)" if args.verify else "")
                        )
                    entry = args.entry if args.entry is not None else img.entry_point
                    if entry is not None:
                        target.write_register("pc", entry)
                        print(f"Set PC = 0x{entry:06X}")
                    if args.run:
                        target.go()
                        print("Target running.")
                elif args.command == "verify":
                    img = load_image(args.image, base_address=args.base)
                    for seg in img.segments:
                        actual = target.read_memory(seg.address, len(seg.data))
                        if actual != seg.data:
                            for idx, (exp_b, act_b) in enumerate(zip(seg.data, actual)):
                                if exp_b != act_b:
                                    bad_addr = (seg.address + idx) & 0xFFFFFF
                                    print(
                                        f"Verify FAILED at 0x{bad_addr:06X}: "
                                        f"expected 0x{exp_b:02X}, got 0x{act_b:02X}",
                                        file=sys.stderr,
                                    )
                                    return 1
                    print(
                        f"Verified {img.total_bytes} bytes across "
                        f"{len(img.segments)} segment(s): OK"
                    )
                elif args.command == "io-read":
                    val = target.read_io(args.port)
                    print(f"IO[0x{args.port:02X}] = 0x{val:02X}")
                elif args.command == "io-write":
                    target.write_io(args.port, args.value)
                    print(f"IO[0x{args.port:02X}] <- 0x{args.value:02X}")
                elif args.command == "step":
                    for i in range(1, args.count + 1):
                        pc = target.step()
                        print(f"Step {i}: PC=0x{pc:06X}")
                elif args.command == "go":
                    if args.entry is not None:
                        target.write_register("pc", args.entry)
                        print(f"Set PC = 0x{args.entry:06X}")
                    target.go()
                    print("Target running.")
                elif args.command == "gdbserver":
                    server = GdbRspServer(target, host=args.host, port=args.port)
                    try:
                        server.serve_forever()
                    except KeyboardInterrupt:
                        print("\nGDB RSP server stopped.")
            finally:
                if should_disconnect:
                    target.disconnect()
        return 0
    except (SmartCableError, ValueError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
