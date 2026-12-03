# Project State (`zilog-smartcable`)

## Current Goal
Begin Phase 2 (`v0.2.0`): implement `write_memory()` (`ZDI_WR_MEM = 0x30`), `stuff_instruction()` / `write_io()` / `read_io()`, `Ez80BoardProfile` (JSON + built-in `ez80l92-dev` preset), `.bin`/Intel `.hex` loaders, CLI `load`/`run`/`verify` commands, and `doc/user-guide.md`.

## Completed Recently
- Fixed `udev` rule ordering (`99-` -> `70-zilog-smartcable.rules` + `MODE="0660", GROUP="plugdev", TAG+="uaccess"`) and verified non-root USB access.
- Discovered and implemented the Smart Cable's inline Run-Length Encoding (RLE) response decoder (`0x01..0x0F`, `0x81`, `0x82` big-endian) in `zilog_smartcable/protocol.py` with regression tests in `tests/test_protocol.py` and updated `doc/specification.md`.
- Verified **all Phase 1 CLI commands live on real eZ80L92 hardware** (`info`, `id`, `status`, `regs`, `read 0x000000 32`, `step -n 3`) and 13/13 unit tests passing (`pytest -v`).

## In Progress / Blockers
- None. Phase 1 is verified end-to-end on live hardware.

## Exact Next Step
Implement Phase 2 (`zilog_smartcable/targets/ez80_board.py`, `write_memory`/`stuff_instruction`/`write_io` in `ez80_zdi.py`, `zilog_smartcable/formats.py`, CLI `load`/`run`/`verify`, unit tests, and live SRAM write/readback test on the eZ80L92).

## Active Files
- `zilog_smartcable/protocol.py`
- `zilog_smartcable/targets/ez80_zdi.py`
- `zilog_smartcable/cli.py`
- `doc/specification.md`
- `doc/plans/2026-12-02_architecture-and-implementation-plan.md`
