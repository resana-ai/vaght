"""Reversible masking of personal data before text reaches an external model."""

from resana_core.ai.pii import (
    Masker,
    StreamUnmasker,
    find_pii,
    iban_ok,
    luhn_ok,
    placeholders,
    valid_national_code,
)


def _national_code(prefix: str) -> str:
    total = sum(int(prefix[i]) * (10 - i) for i in range(9)) % 11
    return prefix + str(total if total < 2 else 11 - total)


def _luhn(prefix: str) -> str:
    for check in "0123456789":
        if luhn_ok(prefix + check):
            return prefix + check
    raise AssertionError("no check digit")


def _iban(country: str, bban: str) -> str:
    numeric = "".join(str(int(c, 36)) for c in bban + country + "00")
    return f"{country}{98 - int(numeric) % 97:02d}{bban}"


def test_identifiers_are_validated_not_just_pattern_matched() -> None:
    code = _national_code("001234567")
    assert valid_national_code(code)
    wrong = code[:-1] + str((int(code[-1]) + 1) % 10)
    assert not valid_national_code(wrong)
    assert not valid_national_code("1111111111")
    card = _luhn("603799123456789")
    assert luhn_ok(card)
    assert not luhn_ok(card[:-1] + str((int(card[-1]) + 1) % 10))
    sheba = _iban("IR", "0570" + "0" * 7 + "12345678901")
    assert len(sheba) == 26
    assert iban_ok(sheba)
    assert not iban_ok(sheba[:-1] + str((int(sheba[-1]) + 1) % 10))


def test_masking_finds_every_kind_and_leaves_ordinary_numbers() -> None:
    code = _national_code("008765432")
    card = _luhn("621986123456789")
    sheba = _iban("IR", "0170" + "0" * 7 + "98765432109")
    text = (
        f"Mina, born 1370, salary 45000000, national code {code}, card {card[:4]} {card[4:8]} "
        f"{card[8:12]} {card[12:]}, SHEBA {sheba}, mobile +98 912 345 6789, office 021-8888-1234, "
        "mina.k@example.org, 12 years of experience"
    )
    kinds = [kind for _, _, kind in find_pii(text)]
    assert kinds == ["NATIONAL_ID", "CARD", "IBAN", "PHONE", "PHONE", "EMAIL"]
    masker = Masker()
    masked = masker.mask(text)
    for value in (code, sheba, "mina.k@example.org", "+98 912 345 6789"):
        assert value not in masked
    assert "1370" in masked
    assert "45000000" in masked
    assert "12 years" in masked
    assert masker.unmask(masked) == text


def test_persian_digits_and_repeated_values_share_one_placeholder() -> None:
    masker = Masker()
    first = masker.mask("شماره‌ی من ۰۹۱۲۳۴۵۶۷۸۹ است")
    second = masker.mask("دوباره: 09123456789")
    assert placeholders(first) == placeholders(second) == ["[[PHONE_1]]"]
    assert masker.unmask(first) == "شماره‌ی من ۰۹۱۲۳۴۵۶۷۸۹ است"


def test_answers_tool_arguments_and_streams_are_restored() -> None:
    masker = Masker()
    masked = masker.mask("Email ali@example.com about the interview")
    token = placeholders(masked)[0]
    assert masker.unmask({"to": [token], "note": f"sent to {token}"}) == {
        "to": ["ali@example.com"],
        "note": "sent to ali@example.com",
    }
    assert masker.unmask_text(f"model dropped a bracket: {token[1:]}") == (
        "model dropped a bracket: ali@example.com"
    )
    assert '"ali@example.com"' in masker.unmask_json_text(f'{{"to": "{token}"}}')
    stream = StreamUnmasker(masker)
    pieces = ["Write to [", "[EMA", "IL_1]", "] today"]
    out = "".join(stream.feed(p) for p in pieces) + stream.flush()
    assert out == "Write to ali@example.com today"


def test_disabled_masker_and_messages_from_the_model_stay_untouched() -> None:
    text = "call 09123456789"
    assert Masker.disabled().mask(text) == text
    masker = Masker()
    messages = masker.mask_messages(
        [
            {"role": "user", "content": [{"type": "text", "text": text}]},
            {"role": "assistant", "content": text},
        ]
    )
    assert messages[0]["content"][0]["text"] == "call [[PHONE_1]]"
    assert messages[1]["content"] == text
    restored = Masker.from_dict(masker.to_dict())
    assert restored.unmask("[[PHONE_1]]") == "09123456789"
