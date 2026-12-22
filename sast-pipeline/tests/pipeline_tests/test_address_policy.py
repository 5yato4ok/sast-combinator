import ipaddress
import socket

import pytest
from pipeline.address_policy import AddressPolicyError, Origin, PlatformAddressPolicy

PLATFORM = (ipaddress.ip_network("172.30.0.0/16"), ipaddress.ip_network("172.17.0.0/16"))


def _policy(*answers):
    return PlatformAddressPolicy(platform_networks=PLATFORM, resolver=lambda _host, _port: answers)


@pytest.mark.parametrize("address", ["93.184.216.34", "10.20.30.40", "192.168.1.5", "fd00::10"])
def test_public_and_corporate_addresses_are_allowed(address):
    assert _policy(address).resolve(Origin.of("http://scm.example")) == (address,)


@pytest.mark.parametrize(
    "address",
    ["127.0.0.1", "169.254.169.254", "::1", "fe80::1", "0.0.0.0", "224.0.0.1", "172.30.4.5", "172.17.0.1", "::ffff:7f00:1"],
)
def test_the_platform_and_special_purpose_addresses_are_refused(address):
    with pytest.raises(AddressPolicyError):
        _policy(address).resolve(Origin.of("http://scm.example"))


def test_one_refused_answer_refuses_the_name():
    with pytest.raises(AddressPolicyError):
        _policy("93.184.216.34", "169.254.169.254").resolve(Origin.of("https://scm.example"))


def test_a_name_that_does_not_resolve_is_refused_directly_but_left_to_a_vpn():
    def unresolvable(_host, _port):
        raise socket.gaierror("no such name")

    policy = PlatformAddressPolicy(platform_networks=PLATFORM, resolver=unresolvable)

    with pytest.raises(AddressPolicyError):
        policy.resolve(Origin.of("https://gitlab.vpn-only.example"))
    policy.deny_locally_visible(Origin.of("https://gitlab.vpn-only.example"))


def test_a_literal_is_judged_without_resolution():
    policy = PlatformAddressPolicy(platform_networks=PLATFORM, resolver=lambda _host, _port: pytest.fail("resolved"))

    with pytest.raises(AddressPolicyError):
        policy.deny_locally_visible(Origin.of("http://169.254.169.254/latest"))


@pytest.mark.parametrize("url", ["ftp://scm.example", "https://user:pass@scm.example", "scm.example", "http://"])
def test_only_an_absolute_http_url_without_credentials_names_an_origin(url):
    with pytest.raises(AddressPolicyError):
        Origin.of(url)


def test_the_origin_carries_the_default_port():
    assert Origin.of("https://SCM.example./api") == Origin(scheme="https", hostname="scm.example", port=443)
