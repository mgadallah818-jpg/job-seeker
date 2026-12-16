"""Optional LLM helper supporting Gemini, OpenAI, OpenRouter, and Groq via REST."""

from __future__ import annotations

import json
import re
from typing import Any

import httpx

from backend.config import LLM_API_KEY, LLM_MODEL, LLM_PROVIDER


class LLMClient:
    """Lightweight LLM client with zero extra SDK dependencies."""

    def __init__(
        self,
        provider: str | None = None,
        api_key: str | None = None,
        model: str | None = None,
    ) -> None:
        self.provider = (provider or LLM_PROVIDER or "").strip().lower()
        self.api_key = (api_key or LLM_API_KEY or "").strip()
        self.model = (model or LLM_MODEL or "").strip()

    @property
    def is_configured(self) -> bool:
        return bool(self.provider and self.api_key)

    def complete(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.3,
        max_tokens: int = 2400,
    ) -> str | None:
        """Return text completion or None if unconfigured/failed."""
        if not self.is_configured:
            return None

        try:
            if self.provider == "gemini":
                return self._call_gemini(system_prompt, user_prompt, temperature, max_tokens)
            if self.provider in {"openai", "openrouter", "groq"}:
                return self._call_openai_compat(system_prompt, user_prompt, temperature, max_tokens)
        except Exception:
            return None
        return None

    def complete_json(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.2,
    ) -> dict[str, Any] | list[Any] | None:
        text = self.complete(system_prompt, user_prompt, temperature=temperature)
        if not text:
            return None
        cleaned = text.strip()
        fence_match = re.search(r"```(?:json)?\s*([\s\S]*?)```", cleaned)
        if fence_match:
            cleaned = fence_match.group(1).strip()
        try:
            return json.loads(cleaned)
        except json.JSONDecodeError:
            return None

    def _call_gemini(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float,
        max_tokens: int,
    ) -> str | None:
        model = self.model or "gemini-2.0-flash"
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{model}:generateContent?key={self.api_key}"
        )
        payload = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": {
                "temperature": temperature,
                "maxOutputTokens": max_tokens,
            },
        }
        with httpx.Client(timeout=45.0) as client:
            resp = client.post(url, json=payload)
            resp.raise_for_status()
            data = resp.json()
        candidates = data.get("candidates") or []
        if not candidates:
            return None
        parts = candidates[0].get("content", {}).get("parts", [])
        return "".join(p.get("text", "") for p in parts).strip() or None

    def _call_openai_compat(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float,
        max_tokens: int,
    ) -> str | None:
        endpoints = {
            "openai": ("https://api.openai.com/v1/chat/completions", "gpt-4o-mini"),
            "openrouter": ("https://openrouter.ai/api/v1/chat/completions", "openai/gpt-4o-mini"),
            "groq": ("https://api.groq.com/openai/v1/chat/completions", "llama-3.3-70b-versatile"),
        }
        url, default_model = endpoints[self.provider]
        model = self.model or default_model
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": model,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        with httpx.Client(timeout=45.0) as client:
            resp = client.post(url, headers=headers, json=payload)
            resp.raise_for_status()
            data = resp.json()
        choices = data.get("choices") or []
        if not choices:
            return None
        return (choices[0].get("message", {}).get("content") or "").strip() or None
