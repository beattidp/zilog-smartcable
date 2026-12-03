# Worklog — 2026-12-03

## 02:27–02:34 MST — Completed Phase 2 (`v0.2.0`): Board-Agnostic eZ80 ZDI Write/IO/Control Primitives & Image Loaders

- **Date:** 2026-12-03
- **Time:** 02:34 MST
- **Agent:** Antigravity
- **User:** `beattidp`

### Architectural Refinement
- Confirmed that `zilog-smartcable` must remain strictly board- and memory-map-agnostic; target processor selection, memory maps, and chip-select (`CS0–CS3`) policy belong in a higher-level system/PlatformIO context layer.

### Bug Fixed During Live SRAM Probe
- **Symptom:** Initial live probe of `R30=[0:8]` (`ZDI_WR_MEM`) followed by Phase 1 `read_memory()` showed byte 0 returning a stale byte while bytes 1..7 matched `test_pat[1..7]`.
- **Root Cause:** eZ80 `ZDI_RD_MEM` (`0x20`) is pipelined—the first byte shifted out after writing `PC` (`ZDI_RW_CTL=0x87`) is a stale dummy byte, and subsequent reads return `mem[PC+1], mem[PC+2], ...` (matching ZDS II's `PC=0xFFFFFF` prefetch in `02_zds_connect.pcap`).
- **Fix:** Updated `Ez80ZdiTarget.read_memory()` to set `PC = (cursor - 1) & 0xFFFFFF`, read `chunk_len + 1` bytes, and discard byte `0`. Added regression test `test_step_and_read_memory_discards_zdi_dummy_prefetch_byte`.

### Summary of Deliverables
- Implemented `write_memory(verify=...)`, `write_register()`, `set_adl()`, `stuff_instruction()`, `write_io()`, `read_io()`, and `go()` in `zilog_smartcable/targets/ez80_zdi.py`.
- Implemented `.bin` and Intel `.hex` (record types `00`–`05`, 24-bit Extended Linear Address `04`, checksum validation, segment coalescing) in `zilog_smartcable/formats.py`.
- Expanded `zilog_smartcable/cli.py` with `write`, `load`, `verify`, `io-read`, `io-write`, `set-reg`, and `go`.
- Verified **20/20 unit tests** passing (`pytest -v`) and **live eZ80L92 verification** (`IO R/W`, `REG R/W`, 260-byte multi-chunk `write_memory(verify=True)` + restore).
- Authored `doc/user-guide.md`, `doc/features/02_ez80-write-io-and-image-loader.md`, updated `doc/specification.md`, `README.md`, and `STATE.md`, committed on `main`, and tagged `v0.2.0`.

## 10:14–10:24 MST — Completed Phase 3 (`v0.3.0`): Hardware Breakpoints & GDB RSP Server

- **Date:** 2026-12-03
- **Time:** 10:24 MST
- **Agent:** Antigravity
- **User:** `beattidp`

### Summary
- Cross-checked `ZDI_BRK_CTL` (`0x10`) bitfield layout against `eZ80L92_ps0130.pdf` Table 93 (`BRK_NEXT`, `BRK_ADDR3..0`, `IGN_LOW_1..0`, `SINGLE_STEP`).
- Implemented `ZdiBrkCtlBit`, `HardwareBreakpoint`, `set_breakpoint()`, `clear_breakpoint()`, `clear_all_breakpoints()`, `wait_halt()`, and breakpoint-preserving `go()`/`halt()` in `zilog_smartcable/targets/ez80_zdi.py`.
- Implemented GDB Remote Serial Protocol (RSP) handler and TCP server in `zilog_smartcable/gdb_server.py` and added `zilog-smartcable gdbserver` to `cli.py`.
- Added unit tests in `tests/test_ez80_zdi.py` and `tests/test_gdb_server.py` (**24/24 passing** via `pytest -v`).
- Verified live hardware breakpoint hit on eZ80L92 SRAM (`0x001003`, `ZDI_STAT=0x90`) + cleanup/restore.
- Authored `doc/features/03_breakpoints-and-gdb-rsp.md`, updated `doc/user-guide.md`, `README.md`, and `STATE.md`, committed on `main`, and tagged `v0.3.0`.

