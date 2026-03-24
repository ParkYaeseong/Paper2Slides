# Native Gemini Text/RAG Design

## Goal

Convert Paper2Slides text inference paths from the Gemini OpenAI compatibility layer to native Gemini REST calls, while preserving existing user-visible behavior, SSO integration, and KBF customizations.

## Current State

- Text stages (`summary`, `plan`, fast `RAG`) instantiate `openai.OpenAI` and call `chat.completions.create()`.
- The internal `RAGClient` delegates completion and embedding work to `lightrag.llm.openai`.
- `.env` and `.env.example` expose `RAG_LLM_BASE_URL`, which exists only because the text stack still pretends Gemini is an OpenAI provider.
- Image generation already uses the native Google Gemini REST API for the `google` provider.

## Requirements

- Remove the OpenAI compatibility dependency from text generation paths.
- Keep image generation on the native Google Gemini path.
- Preserve current stage behavior and output contracts as much as possible.
- Preserve SSO/KBF settings untouched.
- Keep the runtime configuration simple: user should only need to provide Gemini API keys.

## Approaches

### 1. Full SDK rewrite (`google-genai`)

Replace all OpenAI-style calls with the Google GenAI SDK.

Pros:
- Semantically cleanest.
- Direct access to Gemini-native features.

Cons:
- Introduces a new dependency.
- Requires broader refactors in the short term.
- Higher regression risk because current code expects OpenAI-like message and response shapes.

### 2. Native Gemini REST wrapper over existing call sites

Add a small internal Gemini client layer that accepts current message inputs and returns the small subset of response shape the app already uses.

Pros:
- Keeps most call sites stable.
- Avoids adding a new SDK dependency.
- Makes all text traffic genuinely Gemini-native.

Cons:
- Requires a small internal compatibility shim.
- Still leaves some OpenAI-shaped concepts inside our code, though not in the network path.

### 3. Partial conversion

Convert `summary`/`plan` only and leave `RAGClient` on `lightrag.llm.openai`.

Pros:
- Smallest patch.

Cons:
- Fails the user's requirement: RAG would still run through the OpenAI compatibility path.

## Decision

Use approach 2.

This keeps the refactor bounded while satisfying the actual requirement: all text and RAG calls should go through native Gemini endpoints, not the OpenAI compatibility endpoint.

## Proposed Architecture

Add a shared Gemini text module under `paper2slides/llm/` with:

- A small native REST client for `generateContent`.
- A helper that converts existing OpenAI-style `messages` payloads into Gemini `contents`.
- A minimal response object exposing `choices[0].message.content`.
- An embedding helper for `embedContent` using Gemini embeddings.

Then switch these areas to the shared Gemini layer:

- `core/stages/summary_stage.py`
- `core/stages/plan_stage.py`
- `core/stages/rag_stage.py`
- `generator/content_planner.py`
- `generator/image_generator.py` for custom style text parsing
- `rag/query.py`
- `rag/client.py`
- `summary/general.py`
- `summary/paper.py`

## Configuration Changes

- Remove the need for `RAG_LLM_BASE_URL` in the native Gemini path.
- Introduce or reuse a native Gemini API base variable for text if needed, defaulting to `https://generativelanguage.googleapis.com/v1beta`.
- Set text defaults to Gemini 3 models.
- Set embedding defaults to Gemini embeddings.

## Error Handling

- Preserve existing exception surfaces where practical.
- Raise clear failures for missing Gemini API keys.
- Validate Gemini responses and fail explicitly on empty or malformed outputs.

## Testing Strategy

- Replace OpenAI compatibility assertions in `tests/test_gemini_restoration.py` with native Gemini assertions.
- Add focused tests for:
  - message conversion from OpenAI-style content to Gemini `contents`
  - text generation request shaping
  - embedding request shaping
  - stage-level propagation of configured Gemini models

## Risks

- LightRAG integration may rely on subtle `openai_*` helper behavior.
- Gemini multimodal message conversion must preserve current text/image ordering.
- Structured JSON output for style parsing must remain parseable.

## Risk Mitigation

- Keep the adapter narrow and deterministic.
- Add explicit tests for multimodal content conversion and JSON response mode.
- Avoid changing SSO/auth/web app code.
