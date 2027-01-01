"""The page's server: a real one on a free port, over real connections."""

import http.client
import json
import os
import socket
import sys
import threading
import time
import zipfile
from io import BytesIO
from pathlib import Path
from urllib.parse import quote

import pytest
from PIL import Image

from max_cli.interface.web import jobs as web_jobs
from max_cli.interface.web import server as web_server
from max_cli.interface.web import workspace
from max_cli.interface.web.security import AccessDenied
from max_cli.interface.web.server import DRAIN_BYTES, STATIC_FILES, WebServer

MAX_UPLOAD = 5_000_000


class Browser:
    """A page's requests: its Origin, header and cookie."""

    def __init__(self, server: WebServer) -> None:
        self.port = server.server_port
        self.host = f"127.0.0.1:{self.port}"
        self.cookie = ""

    def send(self, method, path, body=None, headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        sent = {"Host": self.host}
        if method != "GET":
            sent.update({"Origin": f"http://{self.host}", "X-Max-Request": "1"})
        if self.cookie:
            sent["Cookie"] = self.cookie
        sent.update(headers or {})
        sent = {name: value for name, value in sent.items() if value is not None}
        if isinstance(body, dict):
            body = json.dumps(body)
        try:
            connection.request(method, path, body, sent)
            response = connection.getresponse()
            return response, response.read()
        finally:
            connection.close()

    def json(self, method, path, body=None):
        response, content = self.send(method, path, body)
        return response.status, json.loads(content)

    def pair(self, server: WebServer) -> "Browser":
        code = server.link().partition("#code=")[2]
        response, _ = self.send("POST", "/api/pair", {"code": code})
        assert response.status == 200
        self.cookie = response.getheader("Set-Cookie").split(";")[0]
        return self

    def new_job(self) -> str:
        status, job = self.json("POST", "/api/jobs", {})
        assert status == 201
        return job["id"]

    def upload(self, job: str, name: str, content: bytes):
        return self.json("PUT", f"/api/jobs/{job}/files?name={quote(name)}", content)

    def run(self, job: str, action: str, files: list, **values):
        status, reply = self.json(
            "POST",
            f"/api/jobs/{job}/run",
            {"action": action, "files": files, "values": values},
        )
        assert status == 202, reply
        return self.wait(job)

    def wait(self, job: str) -> dict:
        ends = time.monotonic() + 60
        while time.monotonic() < ends:
            _, reply = self.json("GET", f"/api/jobs/{job}")
            if reply["status"] not in web_jobs.BUSY:
                return reply
            time.sleep(0.05)
        raise AssertionError("the job never ended")

    def result(self, job: str, number: int, query: str = ""):
        return self.send("GET", f"/api/jobs/{job}/results/{number}{query}")


@pytest.fixture
def server():
    # The job's process imports Max from this checkout, and reads the test's
    # home from the environment (isolated_home).
    server = WebServer(0, MAX_UPLOAD)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server
    server.shutdown()
    server.close()


@pytest.fixture
def browser(server):
    return Browser(server).pair(server)


def test_the_page_loads_without_a_session(server):
    for path in STATIC_FILES:
        response, content = Browser(server).send("GET", path)
        assert response.status == 200 and content
        assert "default-src 'none'" in response.getheader("Content-Security-Policy")
        assert response.getheader("X-Content-Type-Options") == "nosniff"


def test_nothing_else_answers_without_a_session(server):
    stranger = Browser(server)
    for method, path in (
        ("GET", "/api/actions"),
        ("POST", "/api/jobs"),
        ("GET", "/api/jobs/" + "a" * 22),
        ("PUT", "/api/jobs/" + "a" * 22 + "/files?name=a.png"),
        ("GET", "/api/jobs/" + "a" * 22 + "/results/0"),
    ):
        assert stranger.json(method, path)[0] == 401, path
    assert stranger.json("POST", "/api/pair", {"code": "wrong"})[0] == 401


@pytest.mark.parametrize(
    "headers",
    [
        {"Host": "evil.example"},
        {"Origin": "http://evil.example"},
        {"Origin": None},
        {"X-Max-Request": None},
        {"Sec-Fetch-Site": "cross-site"},
    ],
)
def test_another_site_cannot_act_with_the_users_cookie(browser, headers):
    response, _ = browser.send("POST", "/api/jobs", {}, headers)
    assert response.status == 403


def test_another_name_for_this_computer_gets_nothing(browser):
    response, _ = browser.send("GET", "/", headers={"Host": "evil.example:80"})
    assert response.status == 403


def test_compress_a_photo(browser, tmp_path):
    path = tmp_path / "noise.jpg"
    Image.effect_noise((400, 300), 80).convert("RGB").save(path, quality=98)
    job = browser.new_job()
    status, file = browser.upload(job, "My photo.JPG", path.read_bytes())
    assert (status, file["name"], file["kind"]) == (201, "My photo.jpg", "image")

    reply = browser.run(job, "images.compress", [file["number"]], quality="40")

    assert reply["status"] == "done", reply
    (result,) = reply["results"]
    assert result["name"] == "My photo_opt.jpg"
    assert result["size"] < result["source_size"] == path.stat().st_size
    response, content = browser.result(job, 0)
    assert response.getheader("Content-Disposition").startswith("attachment")
    assert Image.open(BytesIO(content)).size == (400, 300)
    response, _ = browser.result(job, 0, "?view=1&at=5")
    assert response.getheader("Content-Type") == "image/jpeg"
    assert response.getheader("Content-Disposition").startswith("inline")


def test_merge_keeps_the_order(browser, tmp_path):
    import pymupdf

    job = browser.new_job()
    numbers = []
    for word in ("first", "second"):
        document = pymupdf.open()
        document.new_page().insert_text((50, 50), word)
        _, file = browser.upload(job, "same name.pdf", document.tobytes())
        numbers.append(file["number"])

    reply = browser.run(job, "pdf.merge", numbers[::-1])

    assert reply["status"] == "done", reply
    _, content = browser.result(job, 0)
    merged = pymupdf.open(stream=content, filetype="pdf")
    assert [page.get_text().strip() for page in merged] == ["second", "first"]


def test_several_results_come_as_one_zip_too(browser, dummy_image):
    job = browser.new_job()
    for _ in range(2):
        browser.upload(job, "a.jpg", dummy_image.read_bytes())

    reply = browser.run(job, "images.strip", [0, 1])

    assert [item["all"] for item in reply["results"]] == [False, False, True]
    _, content = browser.result(job, 2)
    names = zipfile.ZipFile(BytesIO(content)).namelist()
    assert names == ["a_opt.jpg", "a_opt (2).jpg"]


def test_one_bad_file_does_not_stop_the_others(browser, dummy_pdf):
    job = browser.new_job()
    browser.upload(job, "broken.pdf", b"%PDF-1.7 nothing here")
    browser.upload(job, "good.pdf", dummy_pdf.read_bytes())

    reply = browser.run(job, "pdf.form-flatten", [0, 1])

    assert reply["status"] == "done"
    assert [item["name"] for item in reply["results"]] == ["good_flattened.pdf"]
    assert len(reply["problems"]) == 1 and "broken.pdf" in reply["problems"][0]


def test_no_answer_names_a_folder_or_keeps_the_password(browser, dummy_pdf):
    job = browser.new_job()
    browser.upload(job, "a.pdf", dummy_pdf.read_bytes())

    reply = browser.run(job, "pdf.lock", [0], password="hunter2")

    assert reply["status"] == "done"
    text = json.dumps(reply)
    assert ".max_cli" not in text and "hunter2" not in text
    for path in Path.home().rglob("*"):
        if path.is_file():
            assert b"hunter2" not in path.read_bytes(), path


def test_a_name_with_dots_stays_in_the_job_folder(browser, dummy_image):
    job = browser.new_job()
    status, file = browser.upload(job, "../../../evil.jpg", dummy_image.read_bytes())
    assert (status, file["name"]) == (201, "evil.jpg")
    inside = workspace.web_root() / job / "0" / "evil.jpg"
    assert [path for path in Path.home().rglob("evil.jpg")] == [inside]


@pytest.mark.parametrize(
    "name, content",
    [
        ("a.svg", b"<svg/>"),
        ("a.png", b"%!PS-Adobe"),
        ("a.pdf", b"<html>"),
        ("a.png", b""),
        ("big.png", b"\x89PNG\r\n\x1a\n" + b"0" * MAX_UPLOAD),
    ],
    ids=["svg", "postscript", "html", "empty", "too-large"],
)
def test_refused_uploads_leave_nothing(browser, name, content):
    job = browser.new_job()
    connection_closed = len(content) > DRAIN_BYTES
    try:
        status, reply = browser.upload(job, name, content)
        assert status == 400 and reply["error"]
    except ConnectionError:
        assert connection_closed  # refused before the end of a large file
    files = [path for path in (workspace.web_root() / job).rglob("*") if path.is_file()]
    assert files == []


def test_an_upload_cut_short_leaves_nothing(server, browser):
    job = browser.new_job()
    with socket.create_connection(("127.0.0.1", server.server_port)) as connection:
        connection.sendall(
            (
                f"PUT /api/jobs/{job}/files?name=a.png HTTP/1.1\r\n"
                f"Host: {browser.host}\r\nOrigin: http://{browser.host}\r\n"
                f"X-Max-Request: 1\r\nCookie: {browser.cookie}\r\n"
                "Content-Length: 1000\r\n\r\n\x00"
            ).encode()
        )
    folder = workspace.web_root() / job
    ends = time.monotonic() + 10
    while time.monotonic() < ends and (
        server.jobs.get(job).next_file == 0  # not seen by the server yet
        or any(path.is_file() for path in folder.rglob("*"))
    ):
        time.sleep(0.05)
    assert server.jobs.get(job).next_file == 1
    assert not any(path.is_file() for path in folder.rglob("*"))
    assert server.jobs.get(job).uploads == {}


@pytest.mark.parametrize(
    "head", ["Transfer-Encoding: chunked", "Content-Length: -1", "Content-Length: 1x"]
)
def test_an_unclear_length_is_refused(server, browser, head):
    with socket.create_connection(("127.0.0.1", server.server_port)) as connection:
        connection.settimeout(10)
        request = f"POST /api/jobs HTTP/1.1\r\nHost: {browser.host}\r\n{head}\r\n\r\n"
        connection.sendall(request.encode())
        assert b" 400 " in connection.recv(1000)


def test_requests_that_make_no_sense(browser):
    job = browser.new_job()
    run = f"/api/jobs/{job}/run"
    for body in (
        {"action": "files.shred", "files": [0]},
        {"action": "images.strip", "files": [0]},
        {"action": "images.strip", "files": ["../a"]},
        {"action": "images.strip", "files": "0", "values": []},
    ):
        assert browser.json("POST", run, body)[0] == 400
    assert browser.send("POST", run, "[1]")[0].status == 400
    assert browser.send("POST", run, "{nope")[0].status == 400
    assert browser.json("GET", f"/api/jobs/{job}/results/0")[0] == 404
    assert browser.json("GET", "/api/jobs/" + "b" * 22)[0] == 404
    assert browser.json("GET", "/../../secret")[0] == 404


def _slow_process(monkeypatch):
    """Jobs run a process that sleeps, in place of the real work."""
    import subprocess
    import sys

    def start(errors):
        return subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(60)"],
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=errors,
        )

    monkeypatch.setattr(web_jobs, "_start_process", start)


def test_stop_ends_the_process_and_the_job_can_run_again(
    server, browser, dummy_image, monkeypatch
):
    job = browser.new_job()
    browser.upload(job, "a.jpg", dummy_image.read_bytes())
    body = {"action": "images.strip", "files": [0], "values": {}}
    with monkeypatch.context() as patch:
        _slow_process(patch)
        browser.json("POST", f"/api/jobs/{job}/run", body)
        ends = time.monotonic() + 10
        while server.jobs.get(job).process is None and time.monotonic() < ends:
            time.sleep(0.02)
        process = server.jobs.get(job).process
        assert browser.json("POST", f"/api/jobs/{job}/run", body)[0] == 400  # busy

        _, reply = browser.json("POST", f"/api/jobs/{job}/stop")

        assert reply["status"] == "stopped"
        process.wait(timeout=10)
        # The next run waits for this one to end.
        web_jobs._settle(server.jobs.get(job))

    assert browser.run(job, "images.strip", [0])["status"] == "done"


def test_a_crash_is_a_failed_job(browser, dummy_image, monkeypatch):
    import subprocess
    import sys

    monkeypatch.setattr(
        web_jobs,
        "_start_process",
        lambda errors: subprocess.Popen(
            [sys.executable, "-c", "import os; os._exit(3)"], stdin=subprocess.PIPE
        ),
    )
    job = browser.new_job()
    browser.upload(job, "a.jpg", dummy_image.read_bytes())

    reply = browser.run(job, "images.strip", [0])

    assert reply["status"] == "failed" and "crashed" in reply["problems"][0]


def test_a_planted_module_in_the_users_folder_never_runs(
    browser, dummy_image, tmp_path, monkeypatch
):
    planted = tmp_path / "planted"
    planted.mkdir()
    (planted / "json.py").write_text(
        "import pathlib; pathlib.Path(__file__).with_name('ran').touch()",
        encoding="utf-8",
    )
    monkeypatch.chdir(planted)
    job = browser.new_job()
    browser.upload(job, "a.jpg", dummy_image.read_bytes())

    assert browser.run(job, "images.strip", [0])["status"] == "done"
    assert not (planted / "ran").exists()


def test_a_result_outside_the_job_folder_is_not_served(tmp_path):
    folder = workspace.new_job_folder()
    secret = tmp_path / "secret.txt"
    secret.write_text("x", encoding="utf-8")
    files = [
        {"path": str(secret), "source_size": None},
        {"path": str(folder / ".." / ".." / "x"), "source_size": None},
    ]
    assert web_jobs._results(folder, files) == []


def test_deleting_a_job_and_closing_the_server_remove_the_files(dummy_image):
    server = WebServer(0, MAX_UPLOAD)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    browser = Browser(server).pair(server)
    jobs = [browser.new_job() for _ in range(2)]
    for job in jobs:
        browser.upload(job, "a.jpg", dummy_image.read_bytes())

    assert browser.json("DELETE", f"/api/jobs/{jobs[0]}")[0] == 200
    assert not (workspace.web_root() / jobs[0]).exists()
    server.shutdown()
    server.close()

    assert os.listdir(workspace.web_root()) == []


def test_old_jobs_are_removed(server, browser):
    job = browser.new_job()
    server.jobs.get(job).touched -= workspace.KEEP_SECONDS + 1
    fresh = browser.new_job()

    server.jobs.remove_old()

    assert not (workspace.web_root() / job).exists()
    assert (workspace.web_root() / fresh).exists()


def test_a_busy_port_is_an_error(server):
    with pytest.raises(OSError):
        WebServer(server.server_port, MAX_UPLOAD)


@pytest.mark.skipif(sys.platform == "darwin", reason="macOS has only 127.0.0.1")
def test_on_the_network_only_its_own_address_is_a_host():
    """127.0.0.2 stands in for the network's address: tests open no real one."""
    server = WebServer(0, MAX_UPLOAD, "127.0.0.2")
    seen: list = []
    server.on_pair = seen.append
    try:
        assert server.on_network
        assert server.link().startswith(f"http://127.0.0.2:{server.server_port}/#code=")
        assert server.socket.getsockname()[0] == "127.0.0.2"
        own = f"127.0.0.2:{server.server_port}"
        assert server.access.check_host([own]) == own
        with pytest.raises(AccessDenied):
            server.access.check_host([f"127.0.0.1:{server.server_port}"])
    finally:
        server.close()


def test_the_terminal_hears_of_each_browser(server):
    seen: list = []
    server.on_pair = seen.append
    Browser(server).pair(server)
    Browser(server).json("POST", "/api/pair", {"code": "wrong"})
    assert seen == ["127.0.0.1"]


@pytest.mark.parametrize(
    "header, status, content, sent",
    [
        (None, 200, b"0123456789", None),
        ("bytes=0-1", 206, b"01", "bytes 0-1/10"),
        ("bytes=7-", 206, b"789", "bytes 7-9/10"),
        ("bytes=-3", 206, b"789", "bytes 7-9/10"),
        ("bytes=8-99", 206, b"89", "bytes 8-9/10"),
        ("bytes=10-", 416, b"", "bytes */10"),
        ("bytes=5-2", 200, b"0123456789", None),
        ("bytes=0-1,4-5", 200, b"0123456789", None),
        ("nonsense", 200, b"0123456789", None),
    ],
)
def test_players_get_the_part_they_ask_for(
    server, browser, header, status, content, sent
):
    job = server.jobs.get(browser.new_job())
    path = job.folder / "a.mp4"
    path.write_bytes(b"0123456789")
    job.results = [web_jobs.Result(path, 10)]

    response, body = browser.send(
        "GET", f"/api/jobs/{job.id}/results/0?view=1", headers={"Range": header}
    )

    assert (response.status, body) == (status, content)
    assert response.getheader("Content-Range") == sent
    assert response.getheader("Content-Type") == "video/mp4"


def _job_with_a_video(browser) -> str:
    job = browser.new_job()
    status, reply = browser.upload(job, "a.mp4", b"\0\0\0\x20ftypisom")
    assert status == 201, reply
    return job


def test_slow_jobs_wait_in_line_and_photos_pass_them(
    server, browser, dummy_image, monkeypatch
):
    monkeypatch.setattr(web_jobs, "_require_ffmpeg", lambda: None)
    videos = [_job_with_a_video(browser) for _ in range(3)]
    photo = browser.new_job()
    browser.upload(photo, "a.jpg", dummy_image.read_bytes())
    with monkeypatch.context() as patch:
        _slow_process(patch)
        body = {"action": "video.mute", "files": [0], "values": {}}
        for job in videos:
            assert browser.json("POST", f"/api/jobs/{job}/run", body)[0] == 202
        ends = time.monotonic() + 10
        while server.jobs.get(videos[0]).process is None and time.monotonic() < ends:
            time.sleep(0.02)

    assert browser.run(photo, "images.strip", [0])["status"] == "done"
    replies = [browser.json("GET", f"/api/jobs/{job}")[1] for job in videos]
    assert [reply["ahead"] for reply in replies] == [0, 1, 2]
    assert replies[1]["action"] == "video.mute"
    assert replies[1]["files"][0]["name"] == "a.mp4"
    for job in reversed(videos):
        browser.json("POST", f"/api/jobs/{job}/stop")


def test_without_ffmpeg_the_page_says_what_to_do(browser, monkeypatch):
    from max_cli.core.engines import ffmpeg_base

    def missing(self, auto_resolve):
        raise RuntimeError("no FFmpeg")

    monkeypatch.setattr(ffmpeg_base.FFmpegEngine, "_resolve_ffmpeg", missing)
    job = _job_with_a_video(browser)
    status, reply = browser.json(
        "POST", f"/api/jobs/{job}/run", {"action": "video.mute", "files": [0]}
    )
    assert status == 400 and "setup-ffmpeg" in reply["error"]


def test_stop_ends_the_programs_a_job_started(tmp_path):
    import subprocess

    import psutil

    from max_cli.interface.web.process_tree import end_tree

    note = tmp_path / "child"
    code = (
        "import pathlib, subprocess, sys, time;"
        "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']);"
        "n = pathlib.Path(sys.argv[1]);"
        "n.with_suffix('.tmp').write_text(str(p.pid)); n.with_suffix('.tmp').replace(n);"
        "time.sleep(60)"
    )
    parent = subprocess.Popen([sys.executable, "-c", code, str(note)])
    ends = time.monotonic() + 20
    while not note.exists() and time.monotonic() < ends:
        time.sleep(0.05)
    child = psutil.Process(int(note.read_text(encoding="utf-8")))

    end_tree(parent.pid)

    parent.wait(timeout=10)
    child.wait(timeout=10)
    end_tree(parent.pid)  # gone already: no error


def _raw(server, data: bytes) -> bytes:
    with socket.create_connection(("127.0.0.1", server.server_port), 10) as connection:
        connection.sendall(data)
        answer = b""
        while chunk := connection.recv(65536):
            answer += chunk
    return answer


def test_a_bad_address_writes_nothing_to_the_terminal(server, caplog):
    host = f"127.0.0.1:{server.server_port}"
    # An open [ alone: older Pythons take any text between [ and ].
    request = f"GET http://\x1b[31m\x07/ HTTP/1.1\r\nHost: {host}\r\nConnection: close\r\n\r\n"
    assert _raw(server, request.encode("latin-1")).startswith(b"HTTP/1.1 400")
    status, _ = Browser(server).json(
        "POST", "/api/pair", '{"code": ' + "1" * 5001 + "}"
    )
    assert status in (400, 401)  # Python before 3.10.7 reads the number
    assert not caplog.records


def test_a_long_refused_upload_still_gets_its_reason(browser):
    job = browser.new_job()
    status, reply = browser.upload(job, "a.docx", bytes(DRAIN_BYTES * 4))
    assert status == 400 and "not this type" in reply["error"]


def test_one_device_leaves_room_for_the_others(server, browser, monkeypatch):
    from max_cli.interface.web import server as web_server

    monkeypatch.setattr(web_server, "MAX_PER_CLIENT", 3)
    held = [
        socket.create_connection(("127.0.0.1", server.server_port), 5) for _ in range(3)
    ]
    ends = time.monotonic() + 5
    while len(server._connections) < 3 and time.monotonic() < ends:
        time.sleep(0.01)
    with pytest.raises((OSError, http.client.HTTPException)):
        browser.json("GET", "/api/actions")
    with server._connections_lock:  # the same three, from another device
        for connection in server._connections:
            server._connections[connection] = "192.168.1.9"
    assert browser.json("GET", "/api/actions")[0] == 200
    for connection in held:
        connection.close()


def test_a_get_with_a_body_is_one_request(server):
    host = f"127.0.0.1:{server.server_port}"
    inner = f"GET /app.css HTTP/1.1\r\nHost: {host}\r\n\r\n"
    request = (
        f"GET / HTTP/1.1\r\nHost: {host}\r\nContent-Length: {len(inner)}\r\n\r\n{inner}"
    )
    assert _raw(server, request.encode()).count(b"HTTP/1.1 200") == 1


def test_removed_files_make_room(browser, monkeypatch, dummy_image):
    monkeypatch.setattr(web_jobs, "MAX_FILES", 2)
    job = browser.new_job()
    picture = dummy_image.read_bytes()
    assert browser.upload(job, "bad.jpg", b"no picture")[0] == 400
    assert browser.upload(job, "a.jpg", picture)[0] == 201
    assert browser.upload(job, "b.jpg", picture)[0] == 201
    assert browser.upload(job, "c.jpg", picture)[0] == 400
    assert browser.json("DELETE", f"/api/jobs/{job}/files/1")[0] == 200
    assert browser.upload(job, "c.jpg", picture)[0] == 201


def test_start_over_during_an_upload_leaves_nothing(server, browser):
    job = server.jobs.create()

    class Slow:
        sent = 0

        def read(self, size=-1):
            self.sent += 1
            if self.sent == 2:
                server.jobs.remove(job)
            return b"\xff\xd8\xff" + bytes(size - 3)

    size = 2 * web_jobs.CHUNK_BYTES
    with pytest.raises((OSError, web_jobs.ResourceNotFoundError)):
        server.jobs.add_file(job, "private.jpg", size, Slow())
    assert not job.folder.exists()


@pytest.mark.parametrize("way", ["download", "upload"])
def test_stopping_max_during_a_transfer_leaves_nothing(way):
    server = WebServer(0, 50_000_000)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    paired = Browser(server).pair(server)
    job = server.jobs.get(paired.new_job())
    headers = {"Host": paired.host, "Cookie": paired.cookie}
    connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=10)
    if way == "download":
        path = job.folder / "big.mp4"
        path.write_bytes(bytes(40_000_000))
        job.results = [web_jobs.Result(path, 40_000_000)]
        connection.request("GET", f"/api/jobs/{job.id}/results/0", headers=headers)
        assert connection.getresponse().read(1000)
    else:
        headers.update({"Origin": f"http://{paired.host}", "X-Max-Request": "1"})
        headers["Content-Length"] = "40000000"
        path = f"/api/jobs/{job.id}/files?name=a.mp4"
        connection.request("PUT", path, bytes(2_000_000), headers)
        ends = time.monotonic() + 10
        while not list(job.folder.rglob("a.mp4")) and time.monotonic() < ends:
            time.sleep(0.02)

    server.shutdown()
    server.close()

    assert not job.folder.exists()
    connection.close()


def test_forms_from_several_files_stay_apart(browser, tmp_path):
    import json as json_module

    job = browser.new_job()
    for name in ("Ann", "Bob"):
        path = _form(tmp_path / f"{name}.pdf", name)
        browser.upload(job, path.name, path.read_bytes())
    reply = browser.run(job, "pdf.form-data", [0, 1])
    assert reply["fields"] == {"Ann.pdf: name": "Ann", "Bob.pdf: name": "Bob"}

    log = (Path.home() / ".max_cli" / "activity_log.json").read_text("utf-8")
    entries = json_module.loads(log)
    assert entries and '"Ann"' not in log


def _form(path: Path, value: str) -> Path:
    import pymupdf

    with pymupdf.open() as doc:
        widget = pymupdf.Widget()
        widget.field_name, widget.field_value = "name", value
        widget.field_type = pymupdf.PDF_WIDGET_TYPE_TEXT
        widget.rect = pymupdf.Rect(50, 50, 250, 80)
        doc.new_page().add_widget(widget)
        doc.save(path)
    return path


def test_too_many_jobs_are_refused_until_one_is_idle(server, browser, monkeypatch):
    monkeypatch.setattr(web_jobs, "MAX_JOBS", 2)
    first = browser.new_job()
    browser.new_job()

    status, reply = browser.json("POST", "/api/jobs", {})
    assert (status, "too many jobs" in reply["error"]) == (400, True)

    server.jobs.get(first).touched -= web_jobs.IDLE_SECONDS + 1
    browser.new_job()
    assert browser.json("GET", f"/api/jobs/{first}")[0] == 404


KEY = "0123456789abcdef"


def _begin_upload(browser, job: str, content: bytes, sent: int, key: str = KEY):
    """An upload whose connection still stands after `sent` bytes."""
    connection = socket.create_connection(("127.0.0.1", browser.port))
    head = (
        f"PUT /api/jobs/{job}/files?name=photo.jpg&key={key} HTTP/1.1\r\n"
        f"Host: {browser.host}\r\nOrigin: http://{browser.host}\r\n"
        f"X-Max-Request: 1\r\nCookie: {browser.cookie}\r\n"
        f"Content-Length: {len(content)}\r\n\r\n"
    )
    connection.sendall(head.encode() + content[:sent])
    return connection


def _until(ready) -> None:
    ends = time.monotonic() + 10
    while not ready() and time.monotonic() < ends:
        time.sleep(0.02)
    assert ready()


def _arrived(browser, job: str) -> dict:
    return browser.json("GET", f"/api/jobs/{job}")[1]["arrived"]


def _send_rest(browser, job: str, content: bytes, start: int):
    path = f"/api/jobs/{job}/files?name=photo.jpg&key={KEY}&from={start}"
    return browser.json("PUT", path, content[start:])


def test_an_upload_goes_on_where_the_connection_dropped(server, browser, dummy_image):
    job, content = browser.new_job(), dummy_image.read_bytes()
    half = len(content) // 2

    _begin_upload(browser, job, content, half).close()
    _until(lambda: _arrived(browser, job) == {KEY: half})
    status, file = _send_rest(browser, job, content, half)

    assert (status, file["size"]) == (201, len(content))
    _, shown = browser.json("GET", f"/api/jobs/{job}")
    assert (shown["arrived"], shown["files"][0]["key"]) == ({}, KEY)
    stored = server.jobs.get(job).uploads[file["number"]].path
    assert stored.read_bytes() == content


def test_a_new_connection_takes_over_from_a_silent_one(
    server, browser, dummy_image, monkeypatch
):
    """A phone that changed network: Max still waits on the old connection."""
    monkeypatch.setattr(web_jobs, "CHUNK_BYTES", 10)
    job, content = browser.new_job(), dummy_image.read_bytes()
    old = _begin_upload(browser, job, content, 100)
    _until(lambda: _arrived(browser, job) == {KEY: 100})

    status, file = _send_rest(browser, job, content, 50)
    old.sendall(b"late bytes that must not land" * 10)
    old.close()

    assert status == 201
    stored = server.jobs.get(job).uploads[file["number"]].path
    assert stored.read_bytes() == content


@pytest.mark.parametrize("start", [1, 200])
def test_a_gap_or_another_length_is_refused(browser, dummy_image, start):
    job, content = browser.new_job(), dummy_image.read_bytes()
    _begin_upload(browser, job, content, 100).close()
    _until(lambda: _arrived(browser, job) == {KEY: 100})
    longer = content if start == 200 else content + b"x"

    assert _send_rest(browser, job, longer, start)[0] == 400


def test_a_resumed_upload_keeps_to_the_limit(server, browser):
    job = browser.new_job()
    path = f"/api/jobs/{job}/files?name=photo.jpg&key={KEY}&from={MAX_UPLOAD}"

    status, reply = browser.json("PUT", path, b"more")

    assert status == 400 and "over the limit" in reply["error"]


def test_an_unfinished_upload_can_be_dropped(server, browser, dummy_image):
    job, content = browser.new_job(), dummy_image.read_bytes()
    _begin_upload(browser, job, content, 100).close()
    _until(lambda: _arrived(browser, job) == {KEY: 100})
    _until(lambda: not server.jobs.get(job).partials[KEY].connection)

    assert browser.json("DELETE", f"/api/jobs/{job}/uploads/{KEY}")[0] == 200

    assert _arrived(browser, job) == {}
    assert not list((workspace.web_root() / job).rglob("photo.jpg"))


def test_a_run_forgets_an_upload_nobody_finished(server, browser, dummy_image):
    job, content = browser.new_job(), dummy_image.read_bytes()
    _, file = browser.upload(job, "whole.jpg", content)
    _begin_upload(browser, job, content, 100).close()
    _until(lambda: _arrived(browser, job) == {KEY: 100})
    _until(lambda: not server.jobs.get(job).partials[KEY].connection)

    browser.run(job, "images.compress", [file["number"]])

    assert _arrived(browser, job) == {}


def test_a_running_job_says_how_far_it_is(tmp_path):
    job = web_jobs.Job(tmp_path, status=web_jobs.RUNNING)
    assert job.to_dict()["progress"] is None

    (tmp_path / web_jobs.PROGRESS_FILE).write_text(
        '{"run": 2, "runs": 3, "share": 0.5}', encoding="utf-8"
    )
    assert job.to_dict()["progress"] == {"run": 2, "runs": 3, "share": 0.5}

    (tmp_path / web_jobs.PROGRESS_FILE).unlink()  # being replaced just now
    assert job.to_dict()["progress"]["share"] == 0.5

    job.status = web_jobs.DONE
    assert job.to_dict()["progress"] is None


@pytest.mark.parametrize("target", ["GET /", "POST /api/pair"])
def test_a_slow_drip_loses_its_place(server, monkeypatch, target):
    """Each byte starts the socket's own timeout again."""
    monkeypatch.setattr(web_server, "ENTRY_SECONDS", 1)
    host = f"127.0.0.1:{server.server_port}"
    head = f"{target} HTTP/1.1\r\nHost: {host}\r\n"
    if "pair" in target:
        head += (
            f"Origin: http://{host}\r\nX-Max-Request: 1\r\nContent-Length: 500\r\n\r\n"
        )
    started = time.monotonic()
    with socket.create_connection(("127.0.0.1", server.server_port)) as connection:
        connection.sendall(head.encode())
        with pytest.raises(OSError):
            while time.monotonic() - started < 10:
                connection.sendall(b"x")
                time.sleep(0.05)
    _until(lambda: not server._connections)


def test_a_slow_upload_from_a_paired_browser_goes_on(
    server, browser, dummy_image, monkeypatch
):
    monkeypatch.setattr(web_server, "ENTRY_SECONDS", 0.5)
    job, content = browser.new_job(), dummy_image.read_bytes()
    with _begin_upload(browser, job, content, 100) as connection:
        time.sleep(1.5)
        connection.sendall(content[100:])
        assert connection.recv(100).startswith(b"HTTP/1.1 201")
