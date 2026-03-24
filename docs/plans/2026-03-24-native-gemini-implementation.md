# Native Gemini Text/RAG Implementation Plan

> **For Claude:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Move all text and RAG model calls off the OpenAI compatibility layer and onto native Gemini REST endpoints.

**Architecture:** Add a shared Gemini REST adapter that accepts the app's current message inputs, returns a minimal completion object, and exposes a Gemini embedding helper. Then route summary, planning, fast RAG, and LightRAG integration through that adapter while simplifying env defaults.

**Tech Stack:** Python, requests, pytest, Gemini REST API, existing Paper2Slides pipeline

---

### Task 1: Add failing tests for native Gemini defaults

**Files:**
- Modify: `tests/test_gemini_restoration.py`

**Step 1: Write the failing test**

Add assertions that `.env.example` no longer contains `RAG_LLM_BASE_URL` and instead contains a native Gemini base variable plus Gemini 3 defaults.

**Step 2: Run test to verify it fails**

Run: `python3 -m pytest tests/test_gemini_restoration.py::test_env_example_defaults_to_native_gemini -v`

Expected: FAIL because the current env template still references the OpenAI compatibility base URL.

**Step 3: Write minimal implementation**

Update env templates and config defaults to native Gemini names/values.

**Step 4: Run test to verify it passes**

Run the same pytest command.

Expected: PASS.

### Task 2: Add failing tests for Gemini request conversion

**Files:**
- Create: `tests/test_gemini_native_client.py`

**Step 1: Write the failing test**

Add tests for:
- text-only message conversion to Gemini `contents`
- multimodal message conversion preserving text/image order
- `response_format={"type": "json_object"}` mapping to `responseMimeType="application/json"`
- embedding request shaping for `gemini-embedding-001`

**Step 2: Run test to verify it fails**

Run: `python3 -m pytest tests/test_gemini_native_client.py -v`

Expected: FAIL because the Gemini adapter module does not exist yet.

**Step 3: Write minimal implementation**

Create the Gemini adapter module and only enough functionality to satisfy the tests.

**Step 4: Run test to verify it passes**

Run the same pytest command.

Expected: PASS.

### Task 3: Route summary, plan, and fast RAG stages through the Gemini adapter

**Files:**
- Modify: `paper2slides/core/stages/summary_stage.py`
- Modify: `paper2slides/core/stages/plan_stage.py`
- Modify: `paper2slides/core/stages/rag_stage.py`
- Modify: `paper2slides/generator/content_planner.py`
- Modify: `paper2slides/summary/general.py`
- Modify: `paper2slides/summary/paper.py`
- Modify: `paper2slides/rag/query.py`

**Step 1: Write the failing test**

Expand stage tests to assert the native Gemini client factory is called with the configured model and without any OpenAI compatibility base URL requirement.

**Step 2: Run test to verify it fails**

Run: `python3 -m pytest tests/test_gemini_restoration.py -v`

Expected: FAIL because stages still import and instantiate `openai.OpenAI`.

**Step 3: Write minimal implementation**

Replace `OpenAI` client construction with the shared Gemini adapter and update helper docs/comments accordingly.

**Step 4: Run test to verify it passes**

Run the same pytest command.

Expected: PASS.

### Task 4: Route LightRAG completion and embeddings through native Gemini helpers

**Files:**
- Modify: `paper2slides/rag/client.py`
- Modify: `paper2slides/rag/config.py`

**Step 1: Write the failing test**

Add tests that `RAGClient` builds completion and embedding functions from Gemini-native helpers and defaults `embedding_model` to `gemini-embedding-001`.

**Step 2: Run test to verify it fails**

Run: `python3 -m pytest tests/test_gemini_native_client.py tests/test_gemini_restoration.py -v`

Expected: FAIL because `RAGClient` still imports `lightrag.llm.openai`.

**Step 3: Write minimal implementation**

Swap in the Gemini completion and embedding helpers while preserving the callable contracts expected by `RAGAnything`.

**Step 4: Run test to verify it passes**

Run the same pytest command.

Expected: PASS.

### Task 5: Update docs and verify focused behavior

**Files:**
- Modify: `paper2slides/.env.example`
- Modify: `paper2slides/.env`
- Modify: `README.md`
- Modify: `docker/README.md`
- Modify: `tests/test_gemini_restoration.py`

**Step 1: Write the failing test**

Add or update doc/config assertions to reflect native Gemini wording and defaults.

**Step 2: Run test to verify it fails**

Run: `python3 -m pytest tests/test_gemini_restoration.py -v`

Expected: FAIL until docs/config are aligned.

**Step 3: Write minimal implementation**

Remove OpenAI compatibility references from docs/env examples and keep user-provided keys empty.

**Step 4: Run test to verify it passes**

Run:

```bash
python3 -m pytest tests/test_gemini_native_client.py tests/test_gemini_restoration.py tests/test_auth.py tests/test_session_access.py -v
```

Expected: PASS for available local dependencies.
