# Feature 03: eZ80 Hardware Breakpoints & GDB RSP Server (`v0.3.0`)

## Overview

Adds datasheet-verified eZ80 ZDI hardware breakpoint management (`ZDI_ADDR0..3` and `ZDI_BRK_CTL` per PS0130 Table 93), run/halt polling (`wait_halt`), and a TCP **GDB Remote Serial Protocol (RSP)** server (`zilog-smartcable gdbserver`) for `ez80-gdb` / PlatformIO interactive debugging.

## Modules & Additions

- **`zilog_smartcable/targets/ez80_zdi.py`**:
  - `ZdiBrkCtlBit` (`SINGLE_STEP`, `IGN_LOW_0`, `IGN_LOW_1`, `BRK_ADDR0..3`, `BRK_NEXT`) and `HardwareBreakpoint`.
  - `set_breakpoint(slot, address, *, ignore_low=False)`, `clear_breakpoint(slot)`, `clear_all_breakpoints()`, and `breakpoints` property.
  - Updated `go()` and `halt()` to preserve armed breakpoint enable bits (`[6:1]`) in `ZDI_BRK_CTL` (`0x10`) and Smart Cable variable `V04`.
  - `wait_halt(timeout_s=..., poll_interval_s=..., stop_check=...)` polling `ZDI_STAT` bit 7 (`ZDI_ACTIVE`).
- **`zilog_smartcable/gdb_server.py`**:
  - `encode_rsp_packet()`, `rsp_checksum()`, `unescape_rsp_binary()`.
  - `GdbRspHandler`: Handles `?`, `qSupported` (`hwbreak+`, `QStartNoAckMode+`), `QStartNoAckMode`, `qAttached`, `qC`, `qfThreadInfo`/`qsThreadInfo`, `g`/`G`, `p`/`P`, `m`/`M`/`X`, `s`, `c` (with async `Ctrl-C` `0x03` halt), `Z1`/`z1` (4 hardware breakpoint slots on `ZDI_ADDR0..3`), `qRcmd` (`monitor reset | id | status | regs | io-read | io-write`), `D`/`k`.
  - `GdbRspServer`: TCP listener (`--host 127.0.0.1 --port 3333`) with `select`-based async `Ctrl-C` detection during `continue`.
- **`zilog_smartcable/cli.py`**: Added `gdbserver [--host] [--port] [--no-reset]`.

## Verification

- **Unit Tests:** 24/24 tests passing (`pytest -v`), including `test_hardware_breakpoints_and_wait_halt` and `tests/test_gdb_server.py`.
- **Live eZ80L92 Hardware:** Verified loading `NOP; NOP; NOP; NOP; JR -2` at `0x001000`, arming hardware breakpoint slot 0 at `0x001003`, running via `go()`, and catching the exact hardware breakpoint halt (`ZDI_STAT=0x90`, `PC=0x001003`) via `wait_halt()`, followed by SRAM restore.
