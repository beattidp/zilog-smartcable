# Feature 04: Adaptive Cable-Buffer Transfers & Batched I/O (`v0.3.1`)

## Overview

Eliminates the ~10× upload bottleneck identified during PlatformIO (`eZ80-PlatformIO/platform-zilog_ez80`) integration by parsing each Smart Cable's advertised TX/RX buffer sizes from `.#$`, raising default memory chunk sizes with automatic downward clamping for smaller-buffer cables, hoisting `PC`/`ADL` save/restore outside chunk loops, and batching multi-port I/O writes (`write_io_batch`).

## Changes

- **`zilog_smartcable/protocol.py`**:
  - `CableCapabilities.from_bytes()` decodes big-endian `tx_buffer_size` (`data[3:5]`) and `rx_buffer_size` (`data[5:7]`) from `.#$` (with a safe 512 B fallback if shorter than 7 bytes).
- **`zilog_smartcable/targets/ez80_zdi.py`**:
  - Raised defaults to `DEFAULT_WRITE_CHUNK_BYTES = 4096` (max `7168`) and `DEFAULT_READ_CHUNK_BYTES = 2048` (max `3584`).
  - `connect()` calls `_adapt_chunk_sizes(caps)`, clamping `write_chunk_bytes <= tx_buffer_size - 256` and `read_chunk_bytes <= (rx_buffer_size - 64) // 2` so smaller-buffer cables never overflow.
  - Hoisted `PC`/`ADL` save to chunk 0 and restore to the final chunk in `read_memory()` and `write_memory()`.
  - Added `write_io_batch(writes)` to execute multiple `(port, value)` `OUT0` writes in a single USB script.

## Live eZ80L92 Benchmark (16 KB SRAM)

- **8× `CS0–CS1` init (`write_io_batch`):** `769 ms` → **`204 ms`** (3.8× faster)
- **16 KB write:** `~10.0 s` (`1.60 KB/s`) → **`408 ms` (`39.17 KB/s`)** (**24.5× faster**)
- **16 KB verify:** `~10.8 s` (`1.48 KB/s`) → **`1.65 s` (`9.69 KB/s`)** (**6.5× faster**)
- **16 KB write + verify total:** `~20.8 s` → **`2.06 s`** (**10.1× faster**)
- **Unit Tests:** 27/27 passing (`pytest -v`), including smaller-buffer clamping (`1024 B TX / 512 B RX`) and `write_io_batch` tests.
