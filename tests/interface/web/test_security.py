"""Who may use the page: the code, the session, and the Host and Origin checks."""

import time
from email.message import Message

import pytest

from max_cli.interface.web import security
from max_cli.interface.web.security import Access, AccessDenied

HOST = "127.0.0.1:8710"


@pytest.fixture
def access():
    return Access(8710, ("127.0.0.1", "localhost"))


def _headers(**values: str) -> Message:
    message = Message()
    for name, value in values.items():
        message[name.replace("_", "-")] = value
    return message


def _session(cookie: str) -> str:
    return cookie.split(";")[0]


def test_a_code_works_once(access):
    code = access.new_code()
    cookie = access.pair(code)

    access.check_session(_session(cookie))
    assert "HttpOnly" in cookie and "SameSite=Strict" in cookie
    with pytest.raises(AccessDenied):
        access.pair(code)


@pytest.mark.parametrize("code", ["", "wrong", "caf\u00e9", "\ud800"])
def test_a_wrong_code_is_refused(access, code):
    with pytest.raises(AccessDenied):
        access.pair(code)  # no code was made yet
    access.new_code()
    with pytest.raises(AccessDenied):
        access.pair(code)


def test_an_old_code_is_refused(access, monkeypatch):
    code = access.new_code()
    later = time.monotonic() + security.CODE_SECONDS + 1
    monkeypatch.setattr(security.time, "monotonic", lambda: later)
    with pytest.raises(AccessDenied):
        access.pair(code)


def test_a_session_ends(access, monkeypatch):
    session = _session(access.pair(access.new_code()))
    later = time.monotonic() + security.SESSION_SECONDS + 1
    monkeypatch.setattr(security.time, "monotonic", lambda: later)
    with pytest.raises(AccessDenied):
        access.check_session(session)


@pytest.mark.parametrize("cookie", [None, "", "max_session_8710=", "other=1", "=;=;"])
def test_no_session_no_entry(access, cookie):
    access.pair(access.new_code())
    with pytest.raises(AccessDenied):
        access.check_session(cookie)


@pytest.mark.parametrize(
    "hosts",
    [
        [],
        ["evil.example:8710"],
        ["127.0.0.1"],
        ["127.0.0.1:9"],
        ["127.0.0.1:8710.evil.example"],
        [HOST, HOST],
    ],
)
def test_other_hosts_are_refused(access, hosts):
    with pytest.raises(AccessDenied):
        access.check_host(hosts)


def test_our_hosts_pass(access):
    assert access.check_host([HOST]) == HOST
    assert access.check_host(["LOCALHOST:8710"]) == "localhost:8710"


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"X_Max_Request": "1"},  # no Origin
        {"Origin": f"http://{HOST}"},  # no header of ours
        {"Origin": "http://evil.example", "X_Max_Request": "1"},
        {"Origin": "null", "X_Max_Request": "1"},
        {"Origin": f"https://{HOST}", "X_Max_Request": "1"},
        {
            "Origin": f"http://{HOST}",
            "X_Max_Request": "1",
            "Sec_Fetch_Site": "cross-site",
        },
    ],
)
def test_a_change_needs_our_own_page(access, headers):
    with pytest.raises(AccessDenied):
        access.check_origin(_headers(**headers), HOST, changes=True)


def test_our_own_page_passes(access):
    access.check_origin(
        _headers(
            Origin=f"http://{HOST}", X_Max_Request="1", Sec_Fetch_Site="same-origin"
        ),
        HOST,
        changes=True,
    )
    access.check_origin(_headers(), HOST, changes=False)


def test_another_site_cannot_read_either(access):
    for headers in ({"Sec_Fetch_Site": "cross-site"}, {"Origin": "http://evil"}):
        with pytest.raises(AccessDenied):
            access.check_origin(_headers(**headers), HOST, changes=False)


@pytest.mark.parametrize(
    "other", ['prefs={"a":1}', "a=b c", "a@b=1", "flag", 'open="x', "caf\u00e9=1"]
)
def test_another_programs_cookie_changes_nothing(access, other):
    """Every program on 127.0.0.1 shares its cookies."""
    session = _session(access.pair(access.new_code()))
    access.check_session(f"{other}; {session}")
    access.check_session(f"{session}; {other}")


def test_port_80_goes_without_saying():
    access = Access(80, ("127.0.0.1",))
    assert access.check_host(["127.0.0.1"]) == "127.0.0.1"
    with pytest.raises(AccessDenied):
        Access(8710, ("127.0.0.1",)).check_host(["127.0.0.1"])
