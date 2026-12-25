"""Validate meeting links before they can be shown to a guest."""

import pytest

from vaght_api.domain.meetings import checked_link, trusted_jitsi_base
from vaght_api.errors import Problem


@pytest.mark.parametrize(
    "url",
    [
        "http://meet.example.org",
        "https://me@example.org",
        "https://meet.example.org?original=x",
        "https://meet.example.org/path#secret",
        "https://meet.example.org/../wrong",
        "https://meet.example.org//x",
        "https://meet.example.org:bad",
        "https://127.0.0.1",
    ],
)
def test_jitsi_requires_trusted_https_authority(url: str) -> None:
    with pytest.raises(ValueError, match="VAGHT_JITSI_BASE_URL"):
        trusted_jitsi_base(url)


def test_jitsi_normalization() -> None:
    assert trusted_jitsi_base("https://meet.example.org/path/") == "https://meet.example.org/path"
    assert not trusted_jitsi_base("")


@pytest.mark.parametrize(
    ("kind", "url"),
    [
        ("zoom", "https://zoom.us/j/123456789"),
        ("zoom", "https://us02web.zoom.us/j/12345678901?pwd=Private-token"),
        ("teams", "https://teams.live.com/meet/123456789?p=aBC"),
        ("teams", "https://teams.microsoft.com/meet/123456789"),
        (
            "teams",
            "https://teams.microsoft.com/l/meetup-join/19%3ameeting_MzQz%40thread.v2/0?context=%7B%7D",
        ),
    ],
)
def test_provider_join_urls(kind: str, url: str) -> None:
    assert checked_link(kind, url) == url


@pytest.mark.parametrize(
    ("kind", "url"),
    [
        ("zoom", "https://zoom.us.evil.test/j/123456789"),
        ("zoom", "https://zoom.us@evil.example/j/123456789"),
        ("zoom", "http://zoom.us/j/123456789"),
        ("zoom", "https://zoom.us/j/123456789?next=https://evil.example"),
        ("zoom", "https://zoom.us/j/123456789?pwd=one&pwd=two"),
        ("zoom", "https://zoom.us/j/123"),
        ("zoom", "https://zoom.us/j/123456789\n"),
        ("zoom", "https://zoom.us/redirect"),
        ("zoom", "https://zoom.us/j/123456789#extra"),
        ("zoom", None),
        ("teams", "https://evil.teams.microsoft.com/meet/123456789"),
        ("teams", "https://teams.microsoft.com/redirect"),
        ("teams", "https://teams.microsoft.com/l/meetup-join/19%3ameeting_%2Fbad%40thread.v2/0"),
        ("teams", "https://teams.live.com/meet/123456789?redirect=https://evil.example"),
        ("teams", "https://teams.live.com\\@evil.example/meet/123456789"),
        ("teams", None),
    ],
)
def test_non_meeting_urls_rejected(kind: str, url: str | None) -> None:
    with pytest.raises(Problem):
        checked_link(kind, url)
