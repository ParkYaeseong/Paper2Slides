import asyncio
import ast
import base64
import io
import json
import sys
from pathlib import Path
from types import ModuleType
from types import SimpleNamespace

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from paper2slides.core.paths import get_config_dir
from paper2slides.core.paths import get_rag_checkpoint
from paper2slides.core.paths import get_summary_checkpoint


def install_runtime_stubs(monkeypatch):
    dotenv_module = ModuleType("dotenv")
    dotenv_module.load_dotenv = lambda *args, **kwargs: None
    monkeypatch.setitem(sys.modules, "dotenv", dotenv_module)

    class DummyOpenAI:
        def __init__(self, *args, **kwargs):
            self.chat = SimpleNamespace(completions=SimpleNamespace(create=lambda *a, **k: None))
            self.responses = SimpleNamespace(create=lambda *a, **k: None)

    openai_module = ModuleType("openai")
    openai_module.OpenAI = DummyOpenAI
    monkeypatch.setitem(sys.modules, "openai", openai_module)

    rag_module = ModuleType("rag")
    rag_module.RAGQueryResult = dict
    monkeypatch.setitem(sys.modules, "rag", rag_module)

    paper2slides_rag_module = ModuleType("paper2slides.rag")
    paper2slides_rag_module.RAGQueryResult = dict
    paper2slides_rag_module.RAG_PAPER_QUERIES = {"paper_info": ["List metadata"]}
    paper2slides_rag_module.RAG_QUERY_MODES = {"paper_info": "mix"}
    monkeypatch.setitem(sys.modules, "paper2slides.rag", paper2slides_rag_module)


def test_env_example_defaults_to_native_gemini():
    env_example = Path("/opt/Paper2Slides/paper2slides/.env.example").read_text()

    assert 'RAG_LLM_BASE_URL=' not in env_example
    assert 'GOOGLE_GENAI_BASE_URL="https://generativelanguage.googleapis.com/v1beta"' in env_example
    assert 'LLM_MODEL="gemini-3-flash-preview"' in env_example
    assert 'EMBEDDING_MODEL="gemini-embedding-001"' in env_example
    assert 'IMAGE_GEN_PROVIDER="google"' in env_example
    assert 'IMAGE_GEN_MODEL="gemini-3.1-flash-image-preview"' in env_example
    assert 'IMAGE_GEN_RESPONSE_MIME_TYPE=""' in env_example
    assert 'SLIDE_IMAGE_ASPECT_RATIO="16:9"' in env_example
    assert 'POSTER_IMAGE_ASPECT_RATIO="16:9"' in env_example


def test_internal_modules_do_not_import_top_level_internal_packages():
    package_root = Path("/opt/Paper2Slides/paper2slides")
    offenders = []
    forbidden_prefixes = ("rag", "summary")
    checked_roots = (
        package_root / "summary",
        package_root / "rag",
    )

    for root in checked_roots:
        for path in root.rglob("*.py"):
            tree = ast.parse(path.read_text(), filename=str(path))
            for node in ast.walk(tree):
                is_forbidden_top_level_import = (
                    node.module == "rag"
                    or node.module == "summary"
                    or node.module.startswith("rag.")
                    or node.module.startswith("summary.")
                ) if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module else False
                if (
                    isinstance(node, ast.ImportFrom)
                    and is_forbidden_top_level_import
                ):
                    offenders.append(f"{path.relative_to(package_root.parent)}:{node.lineno}")

    assert offenders == []


def test_summary_stage_uses_native_gemini_client_factory(tmp_path, monkeypatch):
    install_runtime_stubs(monkeypatch)

    import paper2slides.core.stages.summary_stage as summary_stage
    import paper2slides.summary as summary_module
    import paper2slides.summary.paper as paper_module

    base_dir = tmp_path / "demo"
    config = {"fast_mode": True, "content_type": "paper"}
    rag_checkpoint = get_rag_checkpoint(base_dir, config)
    rag_checkpoint.parent.mkdir(parents=True, exist_ok=True)
    rag_checkpoint.write_text(
        json.dumps(
            {
                "rag_results": {
                    "paper_info": [],
                    "motivation": [{"query": "q", "answer": "A" * 140, "success": True}],
                },
                "markdown_paths": [],
                "content_type": "paper",
            }
        )
    )

    captured = {}

    class DummyPaperContent:
        def __init__(self, **kwargs):
            self.__dict__.update(kwargs)

        def to_summary(self):
            return "summary text"

    class DummyClient:
        pass

    def fake_create_text_gemini_client(*, api_key=None, api_base_url=None):
        captured["api_key"] = api_key
        captured["api_base_url"] = api_base_url
        return DummyClient()

    async def fake_extract_paper(*, rag_results, llm_client, model, parallel, max_concurrency):
        captured["llm_client"] = llm_client
        captured["model"] = model
        return DummyPaperContent(paper_info="metadata")

    async def fake_extract_paper_metadata_from_markdown(**kwargs):
        return "paper metadata"

    monkeypatch.setenv("RAG_LLM_API_KEY", "test-key")
    monkeypatch.setenv("GOOGLE_GENAI_BASE_URL", "https://gemini.invalid/v1beta")
    monkeypatch.setenv("LLM_MODEL", "gemini-3.1-pro-preview")
    monkeypatch.setattr(summary_stage, "create_text_gemini_client", fake_create_text_gemini_client)
    monkeypatch.setattr(summary_module, "extract_paper", fake_extract_paper)
    monkeypatch.setattr(paper_module, "extract_paper_metadata_from_markdown", fake_extract_paper_metadata_from_markdown)

    asyncio.run(summary_stage.run_summary_stage(base_dir, config))

    assert captured["api_key"] == "test-key"
    assert captured["api_base_url"] == "https://gemini.invalid/v1beta"
    assert isinstance(captured["llm_client"], DummyClient)
    assert captured["model"] == "gemini-3.1-pro-preview"


def test_fast_rag_stage_uses_native_gemini_client_factory(tmp_path, monkeypatch):
    install_runtime_stubs(monkeypatch)

    import paper2slides.core.stages.rag_stage as rag_stage

    input_file = tmp_path / "paper.pdf"
    input_file.write_bytes(b"%PDF-1.4")

    captured = {}

    class DummyClient:
        pass

    def fake_create_text_gemini_client(*, api_key=None, api_base_url=None):
        captured["api_key"] = api_key
        captured["api_base_url"] = api_base_url
        return DummyClient()

    class FakeBatchParser:
        def __init__(self, *args, **kwargs):
            pass

        def process_batch(self, file_paths, output_dir, parse_method, recursive):
            output_path = Path(output_dir)
            output_path.mkdir(parents=True, exist_ok=True)
            (output_path / "paper.md").write_text("# Parsed paper\n\nBody")
            return SimpleNamespace(successful_files=file_paths)

    async def fake_run_fast_queries_by_category(**kwargs):
        captured["client"] = kwargs.get("client")
        captured["model"] = kwargs.get("model")
        return {"paper_info": []}

    monkeypatch.setenv("RAG_LLM_API_KEY", "test-key")
    monkeypatch.setenv("GOOGLE_GENAI_BASE_URL", "https://gemini.invalid/v1beta")
    monkeypatch.setenv("LLM_MODEL", "gemini-3.1-pro-preview")
    monkeypatch.setattr(rag_stage, "create_text_gemini_client", fake_create_text_gemini_client)
    monkeypatch.setattr(rag_stage, "_run_fast_queries_by_category", fake_run_fast_queries_by_category)
    raganything_package = ModuleType("paper2slides.raganything")
    batch_parser_module = ModuleType("paper2slides.raganything.batch_parser")
    batch_parser_module.BatchParser = FakeBatchParser
    monkeypatch.setitem(sys.modules, "paper2slides.raganything", raganything_package)
    monkeypatch.setitem(sys.modules, "paper2slides.raganything.batch_parser", batch_parser_module)

    result = asyncio.run(
        rag_stage.run_rag_stage(
            tmp_path / "project",
            {
                "input_path": str(input_file),
                "content_type": "paper",
                "fast_mode": True,
            },
        )
    )

    assert captured["api_key"] == "test-key"
    assert captured["api_base_url"] == "https://gemini.invalid/v1beta"
    assert isinstance(captured["client"], DummyClient)
    assert captured["model"] == "gemini-3.1-pro-preview"
    assert result["mode"] == "fast"


def test_google_image_generation_uses_native_aspect_ratio(monkeypatch):
    install_runtime_stubs(monkeypatch)

    import paper2slides.generator.image_generator as image_generator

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
                                {
                                    "inlineData": {
                                        "mimeType": "image/png",
                                        "data": base64.b64encode(b"image-bytes").decode("utf-8"),
                                    }
                                }
                            ]
                        }
                    }
                ]
            }

    def fake_post(url, params=None, json=None, timeout=None):
        captured["payload"] = json
        return DummyResponse()

    monkeypatch.setenv("IMAGE_GEN_RESPONSE_MIME_TYPE", "image/png")
    monkeypatch.setenv("IMAGE_GEN_ASPECT_RATIO", "16:9")
    monkeypatch.setattr(image_generator.requests, "post", fake_post)

    generator = image_generator.ImageGenerator(
        provider="google",
        api_key="test-key",
        model="gemini-2.5-flash-image",
    )

    image_data, mime_type = generator._call_model_google("Draw a slide background", [])

    assert image_data == b"image-bytes"
    assert mime_type == "image/png"
    assert captured["payload"]["generationConfig"]["imageConfig"]["aspectRatio"] == "16:9"
    assert "responseMimeType" not in captured["payload"]["generationConfig"]


def test_generate_stage_preserves_native_image_dimensions(tmp_path, monkeypatch):
    install_runtime_stubs(monkeypatch)

    import paper2slides.core.stages.generate_stage as generate_stage
    import paper2slides.generator.image_generator as image_generator_module

    base_dir = tmp_path / "demo"
    config = {
        "fast_mode": True,
        "content_type": "general",
        "output_type": "slides",
        "style": "academic",
        "slides_length": "medium",
    }
    config_dir = get_config_dir(base_dir, config)
    config_dir.mkdir(parents=True, exist_ok=True)

    summary_checkpoint = get_summary_checkpoint(base_dir, config)
    summary_checkpoint.parent.mkdir(parents=True, exist_ok=True)
    summary_checkpoint.write_text(
        json.dumps(
            {
                "content_type": "general",
                "content": {"content": "summary", "raw_rag_results": []},
                "origin": {"tables": [], "figures": [], "base_path": ""},
            }
        )
    )
    (config_dir / "checkpoint_plan.json").write_text(
        json.dumps(
            {
                "content_type": "general",
                "origin": {"tables": [], "figures": [], "base_path": ""},
                "plan": {
                    "output_type": "slides",
                    "sections": [
                        {
                            "id": "slide_01",
                            "title": "Intro",
                            "type": "opening",
                            "content": "hello",
                            "tables": [],
                            "figures": [],
                        }
                    ],
                    "metadata": {},
                },
            }
        )
    )

    class FakeGenerator:
        def generate(self, plan, gen_input, max_workers=1, save_callback=None):
            image = Image.new("RGB", (1200, 800), (255, 0, 0))
            buffer = io.BytesIO()
            image.save(buffer, format="PNG")
            return [SimpleNamespace(section_id="slide_01", image_data=buffer.getvalue(), mime_type="image/png")]

    monkeypatch.setenv("RENDER_TEXT_OVERLAY", "false")
    monkeypatch.setattr(image_generator_module, "ImageGenerator", FakeGenerator)

    result = asyncio.run(generate_stage.run_generate_stage(base_dir, config_dir, config))

    output_dir = Path(result["output_dir"])
    output_file = next(output_dir.glob("*.png"))
    with Image.open(output_file) as generated_image:
        assert generated_image.size == (1200, 800)
