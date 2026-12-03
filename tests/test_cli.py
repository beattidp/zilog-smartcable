"""Unit tests for ``zilog_smartcable.cli``."""

from __future__ import annotations

from unittest.mock import patch

from zilog_smartcable.cli import main
from zilog_smartcable.protocol import SmartCableSession, encode_response_frame
from zilog_smartcable.transport import MockCableTransport


def test_cli_id_command_prints_ez80l92(capsys: object) -> None:
    """`zilog-smartcable id` should connect, print eZ80L92, and disconnect."""
    tx = MockCableTransport(
        responses=[
            encode_response_frame(bytes.fromhex("0102FF20002000")),
            encode_response_frame(b""),
            encode_response_frame(bytes.fromhex("00")),
            encode_response_frame(bytes.fromhex("90")),
            encode_response_frame(bytes.fromhex("0600AA")),
            encode_response_frame(b""),
            encode_response_frame(b""),
        ]
    )
    with patch(
        "zilog_smartcable.cli._open_session",
        return_value=SmartCableSession(tx),
    ):
        rc = main(["id"])
    assert rc == 0
    captured = capsys.readouterr()  # type: ignore[attr-defined]
    assert "eZ80L92" in captured.out
    assert "0x0006" in captured.out
    assert "0xAA" in captured.out
