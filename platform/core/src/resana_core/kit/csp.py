"""Content-Security-Policy for Core's own pages."""

import re
from collections.abc import Iterable
from urllib.parse import urlsplit

_SCHEME = re.compile(r"[a-z][a-z0-9+.-]*")
_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_HOST = re.compile(rf"{_LABEL}(?:\.{_LABEL})*")


def csp(form_action: Iterable[str] = ()) -> str:
    """The pages' Content-Security-Policy. Forms post to Core itself, so form-action is 'self'
    unless the page holds a form whose answer redirects elsewhere: the consent and sign-in forms
    that end at an app's redirect_uri, the checkout form that ends at the payment gateway."""
    sources = " ".join(dict.fromkeys(("'self'", *form_action)))
    return (
        "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
        f"font-src 'self'; form-action {sources}; frame-ancestors 'none'; base-uri 'none'"
    )


def form_source(uri: str) -> str | None:
    """The CSP source that lets a form's redirect reach ``uri``: its origin, or for a native
    app's private-use scheme (RFC 8252 section 7.1) the scheme alone. None when CSP cannot name it
    (an IPv6 literal, a non-ASCII host), so nothing outside the grammar reaches the header."""
    parts = urlsplit(uri)
    scheme = parts.scheme.lower()
    if not _SCHEME.fullmatch(scheme):
        return None
    if scheme not in ("http", "https"):
        return f"{scheme}:"
    host = parts.hostname or ""
    try:
        port = parts.port
    except ValueError:
        return None
    if not _HOST.fullmatch(host):
        return None
    return f"{scheme}://{host}" + (f":{port}" if port else "")
