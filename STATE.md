# Project State (`zilog-smartcable`)

## Current Goal
Phase 2 (`v0.2.0`) is complete and live-verified on the eZ80L92. Ready for Phase 3 (`v0.3.0`: hardware breakpoints `ZDI_ADDR0..3`, `go`/`halt` polling, and GDB Remote Serial Protocol stub for PlatformIO debugging) or Phase 4 (Z8 Encore! 1-wire OCD capture & backend).

## Completed Recently
- Refined architecture to keep `zilog-smartcable` strictly **board- and memory-map-agnostic** (board/chip-select/memory-map context belongs in a higher layer such as PlatformIO).
- Caught and fixed eZ80 `ZDI_RD_MEM` (`0x20`) prefetch dummy-byte bug (`PC = (addr - 1) & 0xFFFFFF`, read `len + 1`, discard byte 0) with regression test.
- Implemented Phase 2 (`v0.2.0`) in `zilog_smartcable/`:
  - `write_memory()` (`ZDI_WR_MEM = 0x30`), `write_register()`, `set_adl()`, `stuff_instruction()`, `write_io()`, `read_io()`, and `go()` in `targets/ez80_zdi.py`.
  - `.bin` and Intel `.hex` (24-bit Extended Linear Address `04`) loaders in `formats.py`.
  - CLI `write`, `load`, `verify`, `io-read`, `io-write`, `set-reg`, `go` commands.
  - Authored `doc/user-guide.md`, `doc/features/02_ez80-write-io-and-image-loader.md`, and updated `doc/specification.md` & `README.md`.
- Verified **20/20 unit tests passing** (`pytest -v`) and **live eZ80L92 verification** (`IO R/W`, `REG R/W`, 260-byte multi-chunk `MEM W/V` + restore).

## In Progress / Blockers
- None.

## Exact Next Step
Decide next priority: (a) Phase 3 (`v0.3.0` hardware breakpoints + GDB RSP server for PlatformIO), (b) building a higher-level board/memory-map context + PlatformIO integration prototype in `zilog-tools`, or (c) Phase 4 (`Z8 Encore!` `usbmon` capture & 1-wire OCD backend).

## Active Files
- `zilog_smartcable/targets/ez80_zdi.py`
- `zilog_smartcable/formats.py`
- `zilog_smartcable/cli.py`
- `doc/user-guide.md`
- `doc/specification.md`
- `doc/plans/2026-12-02_architecture-and-implementation-plan.md`
