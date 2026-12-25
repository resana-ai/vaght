"""Core's signed workspace must survive both HTTP and MCP principal resolution."""

import pytest

from vaght_api.errors import Problem
from vaght_api.security import principal_from_claims

PERSON = {"sub": "usr_example", "orgs": ["org_other", "org_active"]}
DELEGATION = {
    **PERSON,
    "token_type": "exchanged",
    "org_id": "org_active",
    "act": {"sub": "resana-core", "agent": "resana.hire_copilot"},
}


def test_delegation_uses_the_signed_workspace() -> None:
    for header in (None, "org_active"):
        caller = principal_from_claims(DELEGATION, "token", header)
        assert caller.org_id == "org_active"
        assert caller.kind == "agent"


def test_header_cannot_retarget_a_delegation_even_for_another_membership() -> None:
    for signed_org in ("org_active", None):
        claims = {**DELEGATION, "org_id": signed_org}
        with pytest.raises(Problem) as caught:
            principal_from_claims(claims, "token", "org_other")
        assert caught.value.status == 403
        assert caught.value.slug == "org-mismatch"


def test_personal_delegation_stays_personal() -> None:
    claims = {**DELEGATION, "org_id": None, "orgs": ["org_other"]}
    caller = principal_from_claims(claims, "token", None)
    assert caller.org_id is None
    assert not caller.orgs


def test_ordinary_user_can_select_a_workspace() -> None:
    assert principal_from_claims(PERSON, "token", "org_other").org_id == "org_other"
