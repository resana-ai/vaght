"""People, orgs and access over the Platform API, ported from Kadr's platform tests: founders
create orgs and invite within their plan's seats, owners cannot demote or remove themselves,
products look people up, and relations, codes, grants and data requests work end to end."""

import hashlib
import secrets

from stack import Stack


async def test_founders_create_orgs_and_manage_people(stack: Stack) -> None:
    founder = await stack.signup("founder", "Farid Founder")
    account = await stack.as_account("founder")
    me = (await account.get("/platform/v1/me")).json()
    assert me["email"] == founder.email
    assert (await account.get("/platform/v1/me/orgs")).json()["items"] == []

    assert (await account.post("/platform/v1/orgs", json={"name": "x"})).status_code == 422
    res = await account.post(
        "/platform/v1/orgs",
        json={
            "name": "  Farid   Labs ",
            "name_en": "Farid Labs",
            "city": "Shiraz",
            "size": "11-50",
        },
    )
    assert res.status_code == 201, res.text
    org = res.json()
    assert org["name"] == "Farid Labs"
    assert org["plan"] == "free"
    again = await account.post("/platform/v1/orgs", json={"name": "Farid Labs"})
    assert again.json()["slug"] != org["slug"]
    org_id = org["id"]
    assert (await account.get(f"/platform/v1/orgs/{org_id}")).json()["city"] == "Shiraz"
    assert (await account.get(f"/platform/v1/orgs/{stack.org}")).status_code in (403, 404)

    res = await account.post(
        f"/platform/v1/orgs/{org_id}/invitations", json={"email": "a@example.com", "role": "wizard"}
    )
    assert res.status_code == 422
    first = await account.post(
        f"/platform/v1/orgs/{org_id}/invitations",
        json={"email": stack.address("first"), "role": "recruiter", "name": "First"},
    )
    assert first.status_code == 201, first.text
    second = await account.post(
        f"/platform/v1/orgs/{org_id}/invitations",
        json={"email": stack.address("second"), "role": "viewer"},
    )
    assert second.status_code == 201, second.text
    full = await account.post(
        f"/platform/v1/orgs/{org_id}/invitations",
        json={"email": stack.address("third"), "role": "viewer"},
    )
    assert full.status_code == 402
    assert full.json()["allowed"] == 3
    staff = await account.post(
        f"/platform/v1/orgs/{org_id}/invitations",
        json={"email": stack.address("employee"), "role": "employee"},
    )
    assert staff.status_code == 201, staff.text

    gone = await account.delete(f"/platform/v1/orgs/{org_id}/invitations/inv_missing")
    assert gone.status_code == 404
    res = await account.delete(
        f"/platform/v1/orgs/{org_id}/invitations/{second.json()['invitation_id']}"
    )
    assert res.status_code == 204
    members = (await account.get(f"/platform/v1/orgs/{org_id}/members")).json()["items"]
    assert [m["role"] for m in members if m.get("user_id") == founder.id] == ["owner"]

    res = await account.patch(
        f"/platform/v1/orgs/{org_id}/members/usr_missing", json={"role": "admin"}
    )
    assert res.status_code == 404
    res = await account.patch(
        f"/platform/v1/orgs/{org_id}/members/{founder.id}", json={"role": "viewer"}
    )
    assert res.status_code in (409, 422)
    res = await account.delete(f"/platform/v1/orgs/{org_id}/members/{founder.id}")
    assert res.status_code in (409, 422)

    outsider = await stack.as_account("sara")
    res = await outsider.post(
        f"/platform/v1/orgs/{org_id}/invitations", json={"email": "x@example.com", "role": "viewer"}
    )
    assert res.status_code in (403, 404)
    http = await stack.as_service("kadr", stack.org)
    res = await http.get(f"/platform/v1/users/{founder.id}")
    assert res.status_code == 200, res.text
    assert res.json()["name"] == "Farid Founder"
    assert (await http.get("/platform/v1/users/usr_missing")).status_code == 404
    sara = await stack.as_platform_user("sara")
    assert (await sara.get(f"/platform/v1/users/{founder.id}")).status_code == 404


async def test_access_checks_relations_codes_grants_and_requests(stack: Stack) -> None:
    sara = await stack.as_platform_user("sara")
    res = await sara.post(
        "/platform/v1/authz/check",
        json={"user": stack.uid("ali"), "relation": "viewer", "object": "job:x"},
    )
    assert res.status_code == 403
    mine = await sara.post(
        "/platform/v1/authz/check",
        json={"user": stack.uid("sara"), "relation": "recruiter", "object": "job:none"},
    )
    assert mine.status_code == 200
    assert isinstance(mine.json()["allowed"], bool)

    http = await stack.as_service("kadr", stack.org)
    bad = await http.post(
        "/platform/v1/authz/relations", json={"tuples": [{"user": "", "relation": "x"}]}
    )
    assert bad.status_code == 422
    tuple_ = {
        "user": f"user:{stack.uid('reza')}",
        "relation": "interviewer",
        "object": "job:job_relations",
    }
    added = await http.post("/platform/v1/authz/relations", json={"tuples": [tuple_]})
    assert added.status_code == 204
    check = await http.post(
        "/platform/v1/authz/check",
        json={"user": stack.uid("reza"), "relation": "interviewer", "object": "job:job_relations"},
    )
    assert check.json()["allowed"] is True
    res = await http.request("DELETE", "/platform/v1/authz/relations", json={"tuples": [tuple_]})
    assert res.status_code == 204
    check = await http.post(
        "/platform/v1/authz/check",
        json={"user": stack.uid("reza"), "relation": "interviewer", "object": "job:job_relations"},
    )
    assert check.json()["allowed"] is False

    res = await http.post(
        "/platform/v1/otp", json={"destination": "x", "channel": "fax", "purpose": "apply"}
    )
    assert res.status_code == 422
    address = stack.address("otp")
    before = len(await stack.mail_to(address))
    bind = hashlib.sha256(b"application-1").hexdigest()
    res = await http.post(
        "/platform/v1/otp",
        json={"destination": address, "channel": "email", "purpose": "apply", "bind_hash": bind},
    )
    assert res.status_code == 201, res.text
    ticket = res.json()
    mail = await stack.wait_mail(address, after=before)
    wrong = await http.post(
        f"/platform/v1/otp/{ticket['otp_id']}/verify",
        json={"code": "000000" if mail.code != "000000" else "111111"},
    )
    assert wrong.json()["verified"] is False
    assert wrong.json()["attempts_left"] >= 1
    right = await http.post(f"/platform/v1/otp/{ticket['otp_id']}/verify", json={"code": mail.code})
    assert right.json()["verified"] is True
    assert right.json()["bound_hash"] == bind
    assert right.json()["step_up_token"].count(".") == 2

    grant = await http.post(
        "/platform/v1/grants",
        json={
            "org_id": stack.org,
            "purpose": "talent_pool",
            "contact": address,
            "scope": ["email"],
        },
        headers={"Idempotency-Key": secrets.token_hex(8)},
    )
    assert grant.status_code == 201, grant.text
    checked = await http.get(
        "/platform/v1/grants/check", params={"grant_id": grant.json()["grant_id"]}
    )
    assert checked.json()["valid"] is True
    missing = await http.get("/platform/v1/grants/check", params={"grant_id": "gnt_missing"})
    assert missing.json()["valid"] is False

    person = await stack.as_account("amir")
    key = secrets.token_hex(8)
    res = await person.post(
        "/platform/v1/me/dsr", json={"kind": "access"}, headers={"Idempotency-Key": key}
    )
    assert res.status_code == 202, res.text
    repeat = await person.post(
        "/platform/v1/me/dsr", json={"kind": "access"}, headers={"Idempotency-Key": key}
    )
    assert repeat.json()["dsr_id"] == res.json()["dsr_id"]
    listed = (await person.get("/platform/v1/me/dsr")).json()["items"]
    assert any(r["id"] == res.json()["dsr_id"] for r in listed)
