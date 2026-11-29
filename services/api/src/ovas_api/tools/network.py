"""Outbound address checks for tool calls (spec/tools FR-14).

Validation happens inside the connection: the hostname is resolved once, every address is checked,
and the socket connects to the checked address, so a second DNS answer cannot slip past the check
(DNS rebinding). TLS still verifies the original hostname.
"""

import ipaddress
import socket
from collections.abc import Iterable
from typing import cast

import anyio
import httpcore

Address = ipaddress.IPv4Address | ipaddress.IPv6Address
Network = ipaddress.IPv4Network | ipaddress.IPv6Network


class BlockedAddress(Exception):
    """The tool's host resolves to an address tools may not reach. Message is user-facing."""


def parse_allowed(entries: Iterable[str]) -> tuple[set[str], list[Network]]:
    """OVAS_TOOL_ALLOWED_HOSTS: hostnames and IP addresses or CIDR ranges."""
    hosts: set[str] = set()
    nets: list[Network] = []
    for raw in entries:
        entry = raw.strip().lower()
        if not entry:
            continue
        try:
            nets.append(ipaddress.ip_network(entry, strict=False))
        except ValueError:
            hosts.add(entry)
    return hosts, nets


def is_public(ip: Address) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast


class SafeBackend(httpcore.AsyncNetworkBackend):
    def __init__(self, allowed_hosts: set[str], allowed_nets: list[Network]) -> None:
        # httpcore declares a fallback AnyIOBackend without methods when anyio is missing.
        self._inner = cast(httpcore.AsyncNetworkBackend, httpcore.AnyIOBackend())
        self._hosts = allowed_hosts
        self._nets = allowed_nets

    def _allowed(self, host: str, ip: Address) -> bool:
        if host.lower() in self._hosts:
            return True
        if any(ip in net for net in self._nets):
            return True
        return is_public(ip)

    async def resolve(self, host: str, port: int) -> str:
        try:
            infos = await anyio.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except OSError as e:
            raise BlockedAddress(f"Could not resolve {host}.") from e
        addresses = [ipaddress.ip_address(str(info[4][0]).split("%")[0]) for info in infos]
        if not addresses:
            raise BlockedAddress(f"Could not resolve {host}.")
        for ip in addresses:
            if not self._allowed(host, ip):
                raise BlockedAddress(
                    f"{host} resolves to {ip}, a private or reserved address. Tools can only "
                    "call public services unless the operator allows the host in "
                    "OVAS_TOOL_ALLOWED_HOSTS."
                )
        return str(addresses[0])

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,  # noqa: ASYNC109 (signature fixed by httpcore)
        local_address: str | None = None,
        socket_options=None,
    ) -> httpcore.AsyncNetworkStream:
        ip = await self.resolve(host, port)
        return await self._inner.connect_tcp(ip, port, timeout, local_address, socket_options)

    async def connect_unix_socket(self, *args, **kwargs):  # never used by tools
        raise BlockedAddress("Unix sockets are not allowed for tools.")

    async def sleep(self, seconds: float) -> None:
        await self._inner.sleep(seconds)
