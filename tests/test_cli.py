"""Unit tests for ``zilog_smartcable.cli``."""

from __future__ import annotations

from pathlib import Path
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


def test_cli_load_bin_with_verify_entry_and_run(
    tmp_path: Path, capsys: object
) -> None:
    """`zilog-smartcable load --base --verify --entry --run` executes end-to-end."""
    bin_path = tmp_path / "test.bin"
    bin_path.write_bytes(bytes.fromhex("0000C9"))

    tx = MockCableTransport(
        responses=[
            encode_response_frame(bytes.fromhex("0102FF20002000")),  # connect .#$
            encode_response_frame(b""),  # timing
            encode_response_frame(bytes.fromhex("00")),  # connect halted
            encode_response_frame(bytes.fromhex("80")),  # ZDI_STAT
            encode_response_frame(b""),  # write_memory
            encode_response_frame(bytes.fromhex("000000C9")),  # verify read (dummy + 3 B)
            encode_response_frame(b""),  # write_register("pc", ...)
            encode_response_frame(b""),  # go()
            encode_response_frame(b""),  # disconnect 1
            encode_response_frame(b""),  # disconnect 2
        ]
    )
    with patch(
        "zilog_smartcable.cli._open_session",
        return_value=SmartCableSession(tx),
    ):
        rc = main(
            [
                "load",
                str(bin_path),
                "--base",
                "0x001000",
                "--verify",
                "--entry",
                "0x001000",
                "--run",
            ]
        )
    assert rc == 0
    out = capsys.readouterr().out  # type: ignore[attr-defined]
    assert "Loaded 3 bytes at 0x001000 (verified)" in out
    assert "Set PC = 0x001000" in out
    assert "Target running." in out
