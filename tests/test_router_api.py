import pytest

from router_api import RouterAuthError, RouterCommandError, RouterConnectionError, RouterOSApi, encode_length


@pytest.mark.parametrize("n,expected", [
    (0, b"\x00"), (0x7F, b"\x7f"), (0x80, b"\x80\x80"), (0x3FFF, b"\xbf\xff"),
    (0x4000, b"\xc0\x40\x00"), (0x1FFFFF, b"\xdf\xff\xff"), (0x200000, b"\xe0\x20\x00\x00"),
])
def test_encode_length(n, expected):
    assert encode_length(n) == expected


def _api(fake):
    return RouterOSApi("127.0.0.1", fake.port, timeout=3)


def test_login_and_print(fake):
    api = _api(fake)
    api.connect()
    api.login("api", "secret")
    rows = api.talk("/ip/hotspot/user/print")
    assert {r["name"] for r in rows} == {"alice", "bob"}
    assert api.talk("/ip/hotspot/user/print", queries={"name": "bob"})[0][".id"] == "*2"
    api.close()


def test_bad_password_raises_auth_error(fake):
    api = _api(fake)
    api.connect()
    with pytest.raises(RouterAuthError):
        api.login("api", "wrong")
    api.close()


def test_trap_raises_command_error_and_session_survives(fake):
    api = _api(fake)
    api.connect()
    api.login("api", "secret")
    with pytest.raises(RouterCommandError):
        api.talk("/ip/hotspot/user/remove", {".id": "*999"})
    assert api.talk("/system/identity/print")[0]["name"] == "FakeRouter"
    api.close()


def test_long_value_roundtrip_and_no_injection(fake):
    api = _api(fake)
    api.connect()
    api.login("api", "secret")
    sneaky = "x\n/ip/hotspot/user/remove\n=.id=*1"
    api.talk("/ip/hotspot/user/add", {"name": sneaky, "password": "p", "profile": "1Mbps"})
    names = {r["name"] for r in api.talk("/ip/hotspot/user/print")}
    assert sneaky in names and "alice" in names  # the embedded text was data, not a command
    api.close()


def test_connection_refused():
    api = RouterOSApi("127.0.0.1", 1, timeout=1)
    with pytest.raises(RouterConnectionError):
        api.connect()
