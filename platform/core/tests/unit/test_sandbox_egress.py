"""Which hosts a sandbox may ask to reach: the names, wildcards, addresses and networks the
operator allows in ``CORE_SANDBOX_EGRESS_ALLOW``."""

import pytest

from resana_core.sandbox.base import egress_allowed, egress_host


@pytest.mark.parametrize(
    ("raw", "host"),
    [
        ("API.Example.com.", "api.example.com"),
        ("*.example.com", "*.example.com"),
        ("10.1.2.3", "10.1.2.3/32"),
        ("10.1.2.0/24", "10.1.2.0/24"),
        ("10.1.2.9/24", "10.1.2.0/24"),
        ("2001:db8::1", "2001:db8::1/128"),
    ],
)
def test_hosts_are_normalized(raw: str, host: str) -> None:
    assert egress_host(raw) == host


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "https://example.com",
        "example.com:443",
        "example.com/path",
        "exa mple.com",
        "*",
        "*.*.example.com",
        "-bad.example.com",
        "a" * 64 + ".com",
    ],
)
def test_anything_but_a_host_is_refused(raw: str) -> None:
    with pytest.raises(ValueError, match="not a domain"):
        egress_host(raw)


ALLOWED = ["pypi.org", "*.example.com", "10.0.0.0/8", "192.168.1.7", "2001:db8::/32"]


@pytest.mark.parametrize(
    "host",
    [
        "pypi.org",
        "api.example.com",
        "a.b.example.com",
        "*.api.example.com",
        "10.20.30.40/32",
        "10.20.0.0/16",
        "192.168.1.7/32",
        "2001:db8::1/128",
    ],
)
def test_hosts_within_the_allowlist_pass(host: str) -> None:
    assert egress_allowed(host, ALLOWED)


@pytest.mark.parametrize(
    "host",
    [
        "files.pypi.org",  # a plain name allows itself, not its subdomains
        "example.com",  # *.example.com is the names under it
        "example.com.evil.net",
        "*.com",
        "11.0.0.1/32",
        "10.0.0.0/7",  # wider than the allowed network
        "192.168.1.8/32",
        "2001:db9::1/128",
    ],
)
def test_hosts_outside_the_allowlist_do_not(host: str) -> None:
    assert not egress_allowed(host, ALLOWED)


def test_nothing_is_allowed_by_default() -> None:
    assert not egress_allowed("pypi.org", [])
