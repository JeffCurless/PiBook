"""Connectivity check for PiBook: pings the DHCP server and an internet host.

Everything here is read-only and runs without sudo.
"""

import logging
import os
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor

log = logging.getLogger(__name__)

INTERNET_HOST = "8.8.8.8"
PING_COUNT = 3
PING_REPLY_TIMEOUT = 2   # seconds to wait for each reply


def _output(cmd: list[str], timeout: float) -> str:
    """Return a command's stdout in the C locale, or "" if it can't run or times out."""
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                              check=False, env={**os.environ, "LC_ALL": "C"}).stdout
    except (OSError, subprocess.SubprocessError) as e:
        log.warning("%s failed: %s", cmd[0], e)
        return ""


def find_dhcp_server() -> tuple[str, str]:
    """Return (label, ip) for the DHCP server that issued the active lease.

    Falls back to the default gateway (usually the same router) when the lease
    can't be read, e.g. with a static IP.  ip is "" when there is no network.
    """
    route = _output(["ip", "-4", "route", "show", "default"], timeout=5)
    dev = re.search(r"\bdev (\S+)", route)
    if dev:
        lease = _output(["nmcli", "-t", "-f", "DHCP4.OPTION", "dev", "show", dev.group(1)],
                        timeout=5)
        server = re.search(r"dhcp_server_identifier = (\S+)", lease)
        if server:
            return "DHCP server", server.group(1)
    gateway = re.search(r"\bvia (\S+)", route)
    if gateway:
        return "Gateway", gateway.group(1)
    return "DHCP server", ""


def ping(host: str) -> str:
    """Ping host and return a one-line result for display."""
    out = _output(["ping", "-n", "-c", str(PING_COUNT), "-W", str(PING_REPLY_TIMEOUT), host],
                  timeout=PING_COUNT * (PING_REPLY_TIMEOUT + 1) + 2)
    received = re.search(r"(\d+) received", out)
    if not received:
        return "FAILED \u2022 could not run ping"
    if int(received.group(1)) == 0:
        return "FAILED \u2022 no reply"
    result = f"OK \u2022 {received.group(1)}/{PING_COUNT} replies"
    avg = re.search(r"= [\d.]+/([\d.]+)/", out)
    return f"{result} \u2022 {float(avg.group(1)):.0f} ms average" if avg else result


def run() -> list[dict[str, str]]:
    """Ping both targets in parallel; return list-screen items (title + result subtitle)."""
    targets = [find_dhcp_server(), ("Internet", INTERNET_HOST)]

    def check(target: tuple[str, str]) -> dict[str, str]:
        """Ping one (label, ip) target and format it as a list-screen item."""
        label, ip = target
        result = ping(ip) if ip else "FAILED \u2022 not connected to a network"
        log.info("Network test: %s %s: %s", label, ip, result)
        return {"title": f"{label}: {ip or 'none'}", "subtitle": result}

    with ThreadPoolExecutor(max_workers=len(targets)) as pool:
        return list(pool.map(check, targets))
