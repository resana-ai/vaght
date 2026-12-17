"""ETag / If-Match helpers. The ETag of a versioned resource is its integer version, quoted."""

from fastapi import Response

from vaght_api.errors import Problem


def etag(version: int) -> str:
    return f'"{version}"'


def set_etag(response: Response, version: int) -> None:
    response.headers["ETag"] = etag(version)


def check_if_match(if_match: str | None, current_version: int) -> None:
    """412 when the client edited a stale copy; 428 when it did not say which copy it edited."""
    if if_match is None:
        raise Problem(428, "precondition-required", "If-Match header required")
    candidates = {tag.strip().removeprefix("W/") for tag in if_match.split(",")}
    if "*" not in candidates and etag(current_version) not in candidates:
        raise Problem(412, "version-conflict", "Resource changed", current_version=current_version)
