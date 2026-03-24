# Gemini Restoration Design

**Date:** 2026-03-24

**Goal:** Restore Paper2Slides to run `RAG`, `summary`, `plan`, and image generation with a Gemini API key by default, while preserving the existing KBF SSO and per-user access-control customizations.

## Scope

- Restore Gemini-first defaults for text LLM usage.
- Restore Gemini-first defaults for image generation.
- Restore native image aspect-ratio handling instead of GPT-specific size/padding behavior.
- Keep `api/auth.py`, `api/session_access.py`, protected output delivery, and other KBF SSO changes intact.

## Non-Goals

- Remove support for OpenAI or OpenRouter entirely.
- Rework the SSO flow or session metadata model.
- Replace all OpenAI SDK usage with the Google GenAI SDK in this pass.

## Current Problem

- The repo currently defaults text LLM paths to GPT-oriented models and base URLs.
- `summary_stage` still hardcodes `gpt-4o-mini`, which bypasses environment-driven Gemini configuration.
- Fast RAG queries still default to `gpt-4o`.
- Image generation defaults were changed for GPT-specific sizing, response-model routing, and post-generation padding.
- Those GPT-oriented defaults no longer match the intended Gemini-key deployment path.

## Approved Approach

Use Gemini's OpenAI-compatible endpoint for text LLM paths and the official Google Gemini image-generation path for images.

This keeps the current `OpenAI`-client-based code structure for text generation, minimizing churn, while restoring Gemini as the operational default. For images, use the existing Google provider path as the default provider and restore native aspect-ratio control through Gemini image config instead of GPT-specific output-size/padding logic.

## Design Details

### Text LLM Path

- Default `RAG_LLM_BASE_URL` to the Gemini OpenAI-compatible endpoint.
- Default `LLM_MODEL` to a Gemini text model suitable for fast multimodal querying and summarization.
- Remove stage-level hardcoded GPT model names so the configured Gemini model is actually used.

### Image Generation Path

- Default `IMAGE_GEN_PROVIDER` to `google`.
- Default `IMAGE_GEN_MODEL` to a current Gemini image-capable model.
- Add Gemini-native aspect-ratio configuration with `16:9` defaults for slides and posters.
- Stop forcing GPT-oriented output sizes and canvas padding during normal generation.
- Keep optional OpenAI/OpenRouter support in code for future override use, but do not make it the default path.

### Image Ratio Restoration

- Prefer Gemini `generationConfig.imageConfig.aspectRatio` over post-processing hacks.
- Save generated images directly unless text overlay is explicitly enabled.
- Retain text overlay support as an opt-in path only.

## Files Expected To Change

- `paper2slides/.env.example`
- `paper2slides/core/stages/rag_stage.py`
- `paper2slides/core/stages/summary_stage.py`
- `paper2slides/core/stages/plan_stage.py`
- `paper2slides/core/stages/generate_stage.py`
- `paper2slides/rag/config.py`
- `paper2slides/generator/content_planner.py`
- `paper2slides/generator/image_generator.py`
- `paper2slides/summary/general.py`
- `paper2slides/summary/paper.py`
- `README.md`
- `docker/README.md`
- `tests/test_gemini_restoration.py`

## Verification Plan

- Add tests that fail under the current GPT-biased behavior.
- Verify `summary_stage` forwards the configured Gemini model instead of hardcoded GPT values.
- Verify fast RAG forwards the configured Gemini model.
- Verify Google image payloads include native `16:9` aspect-ratio config.
- Verify the example env file documents Gemini-first defaults.
