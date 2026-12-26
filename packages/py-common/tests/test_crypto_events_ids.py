from datetime import UTC, datetime

import pytest
from cryptography.exceptions import InvalidTag

from vaght_common.cloudevents import dumps, loads, make_event, topic_of
from vaght_common.crypto import FieldCipher, contact_key, token_hash
from vaght_common.ids import is_id, new_id
from vaght_common.money import Money

SECRET = b"s" * 32


def test_ids_are_prefixed_and_time_ordered() -> None:
    a, b = new_id("ref"), new_id("ref")
    assert is_id(a, "ref")
    assert not is_id(a, "job")
    assert not is_id("ref_short")
    assert a < b


def test_contact_key_is_tenant_scoped_and_stable() -> None:
    k1 = contact_key(SECRET, "org_a", "+989121234567")
    assert k1 == contact_key(SECRET, "org_a", "+989121234567")
    assert k1 != contact_key(SECRET, "org_b", "+989121234567")
    assert len(token_hash("abc")) == 64


def test_field_cipher_round_trip_and_tenant_binding() -> None:
    cipher = FieldCipher(SECRET)
    token = cipher.encrypt("org_a", "IR820540102680020817909002")
    assert "IR82" not in token
    assert cipher.decrypt("org_a", token) == "IR820540102680020817909002"
    with pytest.raises(InvalidTag):
        cipher.decrypt("org_b", token)


def test_cloudevent_envelope() -> None:
    event = make_event(
        type="vaght.thing.created",
        source="https://vaght.resana.ai",
        subject="thg_1",
        data={"thing_id": "thg_1", "status": "open"},
        tenant_id="org_a",
        time=datetime(2026, 10, 22, 10, tzinfo=UTC),
    )
    assert event["time"] == "2026-10-22T10:00:00Z"
    assert event["tenantid"] == "org_a"
    assert topic_of(event["type"]) == "vaght.thing"
    assert loads(dumps(event)) == event
    with pytest.raises(ValueError, match="<product>"):
        make_event(type="bad", source="x", subject="y", data={})
    with pytest.raises(ValueError, match="CloudEvents"):
        loads(b'{"hello": 1}')


def test_money() -> None:
    m = Money.from_toman(15_000_000)
    assert m.amount == 150_000_000
    assert m.toman == 15_000_000
    assert m.model_dump() == {"amount": 150_000_000, "currency": "IRR"}
