"""Target MCU backends for ``zilog_smartcable``."""

from zilog_smartcable.targets.base import TargetBackend
from zilog_smartcable.targets.ez80_zdi import (
    BREAKPOINT_SLOTS,
    EZ80_PRODUCT_NAMES,
    Ez80DeviceId,
    Ez80Registers,
    Ez80ZdiTarget,
    HardwareBreakpoint,
    ZdiBrkCtlBit,
    ZdiReg,
    ZdiRwCtl,
    ZdiStatBit,
    ZdiStatus,
)

__all__ = [
    "BREAKPOINT_SLOTS",
    "EZ80_PRODUCT_NAMES",
    "Ez80DeviceId",
    "Ez80Registers",
    "Ez80ZdiTarget",
    "HardwareBreakpoint",
    "TargetBackend",
    "ZdiBrkCtlBit",
    "ZdiReg",
    "ZdiRwCtl",
    "ZdiStatBit",
    "ZdiStatus",
]
