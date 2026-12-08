#!/usr/bin/env python3
"""is_private_host: True for a registry host key that is not a public Internet name.

A Cloudflare Access app (issuer and audience) can only exist for a public hostname.
Everything else the Command Center registers as kind "self" (loopback, the Docker
container's private address, link-local, a .local name) can never carry one, so
the readiness checks must not demand it. Accepts a bare host or host:port, IPv4,
bracketed or bare IPv6, and names.
"""
import ipaddress
from urllib.parse import urlsplit

PRIVATE_NETS = tuple(ipaddress.ip_network(n) for n in (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7"))
PRIVATE_SUFFIXES = (".local", ".localhost", ".internal", ".lan")


def host_of(key):
    """The bare lowercase hostname of a registry key (port and brackets removed)."""
    text = str(key or "").strip().lower()
    if not text:
        return ""
    try:
        ipaddress.ip_address(text.split("%", 1)[0])
        return text  # a bare IPv6 literal (no brackets, so no port to strip)
    except ValueError:
        pass
    try:
        host = urlsplit("//" + text).hostname
    except ValueError:
        host = None
    if host is None:
        host = text.strip("[]")
    return host.rstrip(".")


def is_private_host(key):
    host = host_of(key)
    if not host:
        return False
    try:
        ip = ipaddress.ip_address(host.split("%", 1)[0])
    except ValueError:
        return host == "localhost" or host in ("local", "internal", "lan") or host.endswith(PRIVATE_SUFFIXES)
    if getattr(ip, "ipv4_mapped", None) is not None:
        ip = ip.ipv4_mapped
    # Explicit ranges, not ip.is_private: that flag also covers documentation and
    # other reserved blocks (203.0.113.0/24 ...) which must still be checked.
    return (ip.is_loopback or ip.is_link_local or ip.is_unspecified
            or any(ip in net for net in PRIVATE_NETS if net.version == ip.version))
