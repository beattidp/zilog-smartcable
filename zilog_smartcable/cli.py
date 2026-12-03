"""Command-line interface for ``zilog-smartcable`` (Phase 1: discovery & eZ80 ZDI).

All target commands accept ``--serial``, ``--bus``, and ``--address`` so multiple
attached Zilog USB Smart Cables can be addressed deterministically.
"""

from __future__ import annotations

import argparse
import sys
from typing import Optional, Sequence

from zilog_smartcable.exceptions import SmartCableError
from zilog_smartcable.protocol import SmartCableSession
from zilog_smartcable.targets.ez80_zdi import Ez80ZdiTarget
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

    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("list", help="List all attached Zilog USB Smart Cables (04e3:0001).")
    sub.add_parser("info", help="Query cable firmware version, capabilities, and status.")

    id_cmd = sub.add_parser("id", help="Connect to eZ80 target and read ZDI silicon ID.")
    id_cmd.add_argument(
        "--no-reset",
        action="store_true",
        help="Attach without asserting ZDI_RESET.",
    )

    status_cmd = sub.add_parser("status", help="Read eZ80 ZDI_STAT flags.")
    status_cmd.add_argument("--no-reset", action="store_true")

    regs_cmd = sub.add_parser("regs", help="Connect and dump primary eZ80 CPU registers.")
    regs_cmd.add_argument("--no-reset", action="store_true")

    read_cmd = sub.add_parser("read", help="Read a block of eZ80 memory and print a hex dump.")
    read_cmd.add_argument(
        "addr",
        type=_parse_int,
        help="Start 24-bit address (e.g. 0x000000).",
    )
    read_cmd.add_argument(
        "length",
        type=_parse_int,
        help="Number of bytes to read (e.g. 64 or 0x100).",
    )
    read_cmd.add_argument("--no-reset", action="store_true")

    step_cmd = sub.add_parser("step", help="Single-step N eZ80 instructions and print PC.")
    step_cmd.add_argument(
        "-n",
        "--count",
        type=int,
        default=1,
        help="Number of instructions to single-step (default: 1).",
    )
    step_cmd.add_argument("--no-reset", action="store_true")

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

        reset_flag = not getattr(args, "no_reset", False)
        with _open_session(args) as session:
            target = Ez80ZdiTarget(session)
            status = target.connect(reset=reset_flag)
            try:
                if args.command == "id":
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
                elif args.command == "read":
                    data = target.read_memory(args.addr, args.length)
                    print(_format_hexdump(args.addr, data))
                elif args.command == "step":
                    for i in range(1, args.count + 1):
                        pc = target.step()
                        print(f"Step {i}: PC=0x{pc:06X}")
            finally:
                target.disconnect()
        return 0
    except SmartCableError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
