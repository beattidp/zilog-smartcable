# Worklog — 2026-12-07

## 16:48–16:57 MST — Performance Optimization (`v0.3.1`): Adaptive Cable-Buffer Transfers & Batched I/O

- **Date:** 2026-12-07
- **Time:** 16:57 MST
- **Agent:** Antigravity
- **User:** `beattidp`

### Root Cause & Benchmark
- Live benchmark on eZ80L92 confirmed `128 B` chunking yielded only `1.60 KB/s` write and `1.48 KB/s` read due to ~96–104 ms fixed per-script overhead (`REA` had no effect on ZDI clock).
- Scaling chunks to `4096 B` write / `2048 B` read increased throughput to **`39.17 KB/s` write (24.5×)** and **`9.69 KB/s` read (6.5×)** — **16 KB write + verify in 2.06 s** (down from ~20.8 s).

### Summary of Changes
- Parsed big-endian `tx_buffer_size` and `rx_buffer_size` from `.#$` in `CableCapabilities.from_bytes()` (`protocol.py`) with 512 B fallback.
- Updated `Ez80ZdiTarget` (`targets/ez80_zdi.py`) with adaptive chunk clamping in `connect()`, hoisted `PC`/`ADL` save/restore across multi-chunk memory transfers, and `write_io_batch()`.
- Added unit tests in `tests/test_protocol.py` and `tests/test_ez80_zdi.py` (**27/27 passing**).
- Updated `../eZ80-PlatformIO/platform-zilog_ez80/builder/upload.py` to use `target.write_io_batch(...)` with fallback to `write_io()`.
- Updated `doc/specification.md`, added `doc/features/04_adaptive-high-speed-transfers.md`, updated `STATE.md`, committed on `main`, and tagged `v0.3.1`.

## 20:39 MST — Bug Fix: Make CLI Target Commands Non-Destructive by Default (`--reset` Opt-In)

- **Date:** 2026-12-07
- **Time:** 20:39 MST
- **Agent:** Antigravity
- **User:** `beattidp`

### Bug & Fix Rationale
- **Symptom:** Running inspection commands (`regs`, `read`, `id`, `io-read`, `status`) without `--no-reset` defaulted to `reset=True`, asserting `ZDI_RESET` (`R11=80`) and wiping `CS0–CS3` and live CPU state.
- **Fix:** Flipped CLI default in `zilog_smartcable/cli.py` to non-destructive attach (`reset=False`), added explicit `--reset` flag and `zilog-smartcable reset` subcommand, retained `--no-reset` as a backwards-compatible alias, and added regression tests in `tests/test_cli.py`.

