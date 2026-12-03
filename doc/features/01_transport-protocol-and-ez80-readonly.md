# Feature 01: USB Transport, Smart Cable Protocol & Read-Only eZ80 ZDI Backend (`v0.1.0`)

## Overview

Implements the foundational native Linux userspace driver for the Zilog USB Smart Cable (`04e3:0001`) and read-only / single-step eZ80 ZDI control without requiring any kernel module.

## Modules

- **`zilog_smartcable/exceptions.py`**: Typed exception hierarchy (`SmartCableError`, `CableNotFoundError`, `CableAccessError`, `CableTransportError`, `CableProtocolError`, `TargetError`).
- **`zilog_smartcable/transport.py`**:
  - `SmartCableEnumerator`: Lists attached `04e3:0001` cables with deterministic `--serial` / `--bus` / `--address` filtering and Linux `sysfs` string fallback when `udev` permissions are missing.
  - `CableTransport` ABC, `PyUsbCableTransport` (handles multi-packet `>512 B` Bulk IN reassembly via the 3-byte length prefix), and `MockCableTransport`.
- **`zilog_smartcable/protocol.py`**:
  - `encode_script_frame()` / `decode_response_frame()` for 3-byte little-endian framing (`EP 0x02 OUT` NUL-terminated script, `EP 0x81 IN` 6-char status + hex payload).
  - `SmartCableSession`: `execute()`, `query_capabilities()`, `read_firmware_version()`, `read_cable_status()`, `configure_zdi_timing()`.
- **`zilog_smartcable/targets/base.py` & `zilog_smartcable/targets/ez80_zdi.py`**:
  - `TargetBackend` ABC and `Ez80ZdiTarget` implementing `connect()`, `disconnect()`, `read_device_id()`, `read_status()`, `halt()`, `read_pc()`, `read_register()`, `read_registers()` (with Z80-mode `MBASE` PC reconstruction), `read_memory()` (chunked via `ZDI_RD_MEM = 0x20`, preserving PC & ADL), and `step()`.
- **`zilog_smartcable/cli.py`**: CLI entry point (`zilog-smartcable` / `python -m zilog_smartcable`) with `list`, `info`, `id`, `status`, `regs`, `read`, and `step`.
- **`udev/99-zilog-smartcable.rules`**: Non-root `TAG+="uaccess"` rule for `04e3:0001`.

## Verification

- 12 unit tests in `tests/` (`test_transport.py`, `test_protocol.py`, `test_ez80_zdi.py`, `test_cli.py`) passing via `pytest -v`.
- Live enumeration verified on host (`Bus 003 Device 012`, serial `101202-000F`, rev `1.80`).
- Live eZ80L92 target test pending operator installing `udev/99-zilog-smartcable.rules` and detaching the cable from the Windows 7 VM.
