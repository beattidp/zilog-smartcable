# zilog-smartcable

Native Linux userspace driver and CLI for the **Zilog USB Smart Cable** (`04e3:0001`), supporting **eZ80** (2-wire ZDI, starting with eZ80L92 and `eZ80 binutils` workflows) with **Z8 Encore!** (1-wire OCD) and multi-cable (`iSerial`) orchestration planned.

> **Status:** Planning & specification complete; awaiting review of the architecture plan before Phase 1 implementation.

## Documentation

- **Architecture & Implementation Plan:** [doc/plans/2026-12-02_architecture-and-implementation-plan.md](doc/plans/2026-12-02_architecture-and-implementation-plan.md)
- **Protocol Specification:** [doc/specification.md](doc/specification.md)
- **User Guide:** `doc/user-guide.md` *(planned for Phase 1/2 as CLI & API stabilize)*
- **Session Worklogs:** [doc/worklogs/](doc/worklogs/)

## Development Environment

This repository uses a `pyenv` virtual environment named `zilog-smartcable` (defined in `.python-version`, Python 3.13+).
