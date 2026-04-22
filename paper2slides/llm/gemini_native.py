import asyncio
import os
import numpy as np
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple
from uuid import uuid4

import requests


DEFAULT_GEMINI_API_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
DEFAULT_GEMINI_TEXT_MODEL = "gemini-3-flash-preview"
DEFAULT_GEMINI_EMBEDDING_MODEL = "gemini-embedding-001"
_usage_tracker = None


@dataclass
class _GeminiMessage:
    content: str


@dataclass
class _GeminiChoice:
    message: _GeminiMessage


@dataclass
class GeminiChatCompletion:
    choices: List[_GeminiChoice]
    raw_response: Dict[str, Any]


class _NoOpUsageTracker:
    def track_event(self, payload: Dict[str, Any]) -> None:
        return None

    def track_openai_response(self, **kwargs: Any) -> None:
        return None

    def track_gemini_response(self, **kwargs: Any) -> None:
        return None


def _get_usage_tracker():
    global _usage_tracker
    if _usage_tracker is not None:
        return _usage_tracker

    try:
        from kbf_llm_usage import KbfLlmUsageClient
    except ImportError:
        _usage_tracker = _NoOpUsageTracker()
    else:
        _usage_tracker = KbfLlmUsageClient.from_env(
            service_id="paper2slides",
            service_name="Paper2Slides",
        )
    return _usage_tracker


def _build_request_id(prefix: str) -> str:
    return f"{prefix}-{uuid4()}"


def _sum_usage_metadata(raw_responses: List[Dict[str, Any]]) -> Dict[str, int]:
    totals = {
        "input_tokens": 0,
        "output_tokens": 0,
        "total_tokens": 0,
        "cached_input_tokens": 0,
    }
    for raw_response in raw_responses:
        usage = raw_response.get("usageMetadata") or {}
        totals["input_tokens"] += int(usage.get("promptTokenCount") or 0)
        totals["output_tokens"] += int(usage.get("candidatesTokenCount") or 0)
        totals["total_tokens"] += int(usage.get("totalTokenCount") or 0)
        totals["cached_input_tokens"] += int(usage.get("cachedContentTokenCount") or 0)
    return totals


def _normalize_api_base_url(api_base_url: Optional[str] = None) -> str:
    base_url = api_base_url or os.getenv(
        "GOOGLE_GENAI_BASE_URL",
        DEFAULT_GEMINI_API_BASE_URL,
    )
    return base_url.rstrip("/")


def _raise_for_status(response) -> None:
    if getattr(response, "status_code", 200) >= 400:
        raise RuntimeError(
            f"Gemini API request failed with status {response.status_code}: {getattr(response, 'text', '')}"
        )


def _parse_data_url(url: str) -> Tuple[str, str]:
    if not isinstance(url, str) or not url.startswith("data:") or ";base64," not in url:
        raise ValueError("Only base64 data URLs are supported for Gemini multimodal requests.")
    prefix, data = url.split(",", 1)
    mime_type = prefix[5:].split(";", 1)[0]
    if not mime_type:
        raise ValueError("Missing MIME type in data URL.")
    return mime_type, data


def _content_to_parts(content: Any) -> List[Dict[str, Any]]:
    if content is None:
        return []
    if isinstance(content, str):
        return [{"text": content}]
    if not isinstance(content, Sequence):
        raise TypeError(f"Unsupported message content type: {type(content)!r}")

    parts: List[Dict[str, Any]] = []
    for item in content:
        if isinstance(item, str):
            parts.append({"text": item})
            continue
        if not isinstance(item, dict):
            raise TypeError(f"Unsupported content item type: {type(item)!r}")

        item_type = item.get("type")
        if item_type in {"text", "input_text"}:
            text = item.get("text", "")
            if text:
                parts.append({"text": text})
            continue
        if item_type in {"image_url", "input_image"}:
            if item_type == "image_url":
                image_url = item.get("image_url", {})
                url = image_url.get("url") if isinstance(image_url, dict) else image_url
            else:
                url = item.get("image_url")
            mime_type, data = _parse_data_url(url)
            parts.append(
                {
                    "inlineData": {
                        "mimeType": mime_type,
                        "data": data,
                    }
                }
            )
            continue
        raise ValueError(f"Unsupported content item type: {item_type!r}")
    return parts


def _messages_to_gemini_payload(messages: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    payload: Dict[str, Any] = {"contents": []}
    system_parts: List[Dict[str, Any]] = []

    for message in messages:
        role = message.get("role", "user")
        parts = _content_to_parts(message.get("content"))
        if not parts:
            continue
        if role == "system":
            system_parts.extend(parts)
            continue
        payload["contents"].append(
            {
                "role": "model" if role == "assistant" else "user",
                "parts": parts,
            }
        )

    if system_parts:
        payload["systemInstruction"] = {"parts": system_parts}
    return payload


def _build_generation_config(
    *,
    max_tokens: Optional[int] = None,
    max_completion_tokens: Optional[int] = None,
    temperature: Optional[float] = None,
    response_format: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    config: Dict[str, Any] = {}
    max_output_tokens = max_completion_tokens if max_completion_tokens is not None else max_tokens
    if max_output_tokens is not None:
        config["maxOutputTokens"] = max_output_tokens
    if temperature is not None:
        config["temperature"] = temperature
    if response_format and response_format.get("type") == "json_object":
        config["responseMimeType"] = "application/json"
    return config


def _extract_text(response_json: Dict[str, Any]) -> str:
    texts: List[str] = []
    for candidate in response_json.get("candidates", []):
        content = candidate.get("content", {})
        for part in content.get("parts", []):
            text = part.get("text")
            if text:
                texts.append(text)
    return "\n".join(texts).strip()


class _GeminiChatCompletions:
    def __init__(self, client: "GeminiClient"):
        self._client = client

    def create(
        self,
        *,
        model: str,
        messages: Sequence[Dict[str, Any]],
        max_tokens: Optional[int] = None,
        max_completion_tokens: Optional[int] = None,
        temperature: Optional[float] = None,
        response_format: Optional[Dict[str, Any]] = None,
        extra_body: Optional[Dict[str, Any]] = None,
        **_: Any,
    ) -> GeminiChatCompletion:
        payload = _messages_to_gemini_payload(messages)
        generation_config = _build_generation_config(
            max_tokens=max_tokens,
            max_completion_tokens=max_completion_tokens,
            temperature=temperature,
            response_format=response_format,
        )
        if generation_config:
            payload["generationConfig"] = generation_config
        if extra_body:
            payload.update(extra_body)

        response = requests.post(
            f"{self._client.api_base_url}/models/{model}:generateContent",
            headers={
                "Content-Type": "application/json",
                "x-goog-api-key": self._client.api_key,
            },
            json=payload,
            timeout=self._client.timeout,
        )
        _raise_for_status(response)
        raw_response = response.json()
        text = _extract_text(raw_response)
        return GeminiChatCompletion(
            choices=[_GeminiChoice(message=_GeminiMessage(content=text))],
            raw_response=raw_response,
        )


class GeminiClient:
    def __init__(
        self,
        *,
        api_key: str,
        api_base_url: Optional[str] = None,
        timeout: int = 120,
    ):
        if not api_key:
            raise ValueError("Gemini API key is required.")
        self.api_key = api_key
        self.api_base_url = _normalize_api_base_url(api_base_url)
        self.timeout = timeout
        self.chat = SimpleNamespace(completions=_GeminiChatCompletions(self))


def create_text_gemini_client(
    *,
    api_key: Optional[str] = None,
    api_base_url: Optional[str] = None,
    timeout: int = 120,
) -> GeminiClient:
    return GeminiClient(
        api_key=api_key or os.getenv("RAG_LLM_API_KEY", ""),
        api_base_url=api_base_url,
        timeout=timeout,
    )


def _build_messages(
    prompt: str,
    system_prompt: Optional[str] = None,
    history_messages: Optional[Sequence[Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    messages: List[Dict[str, Any]] = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    if history_messages:
        messages.extend(history_messages)
    if prompt:
        messages.append({"role": "user", "content": prompt})
    return messages


def gemini_complete(
    model: str,
    prompt: str,
    *,
    system_prompt: Optional[str] = None,
    history_messages: Optional[Sequence[Dict[str, Any]]] = None,
    messages: Optional[Sequence[Dict[str, Any]]] = None,
    api_key: Optional[str] = None,
    api_base_url: Optional[str] = None,
    **kwargs: Any,
) -> str:
    request_id = kwargs.pop("request_id", _build_request_id("gemini-chat"))
    client = create_text_gemini_client(api_key=api_key, api_base_url=api_base_url)
    response = client.chat.completions.create(
        model=model,
        messages=messages or _build_messages(prompt, system_prompt, history_messages),
        max_tokens=kwargs.get("max_tokens"),
        max_completion_tokens=kwargs.get("max_completion_tokens"),
        temperature=kwargs.get("temperature"),
        response_format=kwargs.get("response_format"),
    )
    _get_usage_tracker().track_gemini_response(
        raw_response=response.raw_response,
        operation="chat",
        request_id=request_id,
        model=model,
        route="paper2slides.llm.gemini_native.gemini_complete",
        meta={
            "has_system_prompt": bool(system_prompt),
            "history_message_count": len(history_messages or []),
        },
    )
    return response.choices[0].message.content


async def gemini_complete_if_cache(
    model: str,
    prompt: str,
    *,
    system_prompt: Optional[str] = None,
    history_messages: Optional[Sequence[Dict[str, Any]]] = None,
    messages: Optional[Sequence[Dict[str, Any]]] = None,
    api_key: Optional[str] = None,
    api_base_url: Optional[str] = None,
    **kwargs: Any,
) -> str:
    return await asyncio.to_thread(
        gemini_complete,
        model,
        prompt,
        system_prompt=system_prompt,
        history_messages=history_messages,
        messages=messages,
        api_key=api_key,
        api_base_url=api_base_url,
        **kwargs,
    )


def gemini_embed_texts(
    texts: Iterable[str],
    *,
    model: str = DEFAULT_GEMINI_EMBEDDING_MODEL,
    api_key: Optional[str] = None,
    api_base_url: Optional[str] = None,
    task_type: Optional[str] = None,
    output_dimensionality: Optional[int] = None,
    timeout: int = 120,
) -> List[List[float]]:
    resolved_api_key = api_key or os.getenv("RAG_LLM_API_KEY", "")
    if not resolved_api_key:
        raise ValueError("Gemini API key is required.")
    request_id = _build_request_id("gemini-embed")

    base_url = _normalize_api_base_url(api_base_url)
    headers = {
        "Content-Type": "application/json",
        "x-goog-api-key": resolved_api_key,
    }

    embeddings: List[List[float]] = []
    raw_responses: List[Dict[str, Any]] = []
    for text in texts:
        payload: Dict[str, Any] = {"content": {"parts": [{"text": text}]}}
        if task_type:
            payload["taskType"] = task_type
        if output_dimensionality is not None:
            payload["outputDimensionality"] = output_dimensionality

        response = requests.post(
            f"{base_url}/models/{model}:embedContent",
            headers=headers,
            json=payload,
            timeout=timeout,
        )
        _raise_for_status(response)
        raw_response = response.json()
        raw_responses.append(raw_response)
        embeddings.append(raw_response.get("embedding", {}).get("values", []))

    if raw_responses:
        totals = _sum_usage_metadata(raw_responses)
        _get_usage_tracker().track_event(
            {
                "provider": "google",
                "model": model,
                "operation": "embedding",
                "status": "success",
                "request_id": request_id,
                "input_tokens": totals["input_tokens"],
                "output_tokens": totals["output_tokens"],
                "total_tokens": totals["total_tokens"],
                "cached_input_tokens": totals["cached_input_tokens"],
                "route": "paper2slides.llm.gemini_native.gemini_embed_texts",
                "meta": {
                    "batch_size": len(embeddings),
                    "task_type": task_type,
                    "output_dimensionality": output_dimensionality,
                },
            }
        )
    return [np.array(e) for e in embeddings]


async def gemini_embed(
    texts: Iterable[str],
    *,
    model: str = DEFAULT_GEMINI_EMBEDDING_MODEL,
    api_key: Optional[str] = None,
    api_base_url: Optional[str] = None,
    task_type: Optional[str] = None,
    output_dimensionality: Optional[int] = None,
    timeout: int = 120,
) -> List[List[float]]:
    return await asyncio.to_thread(
        gemini_embed_texts,
        list(texts),
        model=model,
        api_key=api_key,
        api_base_url=api_base_url,
        task_type=task_type,
        output_dimensionality=output_dimensionality,
        timeout=timeout,
    )
