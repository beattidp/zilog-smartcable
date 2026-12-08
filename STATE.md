# Project State (`zilog-smartcable`)

## Current Goal
`v0.3.1` + non-destructive CLI fix (`7507dbb`) are complete and live-verified on the eZ80L92. Ready for further PlatformIO/GDB debugging workflows or deferred Phase 4 (`Z8 Encore!` `Z8F6403`).

## Completed Recently
- Shipped **`v0.3.1`** (`253fd91`): adaptive cable TX/RX buffer clamping from `.#$`, `4096 B` write / `2048 B` read chunks, hoisted `PC`/`ADL` save/restore, and `write_io_batch()` (**10.1× faster** live 16 KB SRAM upload+verify: `2.06 s` total, `39.17 KB/s` write).
- Fixed CLI default (`7507dbb`): all target commands now attach **non-destructively by default** (`reset=False`), with opt-in `--reset`, dedicated `reset` subcommand, and `--no-reset` kept as alias.
- Verified **28/28 unit tests passing** (`pytest -v`) and updated `../eZ80-PlatformIO/platform-zilog_ez80/builder/upload.py` (`62987f3`, `9d3dfa9`).

## In Progress / Blockers
- None.

## Exact Next Step
Review commit log (`git log --oneline -n 5`) before pushing `v0.3.1` + `7507dbb` upstream, or begin next feature/debugging task.

## Active Files
- `zilog_smartcable/protocol.py`
- `zilog_smartcable/targets/ez80_zdi.py`
- `zilog_smartcable/cli.py`
- `doc/user-guide.md`
- `doc/features/04_adaptive-high-speed-transfers.md`
