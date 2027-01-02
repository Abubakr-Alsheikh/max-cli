"""`max serve --cert --key`: the same page over HTTPS, over real connections."""

import http.client
import json
import socket
import ssl
import threading
import time

import pytest
import trustme
from typer.testing import CliRunner

from max_cli.common.exceptions import ValidationError
from max_cli.interface import cli_serve
from max_cli.interface.web import tls
from max_cli.interface.web.jobs import CHUNK_BYTES
from max_cli.interface.web.server import WebServer

NAME = "laptop.example.test"


@pytest.fixture(scope="module")
def authority():
    return trustme.CA()


@pytest.fixture(scope="module")
def files(authority, tmp_path_factory):
    folder = tmp_path_factory.mktemp("certificate")
    made = authority.issue_cert("127.0.0.1", NAME)
    made.cert_chain_pems[0].write_to_path(folder / "cert.pem")
    made.private_key_pem.write_to_path(folder / "key.pem")
    return folder / "cert.pem", folder / "key.pem"


@pytest.fixture
def server(files):
    server = WebServer(0, 5_000_000, tls=tls.context_for(*files), name=NAME)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.close()


def _send(server, authority, method, path, body=None, origin="https", **headers):
    trusting = ssl.create_default_context()
    authority.configure_trust(trusting)
    connection = http.client.HTTPSConnection(
        "127.0.0.1", server.server_port, timeout=20, context=trusting
    )
    host = f"{NAME}:{server.server_port}"
    sent = {
        "Host": host,
        "Origin": f"{origin}://{host}",
        "X-Max-Request": "1",
        **headers,
    }
    try:
        connection.request(method, path, body, sent)
        response = connection.getresponse()
        return response, response.read()
    finally:
        connection.close()


def _pair(server, authority) -> str:
    link = server.link()
    assert link.startswith(f"https://{NAME}:{server.server_port}/#code=")
    code = json.dumps({"code": link.partition("#code=")[2]})
    response, _ = _send(server, authority, "POST", "/api/pair", code)
    assert response.status == 200
    cookie = response.getheader("Set-Cookie")
    assert cookie.endswith("; Secure")
    return cookie.split(";")[0]


def test_a_phone_pairs_and_uploads(server, authority, dummy_image):
    cookie = _pair(server, authority)
    _, job = _send(server, authority, "POST", "/api/jobs", "{}", Cookie=cookie)
    path = f"/api/jobs/{json.loads(job)['id']}/files?name=a.jpg"

    response, _ = _send(
        server, authority, "PUT", path, dummy_image.read_bytes(), Cookie=cookie
    )

    assert response.status == 201


def test_the_plain_page_of_the_same_name_is_another_site(server, authority):
    response, _ = _send(server, authority, "POST", "/api/pair", "{}", origin="http")
    assert response.status == 403


def test_a_browser_that_never_shakes_hands_holds_nobody_up(server, authority):
    with socket.create_connection(("127.0.0.1", server.server_port)):
        started = time.monotonic()
        response, _ = _send(server, authority, "GET", "/")
        assert response.status == 200 and time.monotonic() - started < 10


def test_plain_http_gets_no_page(server):
    with socket.create_connection(("127.0.0.1", server.server_port), 10) as plain:
        plain.sendall(b"GET / HTTP/1.1\r\nHost: x\r\n\r\n")
        try:
            answer = plain.recv(1000)
        except ConnectionError:
            answer = b""
    assert b"HTTP/1.1" not in answer


def test_an_upload_cut_half_way_resumes(server, authority, dummy_image):
    cookie = _pair(server, authority)
    _, reply = _send(server, authority, "POST", "/api/jobs", "{}", Cookie=cookie)
    job, key = json.loads(reply)["id"], "k" * 20
    content = dummy_image.read_bytes() + bytes(CHUNK_BYTES * 3)
    path = f"/api/jobs/{job}/files?name=a.jpg&key={key}"
    trusting = ssl.create_default_context()
    authority.configure_trust(trusting)
    host = f"{NAME}:{server.server_port}"
    with socket.create_connection(("127.0.0.1", server.server_port), 10) as raw:
        phone = trusting.wrap_socket(raw, server_hostname=NAME)
        phone.sendall(
            f"PUT {path} HTTP/1.1\r\nHost: {host}\r\nOrigin: https://{host}\r\n"
            f"X-Max-Request: 1\r\nCookie: {cookie}\r\n"
            f"Content-Length: {len(content)}\r\n\r\n".encode()
            + content[: len(content) // 2]
        )
        part = _wait_for(lambda: server.jobs._jobs[job].partials.get(key))
        _wait_for(lambda: part.received)
        phone.close()
    _wait_for(lambda: not part.connection)

    # The page asks how much arrived: what was read last can be lost.
    _, reply = _send(server, authority, "GET", f"/api/jobs/{job}", Cookie=cookie)
    arrived = json.loads(reply)["arrived"][key]
    response, _ = _send(
        server,
        authority,
        "PUT",
        f"{path}&from={arrived}",
        content[arrived:],
        Cookie=cookie,
    )

    assert response.status == 201
    (upload,) = server.jobs._jobs[job].uploads.values()
    assert upload.path.read_bytes() == content


def _wait_for(ready):
    ends = time.monotonic() + 10
    while time.monotonic() < ends:
        found = ready()
        if found:
            return found
        time.sleep(0.02)
    raise AssertionError("it never happened")


def test_files_that_are_no_pair_are_refused(files, authority, tmp_path):
    certificate, key = files
    other = tmp_path / "other.pem"
    authority.issue_cert("127.0.0.1").private_key_pem.write_to_path(other)

    with pytest.raises(ValidationError, match="its own key"):
        tls.context_for(certificate, other)
    with pytest.raises(ValidationError, match="Not found"):
        tls.context_for(certificate, tmp_path / "gone.pem")


def test_a_key_with_a_password_is_refused_without_asking(files, tmp_path):
    from cryptography.hazmat.primitives import serialization as form

    certificate, key = files
    locked = tmp_path / "locked.pem"
    locked.write_bytes(
        form.load_pem_private_key(key.read_bytes(), None).private_bytes(
            form.Encoding.PEM,
            form.PrivateFormat.PKCS8,
            form.BestAvailableEncryption(b"secret"),
        )
    )
    with pytest.raises(ValidationError, match="has a password"):
        tls.context_for(certificate, locked)


@pytest.mark.parametrize(
    "options, says",
    [
        (["--cert", "a.pem"], "both"),
        (["--name", "laptop"], "--name goes with"),
    ],
)
def test_half_of_the_options_exits_1(options, says):
    result = CliRunner().invoke(cli_serve.app, options)
    assert result.exit_code == 1 and says in result.output


def test_a_name_with_a_scheme_is_refused():
    with pytest.raises(ValidationError, match="without https://"):
        tls.host_name("https://laptop")
    assert tls.host_name(" Laptop.Example.test ") == NAME
