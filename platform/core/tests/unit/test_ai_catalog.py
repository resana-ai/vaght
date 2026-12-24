"""Parsing catalog entries (pure functions): the shapes OpenRouter's two listings use."""

from resana_core.ai.catalog import parse_entries, parse_entry


def test_modalities_may_be_names_or_objects() -> None:
    chat = parse_entry(
        {
            "id": "vendor/chat:free",
            "architecture": {"input_modalities": ["text", "image"], "output_modalities": ["text"]},
            "supported_parameters": ["tools", "response_format"],
        },
        "chat",
    )
    assert chat.input_modalities == {"text", "image"}
    assert chat.parameters == {"tools", "response_format"}
    embedding = parse_entry(
        {
            "id": "vendor/embed",
            "architecture": {"input_modalities": ["text"], "output_modalities": ["embeddings"]},
            "input_modalities": [
                {"type": "text", "supported_inputs": {"max_context_length": {"value": 512}}}
            ],
            "output_modalities": [{"type": "embeddings", "supported_parameters": {}}],
            "supported_parameters": [],
        },
        "embedding",
    )
    assert embedding.input_modalities == {"text"}
    assert embedding.output_modalities == {"embeddings"}
    assert embedding.kind == "embedding"


def test_a_malformed_entry_is_left_out_not_fatal() -> None:
    models = parse_entries(
        [
            {"id": "vendor/good:free"},
            {"name": "no id"},
            {"id": "vendor/bad", "context_length": "lots"},
            "not an object",
        ],
        "chat",
    )
    assert [m.id for m in models] == ["vendor/good:free"]
