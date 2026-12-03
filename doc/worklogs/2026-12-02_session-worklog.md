# Worklog — 2026-12-02

## 18:54 MST — Initial Architecture Plan, Specification & Repo Documentation

- **Date:** 2026-12-02
- **Time:** 18:54 MST
- **Agent:** Antigravity
- **User:** `beattidp`

### Summary
- Verified `zilog-smartcable` `pyenv` virtualenv (`Python 3.13.1`, `.python-version` = `zilog-smartcable`).
- Authored [2026-12-02_architecture-and-implementation-plan.md](../plans/2026-12-02_architecture-and-implementation-plan.md) detailing the layered OOP userspace driver architecture, phased milestones (`v0.1.0`–`v0.4.0`), testing strategy, and open decisions for operator review.
- Initialized [specification.md](../specification.md) (v0.1) with the decoded `04e3:0001` USB framing, embedded script language, cable registers, and PS0130-verified eZ80L92 ZDI register map.
- Populated initial [README.md](../../README.md) with project scope and documentation links.
- Committed initial documentation baseline to `main`.

## 19:02 MST — Recorded Design Decisions #1 and #3; Explained Board Profile Format

- **Date:** 2026-12-02
- **Time:** 19:02 MST
- **Agent:** Antigravity
- **User:** `beattidp`

### Summary
- Recorded operator decisions in [2026-12-02_architecture-and-implementation-plan.md](../plans/2026-12-02_architecture-and-implementation-plan.md): track `STATE.md` in Git (do not gitignore) and validate `ZDI_WR_MEM` (`R30`) directly against the attached eZ80L92 board's SRAM.
- Explained the Board Profile concept using the exact `CS0–CS3` / `BMC` / `SPL` / `SPS` register values observed in packet `#38` of `02_zds_connect.pcap`.

## 19:57–20:03 MST — Completed Phase 1 (`v0.1.0`) Implementation & Tests

- **Date:** 2026-12-02
- **Time:** 20:03 MST
- **Agent:** Antigravity
- **User:** `beattidp`

### Summary
- Installed `pyusb>=1.3.1` and `pytest>=9.2.0` into the `zilog-smartcable` `pyenv` virtualenv and refreshed `requirements.txt` with `>=` constraints.
- Implemented Phase 1 modules (`exceptions.py`, `transport.py`, `protocol.py`, `targets/base.py`, `targets/ez80_zdi.py`, `cli.py`, `__main__.py`, `__init__.py`), `pyproject.toml`, `.gitignore` (keeping `STATE.md` tracked), and `udev/99-zilog-smartcable.rules`.
- Added 12 unit tests across `tests/test_transport.py`, `tests/test_protocol.py`, `tests/test_ez80_zdi.py`, and `tests/test_cli.py` — all 12 passing (`pytest -v`).
- Verified live cable enumeration (`python -m zilog_smartcable list`) against Bus 003 Device 012 (`101202-000F`).
- Added `doc/features/01_transport-protocol-and-ez80-readonly.md`, `STATE.md`, updated `README.md` and `doc/plans/2026-12-02_architecture-and-implementation-plan.md`, committed to `main`, and tagged `v0.1.0`.

## 20:34 MST — Bug Fix: udev Rule Priority (`99-` -> `70-`) & `plugdev` Group

- **Date:** 2026-12-02
- **Time:** 20:34 MST
- **Agent:** Antigravity
- **User:** `beattidp`

### Bug & Root Cause
- **Symptom:** `python -m zilog_smartcable info` failed with `EACCES` (`Permission denied`) even after installing `/etc/udev/rules.d/99-zilog-smartcable.rules` and running `udevadm trigger`.
- **Root Cause:** `getfacl /dev/bus/usb/003/012` showed `root:root` (`0664`) with no user ACL. On Ubuntu/systemd, `TAG+="uaccess"` is evaluated by `/lib/udev/rules.d/73-seat-late.rules`; naming our rule `99-` caused it to execute *after* `73-seat-late.rules`, so `uaccess` was never applied.
- **Strategies Considered:** (1) `MODE="0666"` (works everywhere, overly permissive), (2) `70-` with `TAG+="uaccess"` only (fails in non-seat SSH sessions), (3) `70-` with `MODE="0660", GROUP="plugdev", TAG+="uaccess"` (chosen: secure, works for both desktop seats and `plugdev` SSH sessions).
- **Fix:** Renamed `udev/99-zilog-smartcable.rules` to `udev/70-zilog-smartcable.rules`, added `MODE="0660", GROUP="plugdev"`, updated references and unit tests, and verified `pytest -v`.

## 20:40 MST — Recorded PlatformIO + `eZ80 binutils` Long-Term Goal

- **Date:** 2026-12-02
- **Time:** 20:40 MST
- **Agent:** Antigravity
- **User:** `beattidp`

### Summary
- Updated [2026-12-02_architecture-and-implementation-plan.md](../plans/2026-12-02_architecture-and-implementation-plan.md) to capture the ultimate goal of integrating `eZ80 binutils` + `zilog-smartcable` into PlatformIO (`upload_command` for Phase 2 CLI load/run/verify and GDB RSP server for Phase 3 debugging).

## 20:45–20:48 MST — Live Hardware Verification & Bug Fix: Smart Cable Response RLE Decoding

- **Date:** 2026-12-02
- **Time:** 20:48 MST
- **Agent:** Antigravity
- **User:** `beattidp`

### Bug & Root Cause
- **Symptom:** After `70-zilog-smartcable.rules` enabled live USB access, `info`, `id`, and `status` succeeded (`Firmware Rev 1.80`, `eZ80L92 ID=0x0006 Rev=0xAA`), but `regs` failed with `Odd-length hex payload (27 chars)` and `read 0x000000 32` failed with `Non-ASCII bytes ... 0x81`.
- **Root Cause:** The Smart Cable firmware compresses runs of identical bytes inline inside its ASCII-hex response stream using Run-Length Encoding (RLE): `0x01..0x0F` + 2 hex chars for 1–15 repeats, and `0x80|K` + `K`-byte big-endian count + 2 hex chars for ≥16 repeats (`0x81` for 16–255, `0x82` for 256–65535). Our initial captures had high-entropy memory (`34 3F 4B...`) so no RLE tokens appeared until live testing hit repeated `0x55` registers and `0xC9` memory.
- **Fix:** Implemented `decode_rle_hex_payload()` in `zilog_smartcable/protocol.py`, added regression tests in `tests/test_protocol.py` using exact captured RLE frames, updated `doc/specification.md`, and verified `regs`, `read`, and `step` live on the eZ80L92.





