"""Tests for the web server, WiFi manager, and network test."""

import io
import subprocess
import threading
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional
from unittest.mock import MagicMock

import pytest
from flask.testing import FlaskClient

from storage import library_db
from transfer import network_test, web_server, wifi_manager

# pylint: disable=missing-function-docstring,protected-access


class FakeCommands:  # pylint: disable=too-few-public-methods
    """Stands in for subprocess.run: records commands and replies by matching their text."""

    def __init__(self, replies: dict[str, Any]) -> None:
        self.replies = replies
        self.calls: list[str] = []

    def __call__(self, cmd: list[str], **kwargs: Any) -> "subprocess.CompletedProcess[str]":
        text = " ".join(cmd)
        self.calls.append(text)
        reply = next((value for key, value in self.replies.items() if key in text), "")
        if isinstance(reply, Exception):
            raise reply
        return subprocess.CompletedProcess(cmd, 0, stdout=reply, stderr="")


def _fake(monkeypatch: pytest.MonkeyPatch, replies: dict[str, Any]) -> FakeCommands:
    fake = FakeCommands(replies)
    monkeypatch.setattr(subprocess, "run", fake)
    return fake


# ── web server: books ────────────────────────────────────────────────────────

@pytest.fixture(name="changed")
def _changed() -> MagicMock:
    return MagicMock()


@pytest.fixture(name="client")
def _client(books: Path, changed: MagicMock) -> FlaskClient:  # pylint: disable=unused-argument
    return web_server.create_app(on_library_changed=changed).test_client()


def _upload(client: FlaskClient, name: str, data: bytes = b"text") -> Any:
    return client.post("/api/upload", data={"file": (io.BytesIO(data), name)})


def test_upload_list_download_delete(client: FlaskClient, changed: MagicMock) -> None:
    assert b".epub" in client.get("/").data
    assert _upload(client, "Été.txt", b"hello").status_code == 200
    book = client.get("/api/books").get_json()[0]
    assert book["title"] == "Été"
    assert client.get(f"/api/download/{book['id']}").data == b"hello"
    assert client.delete(f"/api/books/{book['id']}").status_code == 200
    assert client.get("/api/books").get_json() == []
    assert changed.call_count == 2
    assert client.delete(f"/api/books/{book['id']}").status_code == 404
    assert client.get(f"/api/download/{book['id']}").status_code == 404


def test_upload_never_overwrites(client: FlaskClient, books: Path) -> None:
    for data in (b"1", b"2", b"3"):
        _upload(client, "a.txt", data)
    assert {p.name: p.read_bytes() for p in books.iterdir()} == {
        "a.txt": b"1", "a_1.txt": b"2", "a_2.txt": b"3"}


@pytest.mark.parametrize("name", ["../evil.txt", "/tmp/evil.txt", "..\\..\\evil.txt", "a/../../evil.txt"])
def test_upload_stays_in_books_dir(client: FlaskClient, books: Path, name: str) -> None:
    assert _upload(client, name).status_code == 200
    assert len(list(books.iterdir())) == 1
    assert not list(books.parent.glob("*evil.txt"))


@pytest.mark.parametrize("name", ["a.exe", "noext", ".txt", ".."])
def test_upload_rejects_other_files(client: FlaskClient, books: Path, name: str) -> None:
    assert _upload(client, name).status_code == 400
    assert not list(books.iterdir())


def test_upload_rejects_protected_book(
    client: FlaskClient, books: Path, changed: MagicMock, mobi_header: Callable[[int], bytes]
) -> None:
    response = _upload(client, "a.azw", mobi_header(2))
    assert response.status_code == 422 and "DRM" in response.get_json()["error"]
    assert not list(books.iterdir()) and not library_db.list_books()
    changed.assert_not_called()


def test_upload_reports_unreadable_book(client: FlaskClient) -> None:
    response = _upload(client, "a.epub", b"junk")
    assert response.status_code == 422 and "could not read" in response.get_json()["error"]


def test_upload_without_file(client: FlaskClient) -> None:
    assert client.post("/api/upload").status_code == 400


def test_delete_failure_is_reported(client: FlaskClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(library_db, "delete_book", MagicMock(side_effect=PermissionError("denied")))
    response = client.delete("/api/books/1")
    assert response.status_code == 500 and "denied" in response.get_json()["error"]


# ── web server: WiFi ─────────────────────────────────────────────────────────

_WIFI_ROUTES = [("GET", "/wifi"), ("GET", "/wifi/current"), ("GET", "/wifi/profiles"), ("GET", "/wifi/scan"),
                ("GET", "/wifi/status"), ("POST", "/wifi/connect"), ("POST", "/wifi/connect-saved"),
                ("POST", "/wifi/hotspot/start"), ("POST", "/wifi/hotspot/stop")]


@pytest.mark.parametrize("method, url", _WIFI_ROUTES)
def test_wifi_routes_without_network_manager(client: FlaskClient, method: str, url: str) -> None:
    assert client.open(url, method=method).status_code == 503


def test_wifi_routes() -> None:
    wifi, connected = MagicMock(), MagicMock()
    wifi.configure_mock(HOTSPOT_SSID="S", HOTSPOT_PASSWORD="P", HOTSPOT_IP="1.2.3.4")
    wifi.get_status.return_value = {"connected": True}
    wifi.get_saved_profiles.return_value = ["Home"]
    wifi.scan_networks.return_value = []
    wifi.get_connect_result.return_value = {"status": "idle"}
    wifi.start_hotspot.return_value = wifi.stop_hotspot.return_value = True
    client = web_server.create_app(wifi_mgr=wifi, on_wifi_connected=connected).test_client()

    page = client.get("/wifi").get_data(as_text=True)
    assert "innerHTML" not in page  # network names must never be inserted as HTML
    assert client.get("/wifi/current").get_json() == {"connected": True}
    assert client.get("/wifi/profiles").get_json() == ["Home"]
    assert client.get("/wifi/scan").get_json() == []
    assert client.get("/wifi/status").get_json() == {"status": "idle"}
    assert client.post("/wifi/hotspot/start").get_json()["url"] == "http://1.2.3.4:8080/wifi"
    assert client.post("/wifi/hotspot/stop").get_json() == {"ok": True}
    assert client.post("/wifi/connect", json={}).status_code == 400
    assert client.post("/wifi/connect-saved", json={}).status_code == 400

    assert client.post("/wifi/connect", json={"ssid": " Net ", "password": "pw"}).status_code == 202
    assert wifi.connect_async.call_args.args[:2] == ("Net", "pw")
    assert client.post("/wifi/connect-saved", json={"profile": "Home"}).status_code == 202
    for call in (wifi.connect_async, wifi.connect_saved_async):
        wifi.stop_hotspot.reset_mock()
        connected.reset_mock()
        on_done = call.call_args.args[-1]
        on_done(None)
        connected.assert_not_called()
        on_done("10.0.0.9")
        connected.assert_called_once_with("10.0.0.9")
        wifi.stop_hotspot.assert_called_once()


def test_web_server_start(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(web_server, "get_local_ip", lambda: "10.0.0.1")
    server = web_server.WebServer()
    running = threading.Event()
    monkeypatch.setattr(server._app, "run", lambda **kwargs: running.set())
    assert server.start() == "10.0.0.1"
    assert running.wait(5)


# ── WiFi manager ─────────────────────────────────────────────────────────────

@pytest.fixture(autouse=True)
def _reset_wifi(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(wifi_manager, "_available", None)
    monkeypatch.setattr(wifi_manager, "_hotspot_active", False)
    monkeypatch.setattr(wifi_manager, "_connect_result", {"status": "idle"})
    monkeypatch.setattr(wifi_manager, "get_local_ip", lambda: "10.0.0.5")


@pytest.mark.parametrize("line, fields", [
    ("yes:Home", ["yes", "Home"]),
    (r"yes:My\:Net:70:WPA2", ["yes", "My:Net", "70", "WPA2"]),
    (r"back\\slash:x", ["back\\slash", "x"]),
    ("a::", ["a", "", ""]),
])
def test_split_terse(line: str, fields: list[str]) -> None:
    assert wifi_manager._split_terse(line) == fields


def test_is_available_is_cached(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/nmcli")
    fake = _fake(monkeypatch, {})
    assert wifi_manager.is_available() and wifi_manager.is_available()
    assert len(fake.calls) == 1


def test_is_unavailable_without_nmcli(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("shutil.which", lambda name: None)
    assert not wifi_manager.is_available()


def test_status(monkeypatch: pytest.MonkeyPatch) -> None:
    _fake(monkeypatch, {"active,ssid": "no:Other\nyes:My\\:Net\n"})
    assert wifi_manager.get_status() == {
        "connected": True, "ssid": "My:Net", "ip": "10.0.0.5", "hotspot": False}
    _fake(monkeypatch, {"active,ssid": OSError("missing")})
    assert not wifi_manager.get_status()["connected"]


def test_scan_networks(monkeypatch: pytest.MonkeyPatch) -> None:
    _fake(monkeypatch, {"active,ssid": "yes:Home\n",
                        "SSID,SIGNAL": "Weak:10:WPA2\nHome:50:WPA2\nHome:80:WPA2\n:99:\nOdd:x:\n"})
    networks = wifi_manager.scan_networks()
    assert [(n["ssid"], n["signal"], n["connected"]) for n in networks] == [
        ("Home", 80, True), ("Weak", 10, False), ("Odd", 0, False)]


def test_saved_profiles(monkeypatch: pytest.MonkeyPatch) -> None:
    _fake(monkeypatch, {"con show": "Home:802-11-wireless\nA\\:B:802-11-wireless\n"
                                    "Wired:802-3-ethernet\nPiBook-Setup:802-11-wireless\n"})
    assert wifi_manager.get_saved_profiles() == ["Home", "A:B"]


def _connect(start: Any, *args: str) -> Optional[str]:
    """Call an async connect function and wait for its on_done result."""
    finished = threading.Event()
    result: list[Optional[str]] = []

    def on_done(ip: Optional[str]) -> None:
        result.append(ip)
        finished.set()

    start(*args, on_done)
    assert finished.wait(5)
    return result[0]


def test_connect(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _fake(monkeypatch, {"con show": "Old:802-11-wireless\n"})
    assert _connect(wifi_manager.connect_async, "New", "secret") == "10.0.0.5"
    assert not any("con delete" in call for call in fake.calls)
    assert any("wifi-sec.psk secret" in call for call in fake.calls)
    assert fake.calls[-1] == "sudo nmcli con up New ifname wlan0"
    assert wifi_manager.get_connect_result() == {"status": "ok", "ssid": "New", "ip": "10.0.0.5"}

    fake.calls.clear()
    _connect(wifi_manager.connect_async, "Old", "")
    assert "sudo nmcli con delete Old" in fake.calls
    assert not any("wifi-sec" in call for call in fake.calls)


@pytest.mark.parametrize("error, message", [
    (subprocess.CalledProcessError(4, "nmcli", stderr="Secrets were required\n"), "Secrets were required"),
    (subprocess.CalledProcessError(4, "nmcli", stderr=""), "Connection failed"),
    (subprocess.TimeoutExpired("nmcli", 30), "Timed out"),
    (FileNotFoundError("sudo"), "Connection failed"),
])
def test_connect_failure(monkeypatch: pytest.MonkeyPatch, error: Exception, message: str) -> None:
    _fake(monkeypatch, {"con up": error})
    assert _connect(wifi_manager.connect_saved_async, "Home") is None
    result = wifi_manager.get_connect_result()
    assert (result["status"], result["message"]) == ("error", message)


def test_hotspot(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _fake(monkeypatch, {})
    assert wifi_manager.start_hotspot()
    assert wifi_manager.get_status()["hotspot"]
    assert wifi_manager.stop_hotspot()
    assert not wifi_manager.get_status()["hotspot"]
    assert "sudo nmcli con delete PiBook-Setup" in fake.calls
    _fake(monkeypatch, {"nmcli": subprocess.CalledProcessError(1, "nmcli")})
    assert not wifi_manager.start_hotspot()
    assert not wifi_manager.stop_hotspot()


# ── network test ─────────────────────────────────────────────────────────────

_PING_OK = ("3 packets transmitted, 3 received, 0% packet loss, time 2003ms\n"
            "rtt min/avg/max/mdev = 11.1/14.4/17.0/1.0 ms\n")
_ROUTE = "default via 192.168.1.1 dev wlan0 proto dhcp\n"


@pytest.mark.parametrize("replies, expected", [
    ({"ip -4": _ROUTE, "DHCP4": "DHCP4.OPTION[4]:dhcp_server_identifier = 192.168.1.2\n"},
     ("DHCP server", "192.168.1.2")),
    ({"ip -4": _ROUTE, "DHCP4": FileNotFoundError()}, ("Gateway", "192.168.1.1")),
    ({}, ("DHCP server", "")),
])
def test_find_dhcp_server(monkeypatch: pytest.MonkeyPatch, replies: dict[str, Any],
                          expected: tuple[str, str]) -> None:
    _fake(monkeypatch, replies)
    assert network_test.find_dhcp_server() == expected


@pytest.mark.parametrize("output, expected", [
    (_PING_OK, "OK \u2022 3/3 replies \u2022 14 ms average"),
    ("3 packets transmitted, 1 received, 66% packet loss\n", "OK \u2022 1/3 replies"),
    ("3 packets transmitted, 0 received, 100% packet loss\n", "FAILED \u2022 no reply"),
    (subprocess.TimeoutExpired("ping", 1), "FAILED \u2022 could not run ping"),
])
def test_ping(monkeypatch: pytest.MonkeyPatch, output: Any, expected: str) -> None:
    _fake(monkeypatch, {"ping": output})
    assert network_test.ping("8.8.8.8") == expected


def test_network_test_run(monkeypatch: pytest.MonkeyPatch) -> None:
    _fake(monkeypatch, {"ping": _PING_OK})
    dhcp, internet = network_test.run()
    assert dhcp == {"title": "DHCP server: none", "subtitle": "FAILED \u2022 not connected to a network"}
    assert internet["title"] == "Internet: 8.8.8.8" and internet["subtitle"].startswith("OK")


def test_local_ip(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.undo()  # the real function; connecting a UDP socket sends nothing
    assert wifi_manager.get_local_ip().count(".") == 3
    offline = MagicMock()
    offline.__enter__.return_value.connect.side_effect = OSError("unreachable")
    monkeypatch.setattr(wifi_manager, "socket", SimpleNamespace(
        AF_INET=2, SOCK_DGRAM=2, socket=lambda *args: offline))
    assert wifi_manager.get_local_ip() == "127.0.0.1"
