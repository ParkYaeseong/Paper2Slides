import base64
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


class FakeTracker:
    def __init__(self, emitted):
        self.emitted = emitted

    def track_gemini_response(self, **kwargs):
        usage = kwargs["raw_response"].get("usageMetadata") or {}
        self.emitted.append(
            {
                "provider": "google",
                "model": kwargs["model"],
                "operation": kwargs["operation"],
                "request_id": kwargs["request_id"],
                "total_tokens": usage.get("totalTokenCount", 0),
            }
        )

    def track_openai_response(self, **kwargs):
        usage = getattr(kwargs["response"], "usage", None)
        self.emitted.append(
            {
                "provider": "openai",
                "model": kwargs.get("model") or getattr(kwargs["response"], "model", "unknown"),
                "operation": kwargs["operation"],
                "request_id": kwargs["request_id"],
                "total_tokens": getattr(usage, "total_tokens", 0),
            }
        )

    def track_event(self, payload):
        self.emitted.append(payload)


def _stub_image_generator_imports():
    sys.modules.setdefault("dotenv", SimpleNamespace(load_dotenv=lambda *args, **kwargs: None))
    sys.modules.setdefault("lightrag", SimpleNamespace())
    sys.modules.setdefault("lightrag.utils", SimpleNamespace(EmbeddingFunc=lambda **kwargs: kwargs))
    sys.modules.setdefault("openai", SimpleNamespace(OpenAI=object))


def test_gemini_native_text_call_emits_usage_event(monkeypatch):
    import paper2slides.llm.gemini_native as gemini_native

    emitted = []

    class DummyResponse:
        status_code = 200
        text = ""

        def json(self):
            return {
                "candidates": [
                    {"content": {"parts": [{"text": "native response"}]}},
                ],
                "usageMetadata": {
                    "promptTokenCount": 80,
                    "candidatesTokenCount": 20,
                    "totalTokenCount": 100,
                },
            }

    monkeypatch.setattr(gemini_native, "_usage_tracker", FakeTracker(emitted), raising=False)
    monkeypatch.setattr(gemini_native.requests, "post", lambda *args, **kwargs: DummyResponse())

    result = gemini_native.gemini_complete(
        "gemini-3-flash-preview",
        "hello",
        api_key="test-key",
        api_base_url="https://gemini.invalid/v1beta",
    )

    assert result == "native response"
    assert emitted[0]["provider"] == "google"
    assert emitted[0]["operation"] == "chat"
    assert emitted[0]["total_tokens"] == 100


def test_gemini_embed_texts_emits_single_aggregated_usage_event(monkeypatch):
    import paper2slides.llm.gemini_native as gemini_native

    emitted = []
    usage_rows = [
        {"promptTokenCount": 10, "totalTokenCount": 10},
        {"promptTokenCount": 12, "totalTokenCount": 12},
    ]

    class DummyResponse:
        status_code = 200
        text = ""

        def __init__(self, index):
            self.index = index

        def json(self):
            return {
                "embedding": {"values": [float(self.index), float(self.index + 1)]},
                "usageMetadata": usage_rows[self.index],
            }

    calls = {"count": 0}

    def fake_post(*_args, **_kwargs):
        response = DummyResponse(calls["count"])
        calls["count"] += 1
        return response

    monkeypatch.setattr(gemini_native, "_usage_tracker", FakeTracker(emitted), raising=False)
    monkeypatch.setattr(gemini_native.requests, "post", fake_post)

    vectors = gemini_native.gemini_embed_texts(
        ["alpha", "beta"],
        api_key="test-key",
        api_base_url="https://gemini.invalid/v1beta",
    )

    assert vectors == [[0.0, 1.0], [1.0, 2.0]]
    assert len(emitted) == 1
    assert emitted[0]["provider"] == "google"
    assert emitted[0]["operation"] == "embedding"
    assert emitted[0]["total_tokens"] == 22


def test_openai_image_generation_emits_image_event(monkeypatch):
    _stub_image_generator_imports()
    import paper2slides.generator.image_generator as image_generator

    emitted = []

    class FakeResponses:
        @staticmethod
        def create(**_kwargs):
            return SimpleNamespace(
                model="gpt-4.1",
                usage=SimpleNamespace(
                    input_tokens=40,
                    output_tokens=10,
                    total_tokens=50,
                ),
                output=[
                    SimpleNamespace(
                        type="image_generation_call",
                        result=base64.b64encode(b"png-bytes").decode("utf-8"),
                        output_format="png",
                    )
                ],
            )

    class FakeOpenAIClient:
        def __init__(self, *args, **kwargs):
            self.responses = FakeResponses()

    monkeypatch.setattr(image_generator, "_usage_tracker", FakeTracker(emitted), raising=False)
    monkeypatch.setattr(image_generator, "OpenAI", FakeOpenAIClient)

    generator = image_generator.ImageGenerator(provider="openai", api_key="test-key", model="gpt-image-1")
    image_bytes, mime_type = generator._call_model_openai("Draw a slide", [])

    assert image_bytes == b"png-bytes"
    assert mime_type == "image/png"
    assert emitted[0]["provider"] == "openai"
    assert emitted[0]["operation"] == "image_generation"


def test_google_image_generation_emits_image_event(monkeypatch):
    _stub_image_generator_imports()
    import paper2slides.generator.image_generator as image_generator

    emitted = []

    class DummyResponse:
        status_code = 200
        text = ""

        def json(self):
            return {
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "inlineData": {
                                        "mimeType": "image/png",
                                        "data": base64.b64encode(b"google-png").decode("utf-8"),
                                    }
                                }
                            ]
                        }
                    }
                ],
                "usageMetadata": {
                    "promptTokenCount": 50,
                    "candidatesTokenCount": 12,
                    "totalTokenCount": 62,
                },
            }

    monkeypatch.setattr(image_generator, "_usage_tracker", FakeTracker(emitted), raising=False)
    monkeypatch.setattr(image_generator.requests, "post", lambda *args, **kwargs: DummyResponse())

    generator = image_generator.ImageGenerator(
        provider="google",
        api_key="test-key",
        model="gemini-3.1-flash-image-preview",
    )
    image_bytes, mime_type = generator._call_model_google("Draw a slide", [])

    assert image_bytes == b"google-png"
    assert mime_type == "image/png"
    assert emitted[0]["provider"] == "google"
    assert emitted[0]["operation"] == "image_generation"
