"""Unit tests for ``zilog_smartcable.cli``."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from zilog_smartcable.cli import main
from zilog_smartcable.protocol import SmartCableSession, encode_response_frame
from zilog_smartcable.transport import MockCableTransport


def test_cli_id_command_defaults_to_non_destructive_attach(capsys: object) -> None:
    """`zilog-smartcable id` must attach WITHOUT ZDI_RESET (R11=80) by default."""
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
    # Regression check: default inspect command must NOT assert ZDI_RESET (R11=80).
    assert b"R11=80" not in tx.sent_frames[2]
    captured = capsys.readouterr()  # type: ignore[attr-defined]
    assert "eZ80L92" in captured.out
    assert "0x0006" in captured.out
    assert "0xAA" in captured.out


def test_cli_explicit_reset_flag_and_reset_subcommand(capsys: object) -> None:
    """`--reset` and `reset` subcommand explicitly assert ZDI_RESET (R11=80)."""
    for argv in (["id", "--reset"], ["reset"]):
        responses = [
            encode_response_frame(bytes.fromhex("0102FF20002000")),
            encode_response_frame(b""),
            encode_response_frame(bytes.fromhex("00")),
            encode_response_frame(bytes.fromhex("80")),
        ]
        if argv[0] == "id":
            responses.append(encode_response_frame(bytes.fromhex("0600AA")))
        responses.extend([encode_response_frame(b""), encode_response_frame(b"")])

        tx = MockCableTransport(responses=responses)
        with patch(
            "zilog_smartcable.cli._open_session",
            return_value=SmartCableSession(tx),
        ):
            rc = main(argv)
        assert rc == 0
        assert b"R11=80" in tx.sent_frames[2]
    _ = capsys.readouterr()  # type: ignore[attr-defined]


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
