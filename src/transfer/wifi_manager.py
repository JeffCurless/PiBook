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
import shutil
import socket
import subprocess
import threading
from typing import Callable, Optional

log = logging.getLogger(__name__)

HOTSPOT_SSID     = "PiBook-Setup"
HOTSPOT_PASSWORD = "pibook123"
HOTSPOT_CON_NAME = "PiBook-Setup"
HOTSPOT_IP       = "10.42.0.1"

# Module-level state
_hotspot_active = False
_connect_result: dict = {"status": "idle"}
_result_lock = threading.Lock()

# Availability cached at first call
_available: Optional[bool] = None
_avail_lock = threading.Lock()


def is_available() -> bool:
    """Return True if NetworkManager (nmcli) is running and accessible."""
    global _available
    with _avail_lock:
        if _available is not None:
            return _available
        if not shutil.which("nmcli"):
            _available = False
            return False
        try:
            r = subprocess.run(
                ["nmcli", "general", "status"],
                capture_output=True, timeout=5,
            )
            _available = (r.returncode == 0)
        except Exception:
            _available = False
        return _available


def get_status() -> dict:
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
            capture_output=True, text=True, timeout=5,
        )
        for line in r.stdout.splitlines():
            if line.startswith("yes:"):
                ssid = line[4:].strip()
                connected = True
                break
    except Exception as e:
        log.debug("get_status nmcli failed: %s", e)

    ip = _get_local_ip()
    return {"connected": connected, "ssid": ssid, "ip": ip, "hotspot": hotspot}


def scan_networks() -> list:
    """Scan for available WiFi networks (no sudo required).

    Returns a list of dicts sorted by signal (descending):
        [{"ssid": str, "signal": int, "security": str, "connected": bool}]
    """
    current_ssid = get_status().get("ssid", "")

    # The CYW43438 chip on RPi Zero 2 W cannot scan other channels while
    # connected; --rescan yes only returns the associated network.  Read
    # the cached results instead and rely on get_saved_profiles() for
    # known-network selection.
    results: dict = {}  # keyed by SSID, keep highest signal
    try:
        r = subprocess.run(
            ["nmcli", "-t", "-f", "SSID,SIGNAL,SECURITY", "dev", "wifi",
             "list", "ifname", "wlan0"],
            capture_output=True, text=True, timeout=10,
        )
        for line in r.stdout.splitlines():
            parts = line.split(":", 2)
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
    except Exception as e:
        log.warning("scan_networks failed: %s", e)

    return sorted(results.values(), key=lambda n: n["signal"], reverse=True)


def connect_async(ssid: str, password: str,
                  on_done: Callable[[Optional[str]], None]) -> None:
    """Connect to a WiFi network in a background thread.

    Calls on_done(new_ip) on success, on_done(None) on failure/timeout.
    The connection is saved permanently by NetworkManager.
    """
    _set_result({"status": "connecting", "ssid": ssid})

    def _worker():
        """Create or update an NM connection profile and activate it; call on_done with result."""
        # Use a named profile so NM persists the credentials and reconnects
        # automatically after reboot.  Delete any stale profile first so we
        # always start from a clean state.
        con_name = ssid
        try:
            subprocess.run(["sudo", "nmcli", "con", "delete", con_name],
                           capture_output=True, timeout=10)
        except Exception:
            pass  # no existing profile — that's fine

        try:
            # Build a new connection profile with explicit security settings
            add_cmd = ["sudo", "nmcli", "con", "add",
                       "type", "wifi",
                       "con-name", con_name,
                       "ifname", "wlan0",
                       "ssid", ssid]
            if password:
                add_cmd += ["wifi-sec.key-mgmt", "wpa-psk",
                            "wifi-sec.psk", password]

            subprocess.run(add_cmd, capture_output=True, text=True,
                           timeout=15, check=True)

            # Activate the connection
            subprocess.run(["sudo", "nmcli", "con", "up", con_name,
                            "ifname", "wlan0"],
                           capture_output=True, text=True,
                           timeout=30, check=True)

            new_ip = _get_local_ip()
            _set_result({"status": "ok", "ssid": ssid, "ip": new_ip})
            log.info("Connected to %s, IP=%s", ssid, new_ip)
            on_done(new_ip)
        except subprocess.CalledProcessError as e:
            msg = e.stderr.strip() if e.stderr else "Connection failed"
            log.error("nmcli connect failed: %s", msg)
            _set_result({"status": "error", "ssid": ssid, "message": msg})
            on_done(None)
        except subprocess.TimeoutExpired:
            log.error("nmcli connect timed out")
            _set_result({"status": "error", "ssid": ssid, "message": "Timed out"})
            on_done(None)

    threading.Thread(target=_worker, daemon=True, name="wifi-connect").start()


def get_connect_result() -> dict:
    """Return the latest connection attempt result (thread-safe)."""
    with _result_lock:
        return dict(_connect_result)


def get_saved_profiles() -> list:
    """Return saved WiFi connection profile names from NetworkManager.

    Returns list of SSID/profile names that have been connected to before,
    excluding the PiBook hotspot profile.
    """
    profiles = []
    try:
        r = subprocess.run(
            ["nmcli", "-t", "-f", "NAME,TYPE", "con", "show"],
            capture_output=True, text=True, timeout=5,
        )
        for line in r.stdout.splitlines():
            parts = line.split(":", 1)
            if len(parts) == 2 and parts[1].strip() == "802-11-wireless":
                name = parts[0].strip()
                if name and name != HOTSPOT_CON_NAME:
                    profiles.append(name)
    except Exception as e:
        log.warning("get_saved_profiles failed: %s", e)
    return profiles


def connect_saved_async(profile_name: str,
                        on_done: Callable[[Optional[str]], None]) -> None:
    """Bring up a saved NM connection profile in a background thread.

    Uses stored credentials — no password required.
    Calls on_done(new_ip) on success, on_done(None) on failure.
    """
    _set_result({"status": "connecting", "ssid": profile_name})

    def _worker():
        """Activate the saved NM profile and call on_done with the new IP or None on failure."""
        try:
            subprocess.run(
                ["sudo", "nmcli", "con", "up", profile_name, "ifname", "wlan0"],
                capture_output=True, text=True, timeout=30, check=True,
            )
            new_ip = _get_local_ip()
            _set_result({"status": "ok", "ssid": profile_name, "ip": new_ip})
            log.info("Connected to saved profile %s, IP=%s", profile_name, new_ip)
            on_done(new_ip)
        except subprocess.CalledProcessError as e:
            msg = e.stderr.strip() if e.stderr else "Connection failed"
            log.error("nmcli con up failed: %s", msg)
            _set_result({"status": "error", "ssid": profile_name, "message": msg})
            on_done(None)
        except subprocess.TimeoutExpired:
            log.error("nmcli con up timed out")
            _set_result({"status": "error", "ssid": profile_name, "message": "Timed out"})
            on_done(None)

    threading.Thread(target=_worker, daemon=True, name="wifi-connect").start()


def start_hotspot() -> bool:
    """Create a temporary WiFi hotspot using NetworkManager.

    NM assigns 10.42.0.1/24 to wlan0 and starts its built-in dnsmasq.
    The web setup page is reachable at http://10.42.0.1:8080/wifi.
    """
    global _hotspot_active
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
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as e:
        log.error("start_hotspot failed: %s", e)
        return False


def stop_hotspot() -> bool:
    """Tear down the PiBook hotspot and remove its connection profile."""
    global _hotspot_active
    log.info("Stopping hotspot")
    ok = True
    for cmd in (
        ["sudo", "nmcli", "con", "down", HOTSPOT_CON_NAME],
        ["sudo", "nmcli", "con", "delete", HOTSPOT_CON_NAME],
    ):
        try:
            subprocess.run(cmd, capture_output=True, text=True,
                           timeout=10, check=True)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as e:
            log.warning("stop_hotspot step failed: %s", e)
            ok = False
    _hotspot_active = False
    return ok


# ── helpers ──────────────────────────────────────────────────────────────────

def _get_local_ip() -> str:
    """Return the host's outbound IPv4 address via a dummy UDP socket to 8.8.8.8."""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


def _set_result(data: dict) -> None:
    """Replace _connect_result with data under _result_lock. Mutates module global _connect_result."""
    with _result_lock:
        _connect_result.clear()
        _connect_result.update(data)
