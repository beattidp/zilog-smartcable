# Project State (`zilog-smartcable`)

## Current Goal
Phase 3 (`v0.3.0`) is complete and live-verified on the eZ80L92. Ready for next milestone: PlatformIO platform / board-context integration (`eZ80 binutils` + `zilog-smartcable`), or Phase 4 (`Z8 Encore!` 1-wire OCD on `Z8F6403` once `usbmon` captures are available).

## Completed Recently
- Completed and tagged **Phase 3 (`v0.3.0`)**:
  - Cross-checked `ZDI_BRK_CTL` (`0x10`, PS0130 Table 93) and implemented 4-slot hardware breakpoints (`set_breakpoint`, `clear_breakpoint`, `clear_all_breakpoints`), breakpoint-preserving `go()`/`halt()`, and `wait_halt()` in `zilog_smartcable/targets/ez80_zdi.py`.
  - Implemented GDB Remote Serial Protocol (RSP) handler and TCP server (`zilog_smartcable/gdb_server.py`) + `zilog-smartcable gdbserver` CLI command with `hwbreak+`, `QStartNoAckMode+`, async `Ctrl-C` halt, and `monitor` (`qRcmd`) commands.
  - Verified **24/24 unit tests passing** (`pytest -v`) and **live hardware breakpoint hit** on eZ80L92 SRAM (`PC=0x001003`, `ZDI_STAT=0x90`).
  - Updated `doc/features/03_breakpoints-and-gdb-rsp.md`, `doc/user-guide.md`, `README.md`, and `doc/worklogs/2026-12-03_session-worklog.md`.

## In Progress / Blockers
- None.

## Exact Next Step
Either (a) design and prototype the higher-level **System/Board Context & PlatformIO** integration (`eZ80 binutils` build + board memory-map/CS init + `zilog-smartcable` upload/debug), or (b) resume Phase 4 (`Z8 Encore!` `Z8F6403`) once captures can be taken.

## Active Files
- `zilog_smartcable/targets/ez80_zdi.py`
- `zilog_smartcable/gdb_server.py`
- `zilog_smartcable/cli.py`
- `doc/user-guide.md`
- `doc/features/03_breakpoints-and-gdb-rsp.md`
