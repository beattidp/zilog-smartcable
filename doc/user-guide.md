# `zilog-smartcable` User Guide

Native Linux userspace driver and CLI for the **Zilog USB Smart Cable** (`04e3:0001`).

> **Architecture Note:** `zilog-smartcable` is intentionally **board- and memory-map-agnostic**. It provides clean silicon-level ZDI primitives (memory R/W, I/O R/W, register R/W, image load/verify, step/go/halt). Board-specific chip-select (`CS0–CS3`) setup, memory maps, and external flash algorithms belong in a higher-level system context layer (such as a PlatformIO board definition or project script) that calls down into this driver.

---

## 1. Linux Installation & `udev` Setup

1. **Install the `udev` rule** (numbered `70-` so `systemd-udevd` processes `TAG+="uaccess"` before `73-seat-late.rules`, plus `GROUP="plugdev"` for SSH/non-seat sessions):
   ```bash
   sudo cp udev/70-zilog-smartcable.rules /etc/udev/rules.d/
   sudo udevadm control --reload-rules
   sudo udevadm trigger --subsystem-match=usb --attr-match=idVendor=04e3
   ```
2. **Activate the virtual environment and install dependencies:**
   ```bash
   pyenv activate zilog-smartcable
   pip install -r requirements.txt
   # Optional: install the `zilog-smartcable` console script in editable mode
   pip install -e .
   ```

---

## 2. Multi-Cable Selection (`--serial`)

When more than one Zilog USB Smart Cable is attached (e.g., an eZ80 master and a Z8 Encore! slave), run `list` to view each cable’s unique USB `iSerial`:

```bash
python -m zilog_smartcable list
```

Pass `--serial <SERIAL>` (or `--bus <B> --address <A>`) before any subcommand:

```bash
python -m zilog_smartcable --serial 101202-000F id
```

---

## 3. CLI Reference

> **Non-destructive by default:** All target commands attach without asserting `ZDI_RESET` so inspecting registers, memory, or I/O ports does not disturb a running program or reset `CS0–CS3`. Pass `--reset` (or run `zilog-smartcable reset`) when you explicitly want to reset the CPU (`--no-reset` is still accepted as a compatibility alias).

| Command | Description |
| :--- | :--- |
| `list` | List all attached `04e3:0001` cables with bus, device, `iSerial`, and endpoints. |
| `info` | Query cable firmware revision, capabilities (`0102FF20002000`), and status (`REC`). |
| `reset` | Assert `ZDI_RESET` on the eZ80 target and leave it halted. |
| `id [--reset]` | Connect to eZ80 over ZDI and print silicon family, ID, and revision. |
| `status [--reset]` | Read `ZDI_STAT` flags (`ACTIVE`, `HALT_SLP`, `ADL`, `MADL`, `IEF1`). |
| `regs [--reset]` | Dump `PC`, `AF`/`MBASE`, `BC`, `DE`, `HL`, `IX`, `IY`, `SPL`, `SPS`, and `ADL` mode. |
| `set-reg <reg> <val>` | Write a named register (`af`, `bc`, `de`, `hl`, `ix`, `iy`, `sp`, `spl`, `sps`, `pc`). |
| `read <addr> <len>` | Read `<len>` bytes from 24-bit `<addr>` and print a hex/ASCII dump. |
| `write <addr> <hex> [--verify]` | Write raw hex bytes to `<addr>` via `ZDI_WR_MEM` (`0x30`). |
| `load <file> [--base A] [--verify] [--entry PC] [--run]` | Load an Intel `.hex`/`.ihx` or raw `.bin` image into memory. |
| `verify <file> [--base A]` | Compare target memory against a `.hex` or `.bin` image. |
| `io-read <port>` | Read one byte from eZ80 I/O port `0x00..0xFF` (`IN0 A, (port)`). |
| `io-write <port> <val>` | Write one byte to eZ80 I/O port `0x00..0xFF` (`OUT0 (port), A`). |
| `step [-n N]` | Single-step `N` instructions and print the resulting 24-bit `PC`. |
| `go [--entry PC]` | Release `BRK_NEXT` to resume target execution (preserving armed breakpoints). |
| `gdbserver [--host H] [--port P]` | Start a GDB RSP TCP server (`127.0.0.1:3333`) for `ez80-gdb` / PlatformIO. |

---

## 4. Python API Example (Board Context Calling Into `Ez80ZdiTarget`)

```python
from zilog_smartcable import (
    Ez80ZdiTarget,
    PyUsbCableTransport,
    SmartCableSession,
    load_image,
)

with SmartCableSession(PyUsbCableTransport(serial="101202-000F")) as session:
    target = Ez80ZdiTarget(session)
    target.connect(reset=True)
    try:
        # Higher-level board context configures chip selects (e.g., CS1 SRAM):
        target.write_io(0xAB, 0x00)  # CS1_LBR
        target.write_io(0xAC, 0x07)  # CS1_UBR
        target.write_io(0xAD, 0x28)  # CS1_CTL
        target.write_io(0xF1, 0x02)  # CS1_BMC

        # Load an Intel HEX image produced by eZ80 binutils and verify:
        image = load_image("build/firmware.hex")
        for seg in image.segments:
            target.write_memory(seg.address, seg.data, verify=True)

        target.write_register("pc", image.entry_point or 0x000000)
        target.go()
    finally:
        target.disconnect()
```

---

## 5. `eZ80 binutils` & PlatformIO Integration

### Makefile Snippet (`eZ80 binutils`)
```makefile
firmware.hex: firmware.elf
	ez80-objcopy -O ihex $< $@

upload: firmware.hex
	python -m zilog_smartcable load $< --no-reset --verify --run
```

### PlatformIO (`platformio.ini` Custom Upload & GDB Debug Server)
```ini
[env:ez80l92]
upload_protocol = custom
upload_command = python -m zilog_smartcable load $SOURCE --no-reset --verify --run

debug_tool = custom
debug_port = localhost:3333
debug_server =
    python
    -m
    zilog_smartcable
    gdbserver
    --port
    3333
```

### GDB `monitor` Commands (`qRcmd`)
Inside `ez80-gdb` / `z80-gdb` connected via `target remote localhost:3333`:
```gdb
monitor id
monitor status
monitor regs
monitor io-read 0xAD
monitor io-write 0xAD 0x28
monitor reset
```
*(In a full PlatformIO platform package, the board manifest supplies processor/memory-map/CS initialization before invoking `load` or starting a debug session.)*
