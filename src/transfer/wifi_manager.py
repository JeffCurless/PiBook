"""WiFi configuration manager for PiBook.

Wraps nmcli for network scanning, connecting, and hotspot management.
All write operations require sudo (the service user has no logind session,
so polkit denies NM write ops — nmcli is listed in /etc/sudoers.d/pibook).
Read-only operations run without sudo.

Hotspot mode creates a temporary AP ("PiBook-Setup") using NetworkManager's
built-in shared-IP mode, which automatically assigns 10.42.0.1 to wlan0 and
runs dnsmasq for DHCP on 10.42.0.0/24.
"""

import logging
import re
import shutil
import socket
import subprocess
import threading
from typing import Any, Callable, Optional

log = logging.getLogger(__name__)

HOTSPOT_SSID     = "PiBook-Setup"
HOTSPOT_PASSWORD = "pibook123"
HOTSPOT_CON_NAME = "PiBook-Setup"
HOTSPOT_IP       = "10.42.0.1"

# Module-level state
_hotspot_active = False  # pylint: disable=invalid-name
_connect_result: dict[str, str] = {"status": "idle"}
_result_lock = threading.Lock()

# Availability cached at first call
_available: Optional[bool] = None  # pylint: disable=invalid-name
_avail_lock = threading.Lock()

# Everything subprocess.run() raises when a command is missing, fails, or times out
_RUN_ERRORS = (OSError, subprocess.SubprocessError)


def _split_terse(line: str) -> list[str]:
    """Split a line of `nmcli -t` output, where colons inside values are escaped as "\\:"."""
    return [re.sub(r"\\(.)", r"\1", field) for field in re.findall(r"(?:^|:)((?:\\.|[^:\\])*)", line)]


def is_available() -> bool:
    """Return True if NetworkManager (nmcli) is running and accessible."""
    global _available  # pylint: disable=global-statement
    with _avail_lock:
        if _available is not None:
            return _available
        if not shutil.which("nmcli"):
            _available = False
            return False
        try:
            r = subprocess.run(
                ["nmcli", "general", "status"],
                capture_output=True, timeout=5, check=False,
            )
            _available = r.returncode == 0
        except _RUN_ERRORS:
            _available = False
        return _available


def get_status() -> dict[str, Any]:
    """Return current WiFi status (no sudo required).

    Returns:
        {"connected": bool, "ssid": str, "ip": str, "hotspot": bool}
    """
    ssid = ""
    connected = False
    hotspot = _hotspot_active
    try:
        r = subprocess.run(
            ["nmcli", "-t", "-f", "active,ssid", "dev", "wifi"],
            capture_output=True, text=True, timeout=5, check=False,
        )
        for line in r.stdout.splitlines():
            active, *rest = _split_terse(line)
            if active == "yes" and rest:
                ssid = rest[0].strip()
                connected = True
                break
    except _RUN_ERRORS as e:
        log.debug("get_status nmcli failed: %s", e)

    ip = get_local_ip()
    return {"connected": connected, "ssid": ssid, "ip": ip, "hotspot": hotspot}


def scan_networks() -> list[dict[str, Any]]:
    """Scan for available WiFi networks (no sudo required).

    Returns a list of dicts sorted by signal (descending):
        [{"ssid": str, "signal": int, "security": str, "connected": bool}]
    """
    current_ssid = get_status().get("ssid", "")

    # The CYW43438 chip on RPi Zero 2 W cannot scan other channels while
    # connected; --rescan yes only returns the associated network.  Read
    # the cached results instead and rely on get_saved_profiles() for
    # known-network selection.
    results: dict[str, dict[str, Any]] = {}  # keyed by SSID, keep highest signal
    try:
        r = subprocess.run(
            ["nmcli", "-t", "-f", "SSID,SIGNAL,SECURITY", "dev", "wifi",
             "list", "ifname", "wlan0"],
            capture_output=True, text=True, timeout=10, check=False,
        )
        for line in r.stdout.splitlines():
            parts = _split_terse(line)
            if len(parts) < 2:
                continue
            ssid = parts[0].strip()
            if not ssid:
                continue  # skip hidden networks
            try:
                signal = int(parts[1].strip())
            except ValueError:
                signal = 0
            security = parts[2].strip() if len(parts) > 2 else ""
            if ssid not in results or results[ssid]["signal"] < signal:
                results[ssid] = {
                    "ssid": ssid,
                    "signal": signal,
                    "security": security,
                    "connected": (ssid == current_ssid),
                }
    except _RUN_ERRORS as e:
        log.warning("scan_networks failed: %s", e)

    return sorted(results.values(), key=lambda n: n["signal"], reverse=True)


def _activate_async(ssid: str, commands: list[tuple[list[str], int]],
                    on_done: Callable[[Optional[str]], None]) -> None:
    """Run (nmcli command, timeout) pairs in a background thread, stopping at the first failure.

    Records progress for get_connect_result(), then calls on_done(new_ip), or on_done(None)
    if a command failed.
    """
    _set_result({"status": "connecting", "ssid": ssid})

    def _worker() -> None:
        """Run the commands and publish the outcome."""
        try:
            for command, timeout in commands:
                subprocess.run(command, capture_output=True, text=True, timeout=timeout, check=True)
        except _RUN_ERRORS as e:
            if isinstance(e, subprocess.TimeoutExpired):
                msg = "Timed out"
            else:
                msg = (getattr(e, "stderr", None) or "").strip() or "Connection failed"
            log.error("WiFi connection failed: %s", msg)
            _set_result({"status": "error", "ssid": ssid, "message": msg})
            on_done(None)
            return
        new_ip = get_local_ip()
        _set_result({"status": "ok", "ssid": ssid, "ip": new_ip})
        log.info("Connected to %s, IP=%s", ssid, new_ip)
        on_done(new_ip)

    threading.Thread(target=_worker, daemon=True, name="wifi-connect").start()


def connect_async(ssid: str, password: str,
                  on_done: Callable[[Optional[str]], None]) -> None:
    """Connect to a WiFi network in a background thread.

    Calls on_done(new_ip) on success, on_done(None) on failure/timeout.
    Uses a named profile, so NetworkManager keeps the credentials and reconnects
    automatically after a reboot.
    """
    add_cmd = ["sudo", "nmcli", "con", "add", "type", "wifi",
               "con-name", ssid, "ifname", "wlan0", "ssid", ssid]
    if password:
        add_cmd += ["wifi-sec.key-mgmt", "wpa-psk", "wifi-sec.psk", password]
    commands = [(add_cmd, 15),
                (["sudo", "nmcli", "con", "up", ssid, "ifname", "wlan0"], 30)]
    if ssid in get_saved_profiles():
        # Start from a clean state rather than adding a second profile of the same name
        commands.insert(0, (["sudo", "nmcli", "con", "delete", ssid], 10))
    _activate_async(ssid, commands, on_done)


def get_connect_result() -> dict[str, str]:
    """Return the latest connection attempt result (thread-safe)."""
    with _result_lock:
        return dict(_connect_result)


def get_saved_profiles() -> list[str]:
    """Return saved WiFi connection profile names from NetworkManager.

    Returns list of SSID/profile names that have been connected to before,
    excluding the PiBook hotspot profile.
    """
    profiles: list[str] = []
    try:
        r = subprocess.run(
            ["nmcli", "-t", "-f", "NAME,TYPE", "con", "show"],
            capture_output=True, text=True, timeout=5, check=False,
        )
        for line in r.stdout.splitlines():
            parts = _split_terse(line)
            if len(parts) == 2 and parts[1].strip() == "802-11-wireless":
                name = parts[0].strip()
                if name and name != HOTSPOT_CON_NAME:
                    profiles.append(name)
    except _RUN_ERRORS as e:
        log.warning("get_saved_profiles failed: %s", e)
    return profiles


def connect_saved_async(profile_name: str,
                        on_done: Callable[[Optional[str]], None]) -> None:
    """Bring up a saved NM connection profile in a background thread.

    Uses stored credentials — no password required.
    Calls on_done(new_ip) on success, on_done(None) on failure.
    """
    _activate_async(
        profile_name,
        [(["sudo", "nmcli", "con", "up", profile_name, "ifname", "wlan0"], 30)],
        on_done,
    )


def start_hotspot() -> bool:
    """Create a temporary WiFi hotspot using NetworkManager.

    NM assigns 10.42.0.1/24 to wlan0 and starts its built-in dnsmasq.
    The web setup page is reachable at http://10.42.0.1:8080/wifi.
    """
    global _hotspot_active  # pylint: disable=global-statement
    log.info("Starting hotspot %s", HOTSPOT_SSID)
    try:
        subprocess.run(
            ["sudo", "nmcli", "dev", "wifi", "hotspot",
             "ifname", "wlan0",
             "con-name", HOTSPOT_CON_NAME,
             "ssid", HOTSPOT_SSID,
             "password", HOTSPOT_PASSWORD],
            capture_output=True, text=True, timeout=20, check=True,
        )
        _hotspot_active = True
        log.info("Hotspot active: SSID=%s IP=%s", HOTSPOT_SSID, HOTSPOT_IP)
        return True
    except _RUN_ERRORS as e:
        log.error("start_hotspot failed: %s", e)
        return False


def stop_hotspot() -> bool:
    """Tear down the PiBook hotspot and remove its connection profile."""
    global _hotspot_active  # pylint: disable=global-statement
    log.info("Stopping hotspot")
    ok = True
    for cmd in (
        ["sudo", "nmcli", "con", "down", HOTSPOT_CON_NAME],
        ["sudo", "nmcli", "con", "delete", HOTSPOT_CON_NAME],
    ):
        try:
            subprocess.run(cmd, capture_output=True, text=True,
                           timeout=10, check=True)
        except _RUN_ERRORS as e:
            log.warning("stop_hotspot step failed: %s", e)
            ok = False
    _hotspot_active = False
    return ok


# ── helpers ──────────────────────────────────────────────────────────────────

def get_local_ip() -> str:
    """Return the host's outbound IPv4 address via a dummy UDP socket to 8.8.8.8."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("8.8.8.8", 80))
            ip: str = s.getsockname()[0]
            return ip
        except OSError:
            return "127.0.0.1"


def _set_result(data: dict[str, str]) -> None:
    """Replace the contents of _connect_result with data (thread-safe)."""
    with _result_lock:
        _connect_result.clear()
        _connect_result.update(data)
