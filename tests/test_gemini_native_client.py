import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def test_gemini_client_posts_native_generate_content_payload(monkeypatch):
    from paper2slides.llm.gemini_native import GeminiClient
    import paper2slides.llm.gemini_native as gemini_native

    captured = {}

    class DummyResponse:
        status_code = 200
        text = ""

        def json(self):
            return {
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {"text": "native response"},
                            ]
                        }
                    }
                ]
            }

    def fake_post(url, headers=None, json=None, timeout=None):
        captured["url"] = url
        captured["headers"] = headers
        captured["json"] = json
        captured["timeout"] = timeout
        return DummyResponse()

    monkeypatch.setattr(gemini_native.requests, "post", fake_post)

    client = GeminiClient(api_key="test-key", api_base_url="https://gemini.invalid/v1beta")
    response = client.chat.completions.create(
        model="gemini-3-flash-preview",
        messages=[{"role": "user", "content": "Hello Gemini"}],
        max_tokens=123,
        temperature=0.4,
    )

    assert response.choices[0].message.content == "native response"
    assert captured["url"] == "https://gemini.invalid/v1beta/models/gemini-3-flash-preview:generateContent"
    assert captured["headers"]["x-goog-api-key"] == "test-key"
    assert captured["json"]["contents"] == [
        {
            "role": "user",
            "parts": [{"text": "Hello Gemini"}],
        }
    ]
    assert captured["json"]["generationConfig"]["maxOutputTokens"] == 123
    assert captured["json"]["generationConfig"]["temperature"] == 0.4


def test_gemini_client_preserves_multimodal_message_order(monkeypatch):
    from paper2slides.llm.gemini_native import GeminiClient
    import paper2slides.llm.gemini_native as gemini_native

    captured = {}

    class DummyResponse:
        status_code = 200
        text = ""

        def json(self):
            return {
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {"text": "ok"},
                            ]
                        }
                    }
                ]
            }

    def fake_post(url, headers=None, json=None, timeout=None):
        captured["json"] = json
        return DummyResponse()

    monkeypatch.setattr(gemini_native.requests, "post", fake_post)

    client = GeminiClient(api_key="test-key", api_base_url="https://gemini.invalid/v1beta")
    client.chat.completions.create(
        model="gemini-3-flash-preview",
        messages=[
            {"role": "system", "content": "Follow the system rules."},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "Before image"},
                    {"type": "image_url", "image_url": {"url": "data:image/png;base64,QUJD"}},
                    {"type": "text", "text": "After image"},
                ],
            },
        ],
    )

    assert captured["json"]["systemInstruction"] == {
        "parts": [{"text": "Follow the system rules."}]
    }
    assert captured["json"]["contents"] == [
        {
            "role": "user",
            "parts": [
                {"text": "Before image"},
                {"inlineData": {"mimeType": "image/png", "data": "QUJD"}},
                {"text": "After image"},
            ],
        }
    ]


def test_gemini_client_maps_json_object_response_format(monkeypatch):
    from paper2slides.llm.gemini_native import GeminiClient
    import paper2slides.llm.gemini_native as gemini_native

    captured = {}

    class DummyResponse:
        status_code = 200
        text = ""

        def json(self):
            return {
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {"text": '{"valid": true}'},
                            ]
                        }
                    }
                ]
            }

    def fake_post(url, headers=None, json=None, timeout=None):
        captured["json"] = json
        return DummyResponse()

    monkeypatch.setattr(gemini_native.requests, "post", fake_post)

    client = GeminiClient(api_key="test-key", api_base_url="https://gemini.invalid/v1beta")
    response = client.chat.completions.create(
        model="gemini-3-flash-preview",
        messages=[{"role": "user", "content": "Return JSON"}],
        response_format={"type": "json_object"},
    )

    assert response.choices[0].message.content == '{"valid": true}'
    assert captured["json"]["generationConfig"]["responseMimeType"] == "application/json"


def test_gemini_embed_texts_uses_native_embed_content_endpoint(monkeypatch):
    from paper2slides.llm.gemini_native import gemini_embed_texts
    import paper2slides.llm.gemini_native as gemini_native

    captured = []

    class DummyResponse:
        status_code = 200
        text = ""

        def __init__(self, values):
            self._values = values

        def json(self):
            return {"embedding": {"values": self._values}}

    def fake_post(url, headers=None, json=None, timeout=None):
        captured.append((url, headers, json, timeout))
        values = [float(len(captured)), float(len(captured) + 1)]
        return DummyResponse(values)

    monkeypatch.setattr(gemini_native.requests, "post", fake_post)

    vectors = gemini_embed_texts(
        ["alpha", "beta"],
        model="gemini-embedding-001",
        api_key="test-key",
        api_base_url="https://gemini.invalid/v1beta",
        task_type="SEMANTIC_SIMILARITY",
    )

    assert vectors == [[1.0, 2.0], [2.0, 3.0]]
    assert len(captured) == 2
    assert captured[0][0] == "https://gemini.invalid/v1beta/models/gemini-embedding-001:embedContent"
    assert captured[0][1]["x-goog-api-key"] == "test-key"
    assert captured[0][2]["content"] == {"parts": [{"text": "alpha"}]}
    assert captured[0][2]["taskType"] == "SEMANTIC_SIMILARITY"
