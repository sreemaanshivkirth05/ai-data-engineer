"""Google Gemini adapter.

Gemini has a free tier that needs no card, which makes it the default for
running this project without a bill. Data leaves the machine, so anyone who
needs that not to happen should use the Ollama client instead.
"""
import os

import requests

from .base import LLMClient

ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

SYSTEM_INSTRUCTION = (
    "You are a senior data engineer, data analyst, analytics engineer, "
    "and data architect. Produce structured, practical, production-grade "
    "outputs. Be concise, clear, and implementation-oriented."
)


class GeminiClient(LLMClient):
    def __init__(self, model=None):
        self.api_key = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
        if not self.api_key:
            raise ValueError(
                "GEMINI_API_KEY is not set. Create a free key at aistudio.google.com "
                "and put it in your .env file."
            )
        self.model = model or os.getenv("GEMINI_MODEL", "gemini-2.0-flash")

    def generate(self, prompt: str, max_tokens: int = 4096) -> str:
        response = requests.post(
            ENDPOINT.format(model=self.model),
            headers={"x-goog-api-key": self.api_key,
                     "Content-Type": "application/json"},
            json={
                "system_instruction": {"parts": [{"text": SYSTEM_INSTRUCTION}]},
                "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                "generationConfig": {"temperature": 0.3, "maxOutputTokens": max_tokens},
            },
            timeout=(5, 90),
        )
        if response.status_code == 429:
            raise RuntimeError(
                "Gemini rate limit reached. The free tier allows a limited number of "
                "requests per minute; wait a moment and try again."
            )
        if response.status_code == 401:
            raise RuntimeError(
                "Gemini rejected the API key. Check GEMINI_API_KEY in your .env file."
            )
        if response.status_code == 403:
            # A 403 here is usually the key, but a corporate proxy or an
            # egress policy refusing the host looks identical from inside.
            # Saying only "bad key" sends people to check the one thing that
            # is already right.
            raise RuntimeError(
                "Gemini refused the request (403). That is usually a wrong or "
                "restricted API key — but a proxy or firewall blocking "
                "generativelanguage.googleapis.com looks the same from here, "
                "so check both."
            )
        response.raise_for_status()
        return _extract_text(response.json())


def _extract_text(payload: dict) -> str:
    """Pull the answer out, and name the reason when there isn't one.

    A blocked or truncated response still returns HTTP 200 with no text, so
    reporting "empty response" would hide why it was empty.
    """
    blocked = (payload.get("promptFeedback") or {}).get("blockReason")
    if blocked:
        raise RuntimeError(f"Gemini declined to answer this prompt ({blocked}).")

    candidates = payload.get("candidates") or []
    if not candidates:
        raise RuntimeError("Gemini returned no answer.")

    candidate = candidates[0]
    parts = (candidate.get("content") or {}).get("parts") or []
    text = "".join(part.get("text", "") for part in parts).strip()
    if text:
        return text

    reason = candidate.get("finishReason", "unknown")
    if reason == "MAX_TOKENS":
        raise RuntimeError(
            "Gemini hit the output limit before producing any text. "
            "Raise GEMINI_MODEL's token budget or shorten the input."
        )
    raise RuntimeError(f"Gemini returned no text (finish reason: {reason}).")
