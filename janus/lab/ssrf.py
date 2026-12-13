"""Block private and loopback targets before any request is sent."""

from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlparse

from janus.lab.errors import LabError

_BLOCKED_HOSTS = {"localhost", "localhost.localdomain", "metadata.google.internal"}


def assert_public_https(url: str) -> str:
    parsed = urlparse(url.strip())
    if parsed.scheme != "https":
        raise LabError("The model API must be an https URL.")
    host = parsed.hostname
    if not host:
        raise LabError("The model API URL has no host.")
    if host.lower() in _BLOCKED_HOSTS or host.lower().endswith(".local"):
        raise LabError("That API host is blocked.")
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is not None:
        _assert_public_ip(literal, host)
        return url
    try:
        infos = socket.getaddrinfo(host, parsed.port or 443, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise LabError("Could not resolve the model API host.") from exc
    if not infos:
        raise LabError("Could not resolve the model API host.")
    for info in infos:
        address = ipaddress.ip_address(info[4][0])
        _assert_public_ip(address, host)
    return url


def _assert_public_ip(address: ipaddress.IPv4Address | ipaddress.IPv6Address, host: str) -> None:
    if (
        address.is_private
        or address.is_loopback
        or address.is_link_local
        or address.is_reserved
        or address.is_multicast
        or address.is_unspecified
    ):
        raise LabError(f"The API host {host} resolves to a blocked address.")
