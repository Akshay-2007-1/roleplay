"""Authenticated SoCLaas calls. The API key stays on the server."""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass

import httpx


BASE_URL = "https://soclaas-api.comp.nus.edu.sg/v1"
DEFAULT_MODEL = "qwen3.8:27b"
EMBEDDING_MODEL = "bge-m3"
MODELS = ("deepseek-v4.1-flash", "x-glm-5.4", "glm-5.3-flash", "qwen3.8:27b",
          "qwen3.6:35b", "qwen4:35b", "gpt-oss-120b", "muse-glimmer-1.5")


class ProviderError(RuntimeError):
    def __init__(self, message, *, seconds=None, attempts=1, usage=None):
        super().__init__(message)
        self.seconds = seconds
        self.attempts = attempts
        self.usage = usage or {}


@dataclass(frozen=True)
class Reply:
    content: str
    usage: dict
    seconds: float
    attempts: int = 1


class Soclaas:
    def __init__(self, *, timeout: float = 120, retries: int = 2):
        self.key = os.environ.get("SOCLAAS_API_KEY", "")
        self.retries = retries
        self.client = httpx.Client(base_url=BASE_URL, timeout=httpx.Timeout(timeout, connect=12),
                                   headers={"Authorization": f"Bearer {self.key}"})

    def close(self):
        self.client.close()

    @property
    def configured(self):
        return bool(self.key)

    def _post(self, path, payload):
        if not self.configured:
            raise ProviderError("SOCLAAS_API_KEY is missing from the server environment")
        start = time.monotonic()
        for attempt in range(1, self.retries + 2):
            try:
                response = self.client.post(path, json=payload)
                if response.status_code >= 400:
                    # Expose the status, not arbitrary provider error bodies or credentials.
                    if response.status_code not in (408, 429, 500, 502, 503, 504):
                        raise ProviderError(f"SoCLaas rejected {path} (HTTP {response.status_code})", seconds=time.monotonic()-start, attempts=attempt)
                    raise httpx.HTTPStatusError("temporary provider error", request=response.request, response=response)
                return response.json(), time.monotonic() - start, attempt
            except (httpx.TransportError, httpx.HTTPStatusError, ValueError) as exc:
                if attempt > self.retries:
                    raise ProviderError(f"SoCLaas {path} unavailable after {attempt} attempts ({type(exc).__name__})", seconds=time.monotonic()-start, attempts=attempt) from None
                time.sleep(min(4, 0.7 * 2 ** (attempt - 1)))
        raise ProviderError("Provider request failed")

    def chat(self, messages, *, model=DEFAULT_MODEL, max_tokens=540, temperature=0.72):
        payload = {"model": model, "messages": messages, "temperature": temperature,
                   "max_tokens": max_tokens, "chat_template_kwargs": {"enable_thinking": False}}
        result, seconds, attempts = self._post("/chat/completions", payload)
        try:
            content = result["choices"][0]["message"]["content"]
            if not content or not isinstance(content, str):
                raise ValueError("empty visible content")
        except (KeyError, IndexError, TypeError, ValueError):
            raise ProviderError("Model produced no visible reply", seconds=seconds, attempts=attempts, usage=result.get("usage")) from None
        return Reply(content, result.get("usage") or {}, seconds, attempts)

    def embed(self, texts):
        if not texts:
            return [], 0.0, 0
        result, seconds, attempts = self._post("/embeddings", {"model": EMBEDDING_MODEL, "input": list(texts)})
        try:
            rows = sorted(result["data"], key=lambda row: row["index"])
            if len(rows) != len(texts) or [r["index"] for r in rows] != list(range(len(texts))):
                raise ValueError("embedding cardinality")
            return [row["embedding"] for row in rows], seconds, attempts
        except (KeyError, TypeError, ValueError):
            raise ProviderError("Unexpected embedding response", seconds=seconds, attempts=attempts) from None


def parse_reply(text: str) -> dict:
    """Accept only a structured single-character reply, with a modest repair for fenced JSON."""
    decoder = json.JSONDecoder()
    for pos, char in enumerate(text):
        if char != "{":
            continue
        try:
            value, _end = decoder.raw_decode(text[pos:])
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict) and any(key in value for key in ("dialogue", "action", "decision")):
            return value
    raise ProviderError("Model reply was not a valid character-response object")
