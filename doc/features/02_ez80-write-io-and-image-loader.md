# Feature 02: Board-Agnostic eZ80 ZDI Write/IO/Control Primitives & Image Loaders (`v0.2.0`)

## Overview

Extends `Ez80ZdiTarget` with full board-agnostic silicon write and control primitives, fixes the eZ80 `ZDI_RD_MEM` (`0x20`) prefetch dummy-byte alignment bug discovered during live SRAM validation, adds `.bin` / Intel `.hex` image loaders for `eZ80 binutils`, and expands the CLI for direct loading, verification, I/O port access, and execution control.

## Key Additions & Fixes

- **Bug Fix — `ZDI_RD_MEM` Prefetch Dummy Byte (`zilog_smartcable/targets/ez80_zdi.py`):**
  - Live eZ80L92 testing confirmed that the first byte shifted out of `ZDI_RD_MEM` (`0x20`) after setting `PC` (`ZDI_RW_CTL=0x87`) is a stale pipeline byte, and subsequent reads return `mem[PC+1], mem[PC+2], ...`.
  - Updated `read_memory()` to set `PC = (cursor - 1) & 0xFFFFFF`, read `chunk_len + 1` bytes, and discard byte `0`. Added regression test in `tests/test_ez80_zdi.py`.
- **New `Ez80ZdiTarget` Primitives:**
  - `write_memory(address, data, *, verify=False)` via inline binary literal `.[]=<len>:<raw>R30=[0:<len>]` (`ZDI_WR_MEM = 0x30`), chunked to 128 B with PC/ADL preservation.
  - `write_register(name, value)` and `set_adl(enabled)`.
  - `stuff_instruction(opcode_bytes)` (1–5 bytes via `ZDI_IS4..IS0`, writing `IS0 = 0x25` last).
  - `write_io(port, value)` (`LD A, val` + `OUT0 (port), A`) and `read_io(port)` (`IN0 A, (port)`), preserving `AF`, `PC`, and `ADL`.
  - `go()` (`V04=V04&7FR10=V04` to clear `BRK_NEXT`).
- **Image Loaders (`zilog_smartcable/formats.py`):**
  - `MemorySegment`, `LoadedImage`, `load_binary()`, `parse_intel_hex()`, `load_intel_hex()`, `load_image()`.
  - Supports Intel HEX record types `00`–`05` including 24-bit Extended Linear Address (`04`), Start Linear Address (`05`), checksum verification, and contiguous segment coalescing.
- **CLI (`zilog_smartcable/cli.py`):**
  - Added `write`, `load`, `verify`, `io-read`, `io-write`, `set-reg`, and `go`.

## Verification

- **Unit Tests:** 20/20 tests passing via `pytest -v`.
- **Live eZ80L92 Hardware:** Verified `write_io`/`read_io` (`CS1 = 00 07 28`), `write_register`/`read_register` (`HL = 0x123456`), and multi-chunk 260-byte `write_memory(verify=True)` + restore on external SRAM (`0x001000`).
