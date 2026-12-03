# Architecture & Implementation Plan: `zilog-smartcable`

- **Date:** 2026-12-02
- **Status:** Proposed — awaiting operator review before implementation begins
- **Target Hardware:** Zilog USB Smart Cable (`VID:PID 04e3:0001`, firmware rev `1.80`, USB 2.0 High-Speed)
- **Primary Target Family (Phase 1–3):** Zilog **eZ80** (starting with **eZ80L92**, no on-chip flash; external memory via `CS0–CS3`), targeting seamless integration with **`eZ80 binutils`** and **PlatformIO** (custom upload tool + future GDB RSP debug server).
- **Future Target Family (Phase 4):** Zilog **Z8 Encore!** (1-wire OCD `DBG`), including simultaneous multi-cable setups (e.g., eZ80 master + Z8 Encore! slave processors).

---

## 1. Design Goals & Constraints

1. **Native Linux Userspace Driver (No Kernel Module):**
   - Communicate directly over `libusb-1.0` (`pyusb`) using `EP 0x02 OUT` and `EP 0x81 IN` with a packaged `udev` rule (`udev/99-zilog-smartcable.rules`) for non-root access.
   - Zero proprietary EP0 control requests or firmware uploads are required (verified via `usbmon` captures).
2. **Multi-Cable Determinism:**
   - Every cable is uniquely identified by its USB `iSerial` string (e.g., `101202-000F`).
   - All library constructors and CLI commands accept `--serial <SERIAL>` (plus optional `--bus` / `--address`), enabling deterministic addressing when two or more cables are connected simultaneously.
3. **Clean Separation of Concerns (Modular OOP — Board-Agnostic Cable Driver):**
   - Strictly separate **USB transport**, **Smart Cable script engine**, **board-agnostic target debug primitives** (2-wire eZ80 ZDI vs. future 1-wire Z8 Encore! OCD), **executable image loaders** (`.bin` / Intel `.hex`), and **CLI presentation**.
   - **Board / Memory-Map Context Isolation:** Target processor selection, board-specific memory maps (RAM vs. ROM/Flash regions), chip-select (`CS0–CS3`) setup, and region-aware programming belong in a **higher-level System/Board Context layer** (such as a PlatformIO board definition or external context manager), *not* inside the cable driver itself. `zilog-smartcable` exposes clean atomic silicon primitives (`write_memory`, `read_memory`, `write_register`, `read_registers`, `stuff_instruction`, `read_io`, `write_io`, `halt`, `step`, `go`) that any higher layer can drive.
4. **Hardware-Safe & Testable:**
   - Every layer above `pyusb` depends on an abstract transport interface so unit and regression tests run deterministically without attached hardware.
   - Optional live hardware tests are isolated behind `@pytest.mark.hardware`.

---

## 2. Proposed Repository Layout

```text
zilog-smartcable/
├── .git/
├── .gitignore
├── .python-version                  # zilog-smartcable (pyenv virtualenv)
├── pyproject.toml                   # Package metadata, pytest config, CLI entry point
├── requirements.txt                 # Relaxed >= dependency constraints
├── README.md                        # Quickstart, overview, and links to docs
├── udev/
│   └── 99-zilog-smartcable.rules    # Non-root uaccess rule for 04e3:0001
├── zilog_smartcable/
│   ├── __init__.py                  # Public API exports
│   ├── exceptions.py                # Typed exception hierarchy (CableError, ProtocolError, TargetError)
│   ├── transport.py                 # SmartCableEnumerator, CableTransport ABC, PyUsbCableTransport
│   ├── protocol.py                  # 3-byte framing, SmartCableSession, script builder & response parser
│   ├── targets/
│   │   ├── __init__.py
│   │   ├── base.py                  # TargetBackend ABC (connect, halt, step, go, regs, mem, disconnect)
│   │   ├── ez80_zdi.py              # Ez80ZdiTarget + ZDI register constants (PS0130 Tables 90–98)
│   │   └── ez80_board.py            # Board init profiles (CS0–CS3, RAM_CTL, FLASH_CTRL via ZDI_IS)
│   ├── formats.py                   # Raw .bin and Intel .hex loaders/savers for eZ80 binutils
│   ├── cli.py                       # `zilog-smartcable` CLI subcommands
│   └── __main__.py                  # `python -m zilog_smartcable` entry point
├── tests/
│   ├── test_transport.py            # Mocked pyusb discovery, iSerial filtering, EACCES handling
│   ├── test_protocol.py             # 3-byte framing, ASCII hex response parsing, error status codes
│   ├── test_ez80_zdi.py             # ZDI script generation, PC/MBASE reconstruction, reg/mem ops
│   ├── test_formats.py              # Intel HEX & binary image parsing (24-bit extended linear addresses)
│   └── test_cli.py                  # CLI argument parsing and end-to-end mocked invocations
└── doc/
    ├── specification.md             # Wire protocol & ZDI register specification (living doc)
    ├── user-guide.md                # Operator manual & eZ80 binutils Makefile examples (to be added)
    ├── features/                    # Serialized feature references (01_*, 02_*, ...)
    ├── plans/                       # Architecture & implementation plans (YYYY-MM-DD_*)
    ├── walkthroughs/                # Hardware setup & verification walkthroughs (YYYY-MM-DD_*)
    └── worklogs/                    # Chronological session worklogs (YYYY-MM-DD_*)
```

---

## 3. Layered Object-Oriented Architecture

```text
+-------------------------------------------------------------------+
|  CLI (`cli.py`) / User Scripts / eZ80 binutils Makefiles          |
+-------------------------------------------------------------------+
          |                                      |
          v                                      v
+-------------------------------+      +----------------------------+
|  TargetBackend (ABC)          |      |  Image Loaders             |
|   ├── Ez80ZdiTarget (Phase 1) |      |   ├── RawBinaryImage (.bin)|
|   │    └── Ez80BoardProfile   |      |   └── IntelHexImage (.hex) |
|   └── Z8EncoreOcdTarget (P4)  |      +----------------------------+
+-------------------------------+
          |
          v
+-------------------------------------------------------------------+
|  SmartCableSession (`protocol.py`)                                |
|   - Encodes `<uint16_le len><0x00><script>\0`                     |
|   - Decodes `<uint16_le len><0x00><6-hex-status><hex-payload>`    |
|   - Checks non-zero status codes -> raises CableProtocolError     |
|   - Exposes `query_info()`, `read_firmware_version()`, `execute()`|
+-------------------------------------------------------------------+
          |
          v
+-------------------------------------------------------------------+
|  CableTransport (ABC) (`transport.py`)                            |
|   ├── PyUsbCableTransport (libusb-1.0 EP 0x02 OUT / EP 0x81 IN)   |
|   └── MockCableTransport  (deterministic unit/regression tests)   |
+-------------------------------------------------------------------+
```

### Key Architectural Details

- **`CableTransport` & `PyUsbCableTransport`**:
  - Context-manager lifecycle (`with PyUsbCableTransport(serial=...) as tx:`) ensuring clean `claim_interface(0)` / `release_interface(0)` and `usb.util.dispose_resources()`.
  - Handles multi-packet USB bulk responses (`>512` bytes, e.g., large memory reads like the 611-byte response observed in `02_zds_connect.pcap`) by reading the 3-byte total length prefix first and accumulating bulk IN packets until the full framed length is received.
- **`SmartCableSession`**:
  - Owns the cable-level protocol (`RED` mode select, `REA` timing, `REC` status, `REE`/`REF` firmware rev, `RF0–RFD` pin/debug control, `.#$` info query).
  - Enforces safe chunking so outbound scripts and inbound ASCII-hex payloads never exceed the cable's internal buffer limits (we observed up to `448 B` OUT and `611 B` IN in ZDS II; we will default to conservative chunk sizes such as `128 B` raw memory per transaction and make it configurable).
- **`Ez80ZdiTarget`**:
  - Implements eZ80 ZDI operations verified against `ref/eZ80L92_ps0130.pdf` (Tables 90–98) and the ZDS II captures:
    - `connect(reset=True)` / `disconnect()`
    - `read_zdi_id()` → `Ez80DeviceId(product_id, revision, family_name)`
    - `read_status()` → `ZdiStatus(active, halt_sleep, adl, madl, ief1)`
    - `halt()`, `step()`, `go()`, `reset()`
    - `read_registers()` / `write_register(name, value)` (handling both 24-bit ADL mode and 16-bit Z80 mode with `MBASE` reconstruction)
    - `read_memory(addr, length)` (via `ZDI_RD_MEM = 0x20`, saving/restoring PC and ADL)
    - `write_memory(addr, data)` (via `ZDI_WR_MEM = 0x30`, saving/restoring PC and ADL, with optional read-back verify)
    - `stuff_instruction(opcode_bytes)` (via `ZDI_IS4..IS0 = 0x21..0x25`)
    - `write_io(port, value)` / `read_io(port)` (using `LD A, imm` + `OUT0 (port), A` / `IN0 A, (port)` while preserving `AF`)
- **`Ez80BoardProfile`**:
  - Captures board-specific external bus initialization (`CS0–CS3` lower/upper/control registers at I/O `0xA8–0xB3`, `RAM_CTL` `0xB4`, `RAM_ADDR_U` `0xB5`, `FLASH_CTRL` `0xF8`, `FLASH_ADDR_U` `0xF7`, initial `SPL`/`SPS`/`PC`/`ADL`) so users can pass a YAML/JSON/preset board profile (including the exact eZ80L92 profile captured from ZDS II) before loading code into external SRAM.

---

## 4. Phased Implementation Plan & Git Milestones

| Phase | Tag | Scope & Deliverables | Verification |
| :--- | :--- | :--- | :--- |
| **Phase 0** | *(current)* | Architecture plan, initial `doc/specification.md`, initial `README.md`, `.gitignore`, `.agents/skills/` handoff setup. | Operator review & sign-off |
| **Phase 1** | `v0.1.0` | `exceptions.py`, `transport.py`, `protocol.py`, `udev/99-zilog-smartcable.rules`, `ez80_zdi.py` (read-only + `connect`/`id`/`status`/`regs`/`read`/`step`/`disconnect`), `cli.py`, full unit tests. | `pytest` passes + live read-only test on eZ80L92 from Linux |
| **Phase 2** | `v0.2.0` | Board-agnostic eZ80 ZDI write/control primitives (`write_memory` via `ZDI_WR_MEM`, `write_register`, `stuff_instruction`, `read_io`/`write_io`, `go`), `formats.py` (`.bin` & Intel `.hex` with 24-bit Extended Linear Address `04` records), CLI `write`/`load`/`verify`/`io-read`/`io-write`/`set-reg`/`go` commands, and `doc/user-guide.md` with `eZ80 binutils` & PlatformIO examples. | `pytest` passes + live SRAM write/readback & IO verification on eZ80L92 |
| **Phase 3** | `v0.3.0` | Hardware breakpoints (`ZDI_ADDR0..3`), `go`/`halt` polling, GDB Remote Serial Protocol (RSP) stub feasibility assessment (optional future integration with `ez80-gdb` if desired). | Unit + live hardware breakpoint test |
| **Phase 4** | `v0.4.0` | Z8 Encore! `usbmon` capture, `Z8EncoreOcdTarget` backend (`RED` mode + 1-wire OCD), dual-cable orchestration by `iSerial` (eZ80 master + Z8 Encore! slave). | Unit + live dual-cable test |

---

## 5. Documentation Plan

- **`README.md`**: Project overview, installation (`pyenv` / `pip`), `udev` rule setup, and quickstart CLI examples (updated each phase).
- **`doc/specification.md`**: Living technical specification of the `04e3:0001` USB framing, Smart Cable script language, internal registers (`RE0–RFF`), eZ80 ZDI register mapping, and (later) Z8 Encore! OCD mapping.
- **`doc/user-guide.md`**: Created in Phase 1/2 — operator manual covering CLI reference, board profiles, multi-cable `--serial` usage, and `eZ80 binutils` (`ez80-as`/`ez80-ld`/`ez80-objcopy`) Makefile integration.
- **`doc/features/01_*.md` ...**: Per-feature API and implementation reference manuals as each phase lands.
- **`doc/worklogs/YYYY-MM-DD_*.md`**: Session-by-session activity log.

---

## 6. Design Decisions

1. **`STATE.md` in Git (Decided):** Track `STATE.md` in Git (do not add to `.gitignore`).
2. **Board Profile Format (Decided):** Built-in `ez80l92-dev` preset + JSON config file (Python stdlib, zero extra runtime dependencies) for `CS0–CS3` (`0xA8–0xB3`), `CS0–CS3` BMC (`0xF0–0xF3`), `RAM_CTL`/`FLASH_CTRL`, and initial `PC`/`SPL`/`SPS`/`ADL`.
3. **Write-Memory Verification (Decided):** Validate `R30` (`ZDI_WR_MEM`) directly on the attached eZ80L92 board's SRAM once Phase 1 is operational on Linux.
