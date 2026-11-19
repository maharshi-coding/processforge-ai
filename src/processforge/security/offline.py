"""Strict offline mode — fail-closed outbound network guard.

When enabled, the guard intercepts socket connects and DNS lookups and blocks
anything that is not a loopback/allowed local endpoint. It raises
:class:`OfflineViolation` so an accidental cloud call surfaces loudly instead of
leaking data.

This is **application-level defense in depth, not a security boundary**. A
determined process can bypass it. For confidential data, combine it with host
firewall/sandbox rules (see ``docs/SECURITY.md``).
"""

from __future__ import annotations

import ipaddress
import socket
from typing import Iterable, Optional

LOOPBACK_NAMES = {"localhost", "localhost.localdomain", "ip6-localhost", ""}


class OfflineViolation(RuntimeError):
    """Raised when strict offline mode blocks an outbound network attempt."""


def host_is_local(host: object) -> bool:
    if host is None:
        return False
    h = str(host)
    if h in LOOPBACK_NAMES:
        return True
    try:
        return ipaddress.ip_address(h).is_loopback
    except ValueError:
        return False


class StrictOfflineGuard:
    """Monkeypatches :mod:`socket` to block non-local outbound traffic."""

    def __init__(self, allowed_hosts: Optional[Iterable[str]] = None) -> None:
        self.allowed_hosts = set(allowed_hosts or [])
        self.blocked: list[str] = []
        self._active = False
        self._orig: dict = {}

    def allowed(self, host: object) -> bool:
        return host_is_local(host) or str(host) in self.allowed_hosts

    @staticmethod
    def _host_of(address: object) -> object:
        if isinstance(address, (tuple, list)) and address:
            return address[0]
        return address

    def enable(self) -> "StrictOfflineGuard":
        if self._active:
            return self
        self._orig = {
            "connect": socket.socket.connect,
            "connect_ex": socket.socket.connect_ex,
            "getaddrinfo": socket.getaddrinfo,
        }
        guard = self

        def connect(self2, address):  # noqa: ANN001
            host = guard._host_of(address)
            if not guard.allowed(host):
                guard.blocked.append(str(host))
                raise OfflineViolation(
                    f"strict offline: outbound connection to {host!r} blocked"
                )
            return guard._orig["connect"](self2, address)

        def connect_ex(self2, address):  # noqa: ANN001
            host = guard._host_of(address)
            if not guard.allowed(host):
                guard.blocked.append(str(host))
                raise OfflineViolation(
                    f"strict offline: outbound connection to {host!r} blocked"
                )
            return guard._orig["connect_ex"](self2, address)

        def getaddrinfo(host, *args, **kwargs):  # noqa: ANN001
            if not guard.allowed(host):
                guard.blocked.append(str(host))
                raise OfflineViolation(
                    f"strict offline: DNS lookup for {host!r} blocked"
                )
            return guard._orig["getaddrinfo"](host, *args, **kwargs)

        socket.socket.connect = connect  # type: ignore[assignment]
        socket.socket.connect_ex = connect_ex  # type: ignore[assignment]
        socket.getaddrinfo = getaddrinfo  # type: ignore[assignment]
        self._active = True
        return self

    def disable(self) -> None:
        if not self._active:
            return
        socket.socket.connect = self._orig["connect"]  # type: ignore[assignment]
        socket.socket.connect_ex = self._orig["connect_ex"]  # type: ignore[assignment]
        socket.getaddrinfo = self._orig["getaddrinfo"]  # type: ignore[assignment]
        self._active = False

    @property
    def active(self) -> bool:
        return self._active

    def __enter__(self) -> "StrictOfflineGuard":
        return self.enable()

    def __exit__(self, *exc) -> bool:
        self.disable()
        return False


__all__ = ["OfflineViolation", "StrictOfflineGuard", "host_is_local", "LOOPBACK_NAMES"]
