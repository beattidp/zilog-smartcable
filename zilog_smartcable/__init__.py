"""Native Linux userspace driver for the Zilog USB Smart Cable (04e3:0001)."""

from zilog_smartcable.exceptions import (
    CableAccessError,
    CableNotFoundError,
    CableProtocolError,
    CableTransportError,
    SmartCableError,
    TargetError,
)
from zilog_smartcable.protocol import (
    CableCapabilities,
    CableResponse,
    SmartCableSession,
    decode_response_frame,
    encode_response_frame,
    encode_script_frame,
)
from zilog_smartcable.targets import (
    Ez80DeviceId,
    Ez80Registers,
    Ez80ZdiTarget,
    TargetBackend,
    ZdiReg,
    ZdiRwCtl,
    ZdiStatBit,
    ZdiStatus,
)
from zilog_smartcable.transport import (
    EP_BULK_IN,
    EP_BULK_OUT,
    SMART_CABLE_PID,
    ZILOG_VID,
    CableTransport,
    EndpointInfo,
    MockCableTransport,
    PyUsbCableTransport,
    SmartCableEnumerator,
    SmartCableInfo,
)

__version__ = "0.1.0"

__all__ = [
    "EP_BULK_IN",
    "EP_BULK_OUT",
    "SMART_CABLE_PID",
    "ZILOG_VID",
    "CableAccessError",
    "CableCapabilities",
    "CableNotFoundError",
    "CableProtocolError",
    "CableResponse",
    "CableTransport",
    "CableTransportError",
    "EndpointInfo",
    "Ez80DeviceId",
    "Ez80Registers",
    "Ez80ZdiTarget",
    "MockCableTransport",
    "PyUsbCableTransport",
    "SmartCableEnumerator",
    "SmartCableError",
    "SmartCableInfo",
    "SmartCableSession",
    "TargetBackend",
    "TargetError",
    "ZdiReg",
    "ZdiRwCtl",
    "ZdiStatBit",
    "ZdiStatus",
    "__version__",
    "decode_response_frame",
    "encode_response_frame",
    "encode_script_frame",
]
