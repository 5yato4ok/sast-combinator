"""Fail-closed destination policy evaluated inside the connector network namespace."""

from __future__ import annotations

import ipaddress
from dataclasses import dataclass
from typing import TYPE_CHECKING, ClassVar
from urllib.parse import urlsplit

from pipeline.address_policy import (
    MAX_DNS_ANSWERS,
    AddressResolver,
    IPAddress,
    ResolutionFailure,
    address_literal,
    deny_visible_answers,
    is_special_purpose,
    normalized_address,
    resolve_checked,
    resolve_with_system_dns,
)

if TYPE_CHECKING:
    from collections.abc import Iterable


class DastEndpointPolicyError(ValueError):
    """The configured gateway cannot be contacted through the selected trust boundary."""


@dataclass(frozen=True, slots=True)
class ValidatedDastEndpoint:
    url: str
    hostname: str
    port: int
    # Verified addresses. Empty means "not verifiable here", not "no addresses" -- see
    # DastEndpointPolicy._authorized_addresses.
    addresses: tuple[str, ...]

    def matches_origin(self, request_url: str) -> bool:
        """Both HTTP clients must keep requests on the approved HTTPS origin."""
        origin = urlsplit(request_url)
        return (
            origin.scheme,
            (origin.hostname or "").rstrip(".").lower(),
            origin.port or 443,
        ) == ("https", self.hostname, self.port)


class DastEndpointPolicy:
    """Allow public and configured private HTTPS endpoints with optional VPN transport.

    URL shape and port are always enforced; how far the *address* can be is in
    :meth:`_authorized_addresses`.
    """

    HTTPS_PORT: ClassVar[int] = 443
    # Deliberately a short enumerated allowlist, not an open range: DAST gateway deployments
    # commonly front their service on 8443 to avoid binding a privileged port, but each addition
    # here is still a reviewed exception to the SSRF policy, not a general "any port" escape hatch.
    ALLOWED_PORTS: ClassVar[frozenset[int]] = frozenset({HTTPS_PORT, 8443})
    MAX_DNS_ANSWERS: ClassVar[int] = MAX_DNS_ANSWERS

    def __init__(
        self,
        *,
        trusted_vpn: bool,
        allowed_private_networks: Iterable[str] = (),
        resolver: AddressResolver | None = None,
    ):
        self._trusted_vpn = trusted_vpn
        self._resolver = resolver or resolve_with_system_dns
        try:
            self._private_networks = tuple(ipaddress.ip_network(value.strip()) for value in allowed_private_networks)
        except (ValueError, AttributeError, TypeError) as exc:
            raise DastEndpointPolicyError("AIST_DAST_ALLOWED_PRIVATE_NETWORKS must contain valid CIDRs") from exc

    def validate(self, gateway_url: str) -> ValidatedDastEndpoint:
        parsed = urlsplit(gateway_url)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
        ):
            raise DastEndpointPolicyError(
                "DAST gateway must be an absolute HTTPS URL without credentials, query, or fragment",
            )
        try:
            port = parsed.port or self.HTTPS_PORT
        except ValueError as exc:
            raise DastEndpointPolicyError("DAST gateway port is invalid") from exc
        if port not in self.ALLOWED_PORTS:
            raise DastEndpointPolicyError("DAST gateway must use HTTPS on port 443 or 8443")

        hostname = parsed.hostname.rstrip(".").lower()
        if not hostname or "*" in hostname or "%" in hostname:
            raise DastEndpointPolicyError("DAST gateway hostname is invalid")
        return ValidatedDastEndpoint(
            url=gateway_url,
            hostname=hostname,
            port=port,
            addresses=self._authorized_addresses(hostname, port),
        )

    def _authorized_addresses(self, hostname: str, port: int) -> tuple[str, ...]:
        """Return the destination addresses this policy was able to verify.

        A literal needs no lookup, so what is checked is what will be connected to. A name on a
        direct connection must resolve to permitted unicast addresses: the socket uses that answer.

        A VPN-routed name is only ever denied by a local lookup: the proxy owns the actual
        resolution. The operator-provisioned route and port allowlist remain the boundary;
        the configured private CIDRs cannot authorize an address that is not observable here.

        An empty result means "not verifiable here", not "no addresses".
        """
        literal = address_literal(hostname)
        if literal is not None:
            self._validate_address(normalized_address(literal))
            return (literal,)
        if self._trusted_vpn:
            # A special-purpose answer is never a DAST gateway; no answer -- the normal case for a
            # VPN-internal zone -- is left to the attached route.
            deny_visible_answers(
                hostname, port, resolver=self._resolver, check=self._reject_special_purpose, refuse=self._refuse,
            )
            return ()
        return resolve_checked(
            hostname, port, resolver=self._resolver, check=self._validate_address, refuse=self._refuse,
        )

    @staticmethod
    def _refuse(failure: ResolutionFailure) -> DastEndpointPolicyError:
        return DastEndpointPolicyError(_DAST_REFUSALS[failure])

    @staticmethod
    def reject_redirect(status_code: int) -> None:
        if 300 <= status_code < 400:
            raise DastEndpointPolicyError("DAST gateway redirects are not allowed")

    def _validate_address(self, address: IPAddress) -> None:
        self._reject_special_purpose(address)
        if address.is_global:
            return
        if any(address in network for network in self._private_networks):
            return
        raise DastEndpointPolicyError("DAST gateway private address is not permitted by AIST_DAST_ALLOWED_PRIVATE_NETWORKS")

    @staticmethod
    def _reject_special_purpose(address: IPAddress) -> None:
        if is_special_purpose(address):
            raise DastEndpointPolicyError(
                "DAST gateway resolves to a forbidden local or special-purpose address",
            )


_DAST_REFUSALS = {
    ResolutionFailure.UNRESOLVABLE: "DAST gateway hostname could not be resolved safely",
    ResolutionFailure.NO_OR_TOO_MANY_ANSWERS: "DAST gateway DNS answer set is empty or exceeds the safety limit",
    ResolutionFailure.TOO_MANY_ANSWERS: "DAST gateway DNS answer set exceeds the safety limit",
    ResolutionFailure.INVALID_ANSWER: "DAST gateway DNS returned an invalid address",
}
