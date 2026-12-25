"""`max serve`: its options, and what it prints."""

import os
import socket

import pytest
from typer.testing import CliRunner

from max_cli.interface import cli_serve
from max_cli.interface.web import network
from max_cli.interface.web import server as web_server

runner = CliRunner()


@pytest.fixture
def opened(monkeypatch):
    links: list = []
    monkeypatch.setattr(cli_serve.webbrowser, "open", links.append)

    def ctrl_c(self, *args):
        raise KeyboardInterrupt

    monkeypatch.setattr(cli_serve.threading.Thread, "join", ctrl_c)
    return links


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def test_it_opens_the_browser_and_stops_on_ctrl_c(opened, monkeypatch):
    closed: list = []
    close = web_server.WebServer.close
    monkeypatch.setattr(
        web_server.WebServer, "close", lambda self: (close(self), closed.append(1))
    )
    port = _free_port()

    result = runner.invoke(cli_serve.app, ["--port", str(port)])

    assert result.exit_code == 0, result.output
    assert opened[0].startswith(f"http://127.0.0.1:{port}/#code=")
    assert opened[0] in result.output
    assert closed == [1]


def test_no_open_only_prints(opened):
    result = runner.invoke(cli_serve.app, ["--no-open", "--port", str(_free_port())])
    assert opened == [] and "/#code=" in result.output


def test_a_port_in_use_exits_1(opened):
    with socket.socket() as other:
        other.bind(("127.0.0.1", 0))
        other.listen()
        port = other.getsockname()[1]
        result = runner.invoke(cli_serve.app, ["--port", str(port)])
    assert result.exit_code == 1 and str(port) in result.output


def test_a_size_that_is_no_size_exits_1(opened):
    result = runner.invoke(cli_serve.app, ["--max-upload", "big"])
    assert result.exit_code == 1 and "size" in result.output


def test_enter_gives_a_new_link_and_end_of_input_stops(monkeypatch, capsys):
    """Windows reported Ctrl+C at the prompt as EOFError, and max serve ran on."""
    server = web_server.open_server(_free_port(), 1000)
    answers = iter([""])

    def press(*args):
        try:
            return next(answers)
        except StopIteration:
            raise EOFError from None

    monkeypatch.setattr("builtins.input", press)
    monkeypatch.setattr(cli_serve, "_has_keyboard", lambda: True)
    thread = cli_serve.threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        cli_serve._run(server, thread, open_browser=False)
    finally:
        server.shutdown()
        server.close()

    assert capsys.readouterr().out.count("/#code=") == 2


def test_the_null_device_is_no_keyboard(monkeypatch):
    """Windows calls it a terminal: max serve in the background stopped at once."""
    with open(os.devnull, encoding="utf-8") as nothing:
        monkeypatch.setattr(cli_serve.sys, "stdin", nothing)
        assert not cli_serve._has_keyboard()


def test_lan_shows_a_qr_code_and_a_warning_and_opens_nothing(opened, monkeypatch):
    # The network's address is loopback here: tests open no real one.
    monkeypatch.setattr(network, "lan_address", lambda wanted: "127.0.0.1")
    monkeypatch.setattr(web_server.WebServer, "on_network", True)

    result = runner.invoke(cli_serve.app, ["--lan", "--port", str(_free_port())])

    assert result.exit_code == 0, result.output
    assert "plain HTTP" in result.output and "Scan this" in result.output
    assert "/#code=" in result.output and "firewall" in result.output
    assert opened == []


def test_no_network_exits_1(opened, monkeypatch):
    monkeypatch.setattr(network, "_adapters", lambda: [])
    result = runner.invoke(cli_serve.app, ["--lan"])
    assert result.exit_code == 1 and "home network" in result.output
