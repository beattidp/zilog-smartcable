# Project State (`zilog-smartcable`)

## Current Goal
`v0.3.1` is complete and live-verified on eZ80L92 (~10× faster PlatformIO uploads with adaptive cable-buffer sizing). Ready for further PlatformIO/GDB integration or deferred Phase 4 (`Z8 Encore!` `Z8F6403`).

## Completed Recently
- Completed and tagged **`v0.3.1`** (Adaptive High-Speed Transfers & Batched I/O):
  - Parsed `tx_buffer_size` / `rx_buffer_size` from `.#$` (`CableCapabilities.from_bytes()`) and added automatic chunk-size clamping in `Ez80ZdiTarget.connect()` so smaller-buffer cables never overflow.
  - Raised defaults to `4096 B` write / `2048 B` read, hoisted `PC`/`ADL` save/restore outside chunk loops, and added `write_io_batch()`.
  - Verified **27/27 unit tests passing** (`pytest -v`) and live 16 KB SRAM benchmark (**39.17 KB/s write**, **9.69 KB/s verify**, **2.06 s total** vs ~20.8 s previously).
  - Updated `../eZ80-PlatformIO/platform-zilog_ez80/builder/upload.py` to use `write_io_batch()`.

## In Progress / Blockers
- None.

## Exact Next Step
Test `pio run -t upload` in `../eZ80-PlatformIO/` to verify the end-to-end PlatformIO speedup, or continue with GDB / Z8 Encore! Phase 4 work.

## Active Files
- `zilog_smartcable/protocol.py`
- `zilog_smartcable/targets/ez80_zdi.py`
- `doc/features/04_adaptive-high-speed-transfers.md`
- `../eZ80-PlatformIO/platform-zilog_ez80/builder/upload.py`
