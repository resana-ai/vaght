"""Keyboards a bot reply carries, held to Telegram's limits, and where an update's chat is."""

import pytest

from resana_core.providers.messengers import (
    MarkupError,
    asks_contact,
    inline_keyboard,
    reply_keyboard,
)
from resana_core.services.bot_updates import callback_of, chat_of


def test_callback_data_is_counted_in_bytes_not_letters() -> None:
    fits = inline_keyboard([[{"text": "بله", "callback_data": "ب" * 32}]])
    assert fits == {"inline_keyboard": [[{"text": "بله", "callback_data": "ب" * 32}]]}
    with pytest.raises(MarkupError) as long:
        inline_keyboard([[{"text": "بله", "callback_data": "ب" * 33}]])
    assert long.value.field == "buttons[0][0].callback_data"
    assert "not 66" in str(long.value)


@pytest.mark.parametrize(
    ("rows", "field"),
    [
        ([], "buttons"),
        ([[]], "buttons[0]"),
        ([[{"text": "x"}]], "buttons[0][0]"),
        ([[{"text": "x", "callback_data": "a", "url": "https://example.org"}]], "buttons[0][0]"),
        ([[{"text": "x", "url": "ftp://example.org/file"}]], "buttons[0][0].url"),
        ([[{"text": "x", "url": "https:///nohost"}]], "buttons[0][0].url"),
        ([[{"text": " ", "callback_data": "a"}]], "buttons[0][0].text"),
        ([[{"text": "x" * 65, "callback_data": "a"}]], "buttons[0][0].text"),
        ([[{"text": str(i), "callback_data": str(i)} for i in range(9)]], "buttons[0]"),
        ([[{"text": "x", "callback_data": "a"}] for _ in range(101)], "buttons"),
    ],
)
def test_keyboards_telegram_would_refuse_name_the_part(
    rows: list[list[dict[str, str]]], field: str
) -> None:
    with pytest.raises(MarkupError) as refused:
        inline_keyboard(rows)
    assert refused.value.field == field


def test_url_buttons_take_web_and_telegram_links() -> None:
    built = inline_keyboard(
        [
            [
                {"text": "وب", "url": "https://example.org/j/1"},
                {"text": "tg", "url": "tg://resolve?domain=jobs"},
            ]
        ]
    )
    assert [b["url"] for b in built["inline_keyboard"][0]] == [
        "https://example.org/j/1",
        "tg://resolve?domain=jobs",
    ]


def test_a_reply_keyboard_is_one_time_and_may_ask_for_the_phone_number() -> None:
    built = reply_keyboard([[{"text": "شماره", "request_contact": True}], [{"text": "نه"}]])
    assert built == {
        "keyboard": [[{"text": "شماره", "request_contact": True}], [{"text": "نه"}]],
        "one_time_keyboard": True,
        "resize_keyboard": True,
    }
    assert asks_contact(built)
    assert not asks_contact(reply_keyboard([[{"text": "نه"}]]))
    assert not asks_contact({"inline_keyboard": [[{"text": "x", "callback_data": "a"}]]})


def test_an_updates_chat_and_button_press_are_found_where_telegram_puts_them() -> None:
    private = {"id": 6012345678, "type": "private", "first_name": "سارا"}
    assert chat_of({"update_id": 1, "message": {"chat": private}}) == ("6012345678", "private")
    assert chat_of({"update_id": 2, "edited_message": {"chat": private}}) == (
        "6012345678",
        "private",
    )
    group = {"id": -1002233445566, "type": "supergroup"}
    assert chat_of({"update_id": 3, "my_chat_member": {"chat": group}}) == (
        "-1002233445566",
        "supergroup",
    )
    pressed = {"update_id": 4, "callback_query": {"id": "4382", "message": {"chat": private}}}
    assert chat_of(pressed) == ("6012345678", "private")
    assert callback_of(pressed) == "4382"
    # an inline-mode press has no message, and an inline query no chat
    assert (
        chat_of({"update_id": 5, "callback_query": {"id": "1", "inline_message_id": "x"}}) is None
    )
    assert chat_of({"update_id": 6, "inline_query": {"id": "1", "query": "dev"}}) is None
    assert callback_of({"update_id": 7, "message": {"chat": private}}) is None
    assert chat_of({"update_id": 8, "message": {"chat": {"id": "6012345678"}}}) is None
