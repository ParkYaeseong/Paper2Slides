# Gemini Restoration Implementation Plan

> **For Claude:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Restore Gemini-first behavior across text and image generation without disturbing KBF SSO and access-control customizations.

**Architecture:** Keep the current `OpenAI` client integration for text stages, but point defaults at Gemini's OpenAI-compatible endpoint and remove hardcoded GPT model names. For image generation, switch defaults back to the Google Gemini provider and use native aspect-ratio configuration instead of GPT-specific size and padding behavior.

**Tech Stack:** Python 3.12, FastAPI, pytest, OpenAI Python SDK, requests, Pillow

---

### Task 1: Add Gemini restoration regression tests

**Files:**
- Create: `tests/test_gemini_restoration.py`

**Step 1: Write the failing test**

Add tests for:
- `run_summary_stage()` forwarding the configured `LLM_MODEL`
- `run_rag_stage()` forwarding the configured `LLM_MODEL` in fast mode
- `ImageGenerator(provider="google")` including `imageConfig.aspectRatio`
- `paper2slides/.env.example` advertising Gemini-first defaults

**Step 2: Run test to verify it fails**

Run: `python3 -m pytest tests/test_gemini_restoration.py -v`

Expected: FAIL because summary and fast-RAG still hardcode GPT defaults and Google image payloads do not yet include native aspect-ratio config.

**Step 3: Write minimal implementation**

Patch only the code paths needed for the new tests.

**Step 4: Run test to verify it passes**

Run: `python3 -m pytest tests/test_gemini_restoration.py -v`

Expected: PASS

### Task 2: Restore Gemini-first text defaults

**Files:**
- Modify: `paper2slides/core/stages/summary_stage.py`
- Modify: `paper2slides/core/stages/plan_stage.py`
- Modify: `paper2slides/core/stages/rag_stage.py`
- Modify: `paper2slides/rag/config.py`
- Modify: `paper2slides/generator/content_planner.py`
- Modify: `paper2slides/summary/general.py`
- Modify: `paper2slides/summary/paper.py`

**Step 1: Write the failing test**

Covered by Task 1.

**Step 2: Run test to verify it fails**

Run: `python3 -m pytest tests/test_gemini_restoration.py -v`

Expected: FAIL

**Step 3: Write minimal implementation**

- Replace GPT fallback models with Gemini fallbacks.
- Forward the configured `LLM_MODEL` through `summary_stage`.
- Forward the configured `LLM_MODEL` through fast `rag_stage`.

**Step 4: Run test to verify it passes**

Run: `python3 -m pytest tests/test_gemini_restoration.py -v`

Expected: text-model-related assertions pass.

### Task 3: Restore Gemini-native image ratio behavior

**Files:**
- Modify: `paper2slides/generator/image_generator.py`
- Modify: `paper2slides/core/stages/generate_stage.py`

**Step 1: Write the failing test**

Covered by Task 1.

**Step 2: Run test to verify it fails**

Run: `python3 -m pytest tests/test_gemini_restoration.py -v`

Expected: FAIL because the Google image payload lacks `imageConfig.aspectRatio`, and generation still carries GPT-size assumptions.

**Step 3: Write minimal implementation**

- Default image provider to Google Gemini.
- Add aspect-ratio env handling for slides and posters.
- Send Gemini-native `generationConfig.imageConfig.aspectRatio`.
- Remove normal-path padding so images keep their native generated ratio.

**Step 4: Run test to verify it passes**

Run: `python3 -m pytest tests/test_gemini_restoration.py -v`

Expected: image payload assertions pass.

### Task 4: Restore Gemini-first configuration docs

**Files:**
- Modify: `paper2slides/.env.example`
- Modify: `README.md`
- Modify: `docker/README.md`

**Step 1: Write the failing test**

Covered by Task 1 for `.env.example`.

**Step 2: Run test to verify it fails**

Run: `python3 -m pytest tests/test_gemini_restoration.py -v`

Expected: FAIL because `.env.example` still documents GPT/OpenAI-first defaults.

**Step 3: Write minimal implementation**

- Update `.env.example` to Gemini-first defaults.
- Document Gemini text endpoint and Google image defaults.
- Keep SSO env vars unchanged.

**Step 4: Run test to verify it passes**

Run: `python3 -m pytest tests/test_gemini_restoration.py -v`

Expected: PASS

### Task 5: Run focused verification

**Files:**
- Test: `tests/test_auth.py`
- Test: `tests/test_output_delivery.py`
- Test: `tests/test_session_access.py`
- Test: `tests/test_gemini_restoration.py`

**Step 1: Run regression tests**

Run: `python3 -m pytest tests/test_auth.py tests/test_output_delivery.py tests/test_session_access.py tests/test_gemini_restoration.py -v`

Expected: PASS

**Step 2: Review diff**

Run: `git -C /opt/Paper2Slides diff --stat`

Expected: only Gemini restoration files plus docs/tests are modified; SSO/auth files remain functionally intact.
