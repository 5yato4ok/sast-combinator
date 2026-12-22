"""Destination address rules shared by every outbound integration policy (DAST gateway, SCM, trackers)."""

from __future__ import annotations

import ipaddress
import socket
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from enum import Enum
from urllib.parse import urlsplit

IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address
IPNetwork = ipaddress.IPv4Network | ipaddress.IPv6Network
AddressResolver = Callable[[str, int], Iterable[str]]

# A padded answer set could otherwise push a forbidden address out of view.
MAX_DNS_ANSWERS = 32
DEFAULT_PORTS = {"http": 80, "https": 443}


class AddressPolicyError(ValueError):

    """A destination cannot be contacted under the policy that judged it."""


def normalized_address(raw_address: str) -> IPAddress:
    """``raw_address`` as an IP address; an IPv4-mapped IPv6 address is judged as its IPv4 address."""
    address = ipaddress.ip_address(raw_address)
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        return address.ipv4_mapped
    return address


def is_special_purpose(address: IPAddress) -> bool:
    """Loopback, link-local (cloud metadata), multicast, reserved and unspecified addresses."""
    return (
        address.is_unspecified
        or address.is_loopback
        or address.is_link_local
        or address.is_multicast
        or address.is_reserved
    )


def address_literal(hostname: str) -> str | None:
    """``hostname`` normalised as an IP literal, or None when it is a name."""
    try:
        return str(ipaddress.ip_address(hostname))
    except ValueError:
        return None


def resolve_with_system_dns(hostname: str, port: int) -> tuple[str, ...]:
    return tuple(item[4][0] for item in socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM))


class ResolutionFailure(Enum):

    """Why a name's answers cannot be used; each policy words its own refusal."""

    UNRESOLVABLE = "unresolvable"
    NO_OR_TOO_MANY_ANSWERS = "no_or_too_many_answers"
    TOO_MANY_ANSWERS = "too_many_answers"
    INVALID_ANSWER = "invalid_answer"


AddressCheck = Callable[[IPAddress], None]
Refusal = Callable[[ResolutionFailure], Exception]


def resolve_checked(
    hostname: str, port: int, *, resolver: AddressResolver, check: AddressCheck, refuse: Refusal,
) -> tuple[str, ...]:
    """
    Every distinct address ``hostname`` resolves to, each passed through ``check``, for a direct connection.

    Raises ``refuse(...)`` when the name does not resolve, answers nothing or too much, or answers
    something that is not an address; ``check`` raises for an address it does not permit.
    """
    try:
        raw_addresses = tuple(resolver(hostname, port))
    except (OSError, socket.gaierror) as exc:
        raise refuse(ResolutionFailure.UNRESOLVABLE) from exc
    if not raw_addresses or len(raw_addresses) > MAX_DNS_ANSWERS:
        raise refuse(ResolutionFailure.NO_OR_TOO_MANY_ANSWERS)
    addresses: list[str] = []
    for raw_address in raw_addresses:
        try:
            address = ipaddress.ip_address(raw_address)
        except ValueError as exc:
            raise refuse(ResolutionFailure.INVALID_ANSWER) from exc
        check(normalized_address(raw_address))
        if str(address) not in addresses:
            addresses.append(str(address))
    return tuple(addresses)


def deny_visible_answers(
    hostname: str, port: int, *, resolver: AddressResolver, check: AddressCheck, refuse: Refusal,
) -> None:
    """
    Pass every address this process resolves ``hostname`` to through ``check``, for a proxied connection.

    The proxy owns the real resolution, so a name that does not resolve here is left to it and an
    unparseable answer hides nothing; too many answers raise ``refuse(...)``.
    """
    try:
        raw_addresses = tuple(resolver(hostname, port))
    except (OSError, socket.gaierror):
        return
    if len(raw_addresses) > MAX_DNS_ANSWERS:
        raise refuse(ResolutionFailure.TOO_MANY_ANSWERS)
    for raw_address in raw_addresses:
        try:
            address = normalized_address(raw_address)
        except ValueError:
            continue
        check(address)


@dataclass(frozen=True, slots=True)
class Origin:

    """The scheme, host and port a destination URL names."""

    scheme: str
    hostname: str
    port: int

    @classmethod
    def of(cls, url: str) -> Origin:
        """The origin of ``url``; raises AddressPolicyError for anything but an absolute http(s) URL."""
        parsed = urlsplit(url)
        scheme = parsed.scheme.lower()
        if scheme not in DEFAULT_PORTS or not parsed.hostname or parsed.username or parsed.password:
            msg = "The address must be an absolute http(s) URL without credentials"
            raise AddressPolicyError(msg)
        try:
            port = parsed.port or DEFAULT_PORTS[scheme]
        except ValueError as exc:
            msg = "The address port is invalid"
            raise AddressPolicyError(msg) from exc
        hostname = parsed.hostname.rstrip(".").lower()
        if not hostname or "*" in hostname or "%" in hostname:
            msg = "The address host is invalid"
            raise AddressPolicyError(msg)
        return cls(scheme=scheme, hostname=hostname, port=port)


class PlatformAddressPolicy:

    """
    Refuse destinations that are the platform itself; everything else is the tenant's to reach.

    Forbidden: special-purpose addresses and the given platform networks (the platform's own
    container networks and the Docker host bridge). Public, private corporate and VPN-reached
    addresses are allowed. A name is judged by every address it resolves to.
    """

    def __init__(self, *, platform_networks: Iterable[IPNetwork], resolver: AddressResolver | None = None):
        self._platform_networks = tuple(platform_networks)
        self._given_resolver = resolver

    def _resolver(self, hostname: str, port: int) -> Iterable[str]:
        return (self._given_resolver or resolve_with_system_dns)(hostname, port)

    def _check(self, address: IPAddress) -> None:
        if is_special_purpose(address) or any(address in network for network in self._platform_networks):
            msg = "The address is not permitted"
            raise AddressPolicyError(msg)

    def check_address(self, raw_address: str) -> None:
        self._check(normalized_address(raw_address))

    @staticmethod
    def _refuse(failure: ResolutionFailure) -> AddressPolicyError:
        return AddressPolicyError(_PLATFORM_REFUSALS[failure])

    def resolve(self, origin: Origin) -> tuple[str, ...]:
        """
        The permitted addresses ``origin`` resolves to, for a direct connection to one of them.

        Raises AddressPolicyError when the name does not resolve, resolves to no or too many
        answers, or any answer is not permitted.
        """
        literal = address_literal(origin.hostname)
        if literal is not None:
            self.check_address(literal)
            return (literal,)
        return resolve_checked(
            origin.hostname, origin.port, resolver=self._resolver, check=self._check, refuse=self._refuse,
        )

    def deny_locally_visible(self, origin: Origin) -> None:
        """
        Refuse a proxied destination this process can already see is the platform.

        The proxy owns the real resolution, so a name that does not resolve here (a VPN-internal
        zone) is left to the route; a literal or a local answer that is not permitted is refused.
        """
        literal = address_literal(origin.hostname)
        if literal is not None:
            self.check_address(literal)
            return
        deny_visible_answers(
            origin.hostname, origin.port, resolver=self._resolver, check=self._check, refuse=self._refuse,
        )


_PLATFORM_REFUSALS = {
    ResolutionFailure.UNRESOLVABLE: "The address could not be resolved",
    ResolutionFailure.NO_OR_TOO_MANY_ANSWERS: "The address resolves to no answer or too many answers",
    ResolutionFailure.TOO_MANY_ANSWERS: "The address resolves to too many answers",
    ResolutionFailure.INVALID_ANSWER: "The address is not permitted",
}
