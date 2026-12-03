# zilog-smartcable

Native Linux userspace driver and CLI for the **Zilog USB Smart Cable** (`04e3:0001`), supporting **eZ80** (2-wire ZDI, starting with eZ80L92 and `eZ80 binutils` workflows) with **Z8 Encore!** (1-wire OCD) and multi-cable (`iSerial`) orchestration planned.

> **Current Milestone:** Phase 1 (`v0.1.0`) — USB transport, Smart Cable framing/session, `udev` rule, and read-only/single-step eZ80 ZDI CLI.

## Setup (Linux)

1. **Install the `udev` rule (for non-root USB access):**
   ```bash
   sudo cp udev/70-zilog-smartcable.rules /etc/udev/rules.d/
   sudo udevadm control --reload-rules
   sudo udevadm trigger --subsystem-match=usb --attr-match=idVendor=04e3
   ```
   *(Unplug and replug the cable once if it was already attached.)*

2. **Activate the `pyenv` virtual environment and install dependencies:**
   ```bash
   pyenv activate zilog-smartcable
   pip install -r requirements.txt
   ```

## Quickstart CLI

```bash
# List all connected Zilog USB Smart Cables (shows iSerial for multi-cable setups)
python -m zilog_smartcable list

# Query Smart Cable firmware version, capabilities, and status
python -m zilog_smartcable info

# Connect to eZ80 target and read ZDI silicon ID (use --serial <ID> if multiple cables)
python -m zilog_smartcable id

# Dump CPU registers, read memory, or single-step
python -m zilog_smartcable regs
python -m zilog_smartcable read 0x000000 64
python -m zilog_smartcable step -n 3
```

## Documentation

- **Architecture & Implementation Plan:** [doc/plans/2026-12-02_architecture-and-implementation-plan.md](doc/plans/2026-12-02_architecture-and-implementation-plan.md)
- **Protocol Specification:** [doc/specification.md](doc/specification.md)
- **Feature Reference:** [doc/features/01_transport-protocol-and-ez80-readonly.md](doc/features/01_transport-protocol-and-ez80-readonly.md)
- **User Guide:** `doc/user-guide.md` *(slated for Phase 2 alongside SRAM load/run & `eZ80 binutils` Makefile examples)*
- **Session Worklogs:** [doc/worklogs/](doc/worklogs/)
