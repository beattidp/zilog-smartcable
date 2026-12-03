# Project State (`zilog-smartcable`)

## Current Goal
**Phase 4 (`Z8 Encore!` 1-wire OCD):** Decode Z8 Encore! 1-wire `DBG` mode and on-chip Flash programming from `../zilog-tools/captures/z8encore/*.pcap`, then implement `Z8EncoreOcdTarget` (`zilog_smartcable/targets/z8_encore_ocd.py`) alongside multi-cable (`--serial`) support.

## Completed Recently
- Completed and tagged **Phase 1 (`v0.1.0`)** and **Phase 2 (`v0.2.0`, HEAD `f97590d`)**:
  - Board-agnostic `Ez80ZdiTarget` (`connect`, `disconnect`, `read_device_id`, `read_status`, `halt`, `step`, `go`, `read_registers`, `write_register`, `set_adl`, `read_memory` with prefetch fix, `write_memory` with verify, `stuff_instruction`, `read_io`, `write_io`).
  - Inline RLE response decoder in `protocol.py`, `.bin`/Intel `.hex` loaders in `formats.py`, full CLI, `doc/user-guide.md`, and 20/20 unit tests passing.
  - Verified live on eZ80L92 hardware (`IO R/W`, `REG R/W`, 260-byte multi-chunk SRAM `write_memory(verify=True)` + restore).

## In Progress / Blockers
- Waiting on Z8 Encore! `usbmon` captures in `../zilog-tools/captures/z8encore/` (see `../zilog-tools/doc/plans/2026-12-03_z8-encore-capture-plan.md`).

## Exact Next Step
Once `../zilog-tools/captures/z8encore/*.pcap` arrive, dissect them to map Z8 Encore! `RED` mode, OCD commands, and Flash programming, document in `doc/specification.md`, and implement `zilog_smartcable/targets/z8_encore_ocd.py`.

## Active Files
- `zilog_smartcable/targets/base.py`
- `zilog_smartcable/targets/ez80_zdi.py`
- `zilog_smartcable/protocol.py`
- `doc/specification.md`
- `../zilog-tools/doc/plans/2026-12-03_z8-encore-capture-plan.md`
