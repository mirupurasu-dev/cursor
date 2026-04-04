"""Local IPv4 discovery for dashboard LAN URLs (phone on same Wi‑Fi)."""

from __future__ import annotations

import socket
from typing import Iterable


def lan_ipv4_addresses() -> list[str]:
    """Best-effort list of non-loopback IPv4 addresses on this machine."""
    seen: dict[str, None] = {}
    out: list[str] = []

    def add(ip: str) -> None:
        ip = ip.strip()
        if not ip or ip.startswith("127.") or ip == "0.0.0.0":
            return
        if ip not in seen:
            seen[ip] = None
            out.append(ip)

    try:
        hostname = socket.gethostname()
        for res in socket.getaddrinfo(hostname, None, socket.AF_INET, socket.SOCK_STREAM):
            add(res[4][0])
    except OSError:
        pass

    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(0.2)
        s.connect(("8.8.8.8", 80))
        add(s.getsockname()[0])
        s.close()
    except OSError:
        pass

    try:
        import netifaces  # type: ignore[import-untyped]

        for iface in netifaces.interfaces():
            addrs = netifaces.ifaddresses(iface).get(netifaces.AF_INET, [])
            for a in addrs:
                add(a.get("addr", ""))
    except ImportError:
        pass

    return out


def format_dashboard_urls(host: str, port: int, token: str, paths: Iterable[str] | None = None) -> list[str]:
    paths = list(paths or ["/", "/quick"])
    base_host = host
    if host in ("0.0.0.0", "::", ""):
        base_host = "127.0.0.1"
    lines: list[str] = []
    for path in paths:
        lines.append(f"http://{base_host}:{port}{path}?token={token}")
    if host in ("0.0.0.0", "::"):
        for ip in lan_ipv4_addresses():
            for path in paths:
                lines.append(f"http://{ip}:{port}{path}?token={token}")
    return lines
