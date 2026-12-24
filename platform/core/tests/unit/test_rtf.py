from resana_core.services.documents import _rtf_text, contact_fields, language_of

ENGLISH = (
    b"{\\rtf1\\ansi\\ansicpg1252\\deff0{\\fonttbl{\\f0 Arial;}}{\\colortbl;\\red0\\green0\\blue0;}"
    b"{\\*\\generator Riched20 10.0;}\\uc1\\pard\\f0\\fs22 Ren\\'e9e Karimi\\par\r\n"
    b"Email: renee@example.com\\tab Phone: 0912 123 4567\\par\r\n"
    b"\\bullet  Python \\endash  FastAPI\\line Braces \\{ok\\} and a backslash \\\\.}"
)

PERSIAN = (
    b"{\\rtf1\\ansi\\ansicpg1256\\uc1{\\fonttbl{\\f0 Tahoma;}}\\pard\\rtlpar "
    b"\\u1587?\\u1575?\\u1585?\\u1575? \\u1705?\\u1585?\\u1740?\\u1605?\\u1740?\\par "
    b"\\u1575?\\u1740?\\u1605?\\u1740?\\u1604?: sara@example.com\\par "
    b"{\\*\\shppict{\\pict\\pngblip 89504e470d0a}}\\'c7\\'e1\\u-1?\\uc0\\u1576 }"
)


def test_english_rtf_becomes_plain_text() -> None:
    [text] = _rtf_text(ENGLISH)
    assert text.startswith("Renée Karimi\n")
    assert "Arial" not in text
    assert "Riched20" not in text
    assert "renee@example.com\tPhone: 0912 123 4567" in text
    assert "• Python – FastAPI\nBraces {ok} and a backslash \\." in text
    fields = contact_fields([text])
    assert fields["email"]["value"] == "renee@example.com"
    assert fields["phone"]["value"] == "+989121234567"


def test_persian_rtf_keeps_unicode_and_skips_pictures() -> None:
    [text] = _rtf_text(PERSIAN)
    assert text.startswith("سارا کریمی\n")
    assert "ایمیل: sara@example.com" in text
    assert "89504e" not in text
    assert "ال" in text
    assert text.endswith("ب")
    assert language_of([text]) == "fa"


def test_unknown_code_pages_fall_back_to_western() -> None:
    [text] = _rtf_text(b"{\\rtf1\\ansi\\ansicpg99999 Caf\\'e9}")
    assert text == "Café"


def test_uploads_are_recognised_by_their_content() -> None:
    from resana_core.services.files import sniff

    assert sniff(b"{\\rtf1\\ansi hello}", "text/plain") == "application/rtf"
    assert sniff(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 40, "application/msword") == (
        "application/msword"
    )
    assert sniff(b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00", "image/heic") == "image/heic"
    assert sniff(b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00", "image/heic") is None
    assert sniff("plain résumé text".encode(), "text/plain") == "text/plain"
