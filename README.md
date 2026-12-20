# zilog-smartcable

Native Linux userspace driver and CLI for the **Zilog USB Smart Cable** (`04e3:0001`), providing board-agnostic **eZ80** (2-wire ZDI) primitives for **`eZ80 binutils`** and **PlatformIO** workflows, with **Z8 Encore!** (1-wire OCD) and multi-cable (`iSerial`) orchestration planned.

> **Current Milestone:** Phase 3 (`v0.3.0`) — Hardware breakpoints (`ZDI_ADDR0..3`), run/halt polling, and GDB Remote Serial Protocol (RSP) server (`gdbserver`) for `ez80-gdb` / PlatformIO, live-verified on eZ80L92.

## Setup (Linux)

1. **Install the `udev` rule (for non-root USB access):**
   ```bash
   sudo cp udev/70-zilog-smartcable.rules /etc/udev/rules.d/
   sudo udevadm control --reload-rules
   sudo udevadm trigger --subsystem-match=usb --attr-match=idVendor=04e3
   ```

2. **Activate the `pyenv` virtual environment and install dependencies:**
   ```bash
   pyenv activate zilog-smartcable
   pip install -r requirements.txt
   ```

## Quickstart CLI

```bash
python -m zilog_smartcable list
python -m zilog_smartcable info
python -m zilog_smartcable id
python -m zilog_smartcable regs
python -m zilog_smartcable read 0x000000 64
python -m zilog_smartcable load build/firmware.hex --verify --run
```

## Documentation

- **User Guide:** [doc/user-guide.md](doc/user-guide.md)
- **Protocol Specification:** [doc/specification.md](doc/specification.md)
- **Architecture & Implementation Plan:** [doc/plans/2026-12-02_architecture-and-implementation-plan.md](doc/plans/2026-12-02_architecture-and-implementation-plan.md)
- **Feature References:** [01_transport-protocol-and-ez80-readonly.md](doc/features/01_transport-protocol-and-ez80-readonly.md), [02_ez80-write-io-and-image-loader.md](doc/features/02_ez80-write-io-and-image-loader.md), [03_breakpoints-and-gdb-rsp.md](doc/features/03_breakpoints-and-gdb-rsp.md)
- **Session Worklogs:** [doc/worklogs/](doc/worklogs/)

---

### Credit where Credit is Due:
The code for this application was developed with [Google Antigravity](https://antigravity.google/).  _Thank you!_
