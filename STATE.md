# Project State (`zilog-smartcable`)

## Current Goal
Validate Phase 1 (`v0.1.0`) live against the connected eZ80L92 board on native Linux, then begin Phase 2 (`v0.2.0`: `ZDI_WR_MEM` memory writes, `Ez80BoardProfile` JSON + `ez80l92-dev` preset, `.bin`/Intel `.hex` loaders, and `doc/user-guide.md`).

## Completed Recently
- Implemented Phase 1 (`v0.1.0`) native Linux userspace driver:
  - `zilog_smartcable/exceptions.py`, `transport.py`, `protocol.py`, `targets/base.py`, `targets/ez80_zdi.py`, `cli.py`.
  - Added `udev/99-zilog-smartcable.rules` and `pyproject.toml`.
  - Added 12 unit tests in `tests/` (all passing via `pytest -v`).
  - Verified live USB enumeration via `python -m zilog_smartcable list` (`Bus 003 Device 012`, serial `101202-000F`, rev `1.80`).
- Documented Phase 1 in `doc/features/01_transport-protocol-and-ez80-readonly.md`, `doc/specification.md`, `README.md`, and `doc/worklogs/2026-12-02_session-worklog.md`.

## In Progress / Blockers
- Replace `/etc/udev/rules.d/99-zilog-smartcable.rules` with `udev/70-zilog-smartcable.rules` (must be `< 73` so `73-seat-late.rules` applies `uaccess`, plus `GROUP="plugdev", MODE="0660"`), then run live `info`/`id`/`regs`/`read`/`step` smoke tests.

## Exact Next Step
Replace the installed udev rule with `70-zilog-smartcable.rules`, trigger udev, and run:
`python -m zilog_smartcable info && python -m zilog_smartcable id && python -m zilog_smartcable regs`

## Active Files
- `zilog_smartcable/transport.py`
- `zilog_smartcable/protocol.py`
- `zilog_smartcable/targets/ez80_zdi.py`
- `zilog_smartcable/cli.py`
- `doc/plans/2026-12-02_architecture-and-implementation-plan.md`
- `doc/specification.md`
