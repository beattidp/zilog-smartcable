"""Abstract target debug interface for Zilog MCU families.

Separating ``TargetBackend`` from ``SmartCableSession`` enables the same USB
Smart Cable driver to support multiple Zilog debug protocols while keeping the
driver strictly agnostic to board wiring, chip selects, and memory maps:
    - ``Ez80ZdiTarget`` (2-wire ZDI, Phase 1–3)
    - ``Z8EncoreOcdTarget`` (1-wire OCD, planned for Phase 4)
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any


class TargetBackend(ABC):
    """Common lifecycle and silicon-level debug primitive contract."""

    @abstractmethod
    def connect(self, *, reset: bool = True) -> Any:
        """Initialize the cable interface for this target and halt the CPU."""

    @abstractmethod
    def disconnect(self) -> None:
        """Release the target CPU and place the cable in idle state."""

    @abstractmethod
    def read_device_id(self) -> Any:
        """Read and decode the target silicon identification registers."""

    @abstractmethod
    def read_memory(self, address: int, length: int) -> bytes:
        """Read ``length`` bytes starting at ``address``."""

    @abstractmethod
    def write_memory(
        self, address: int, data: bytes, *, verify: bool = False
    ) -> None:
        """Write ``data`` starting at ``address`` (optionally verifying read-back)."""

    @abstractmethod
    def step(self) -> int:
        """Single-step one CPU instruction and return the updated PC."""

    @abstractmethod
    def go(self) -> None:
        """Release the CPU from debug halt to resume normal execution."""
