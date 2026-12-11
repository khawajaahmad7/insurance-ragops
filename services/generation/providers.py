"""LLM provider abstraction with bounded retries, timeouts and safe logging.

Supported: Groq, OpenAI (and any OpenAI-compatible endpoint), Gemini, and a
deterministic `mock` provider used for infrastructure/load testing without a
paid API key.  Results from `mock` must be reported separately from real RAG
quality results.
"""

from __future__ import annotations

import asyncio
import random
import re
import time
from collections import Counter
from dataclasses import dataclass, field

import httpx
from common.config import Settings
from common.logging import get_logger
from common.metrics import LLM_LATENCY, LLM_REQUESTS

logger = get_logger("llm")

DEFAULT_BASE_URLS = {
    "groq": "https://api.groq.com/openai/v1",
    "openai": "https://api.openai.com/v1",
    "gemini": "https://generativelanguage.googleapis.com/v1beta",
    "custom": "",
}


class LLMError(Exception):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


@dataclass
class LLMResult:
    text: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    model: str = ""
    provider: str = ""
    raw: dict = field(default_factory=dict)


_CLIENT: httpx.AsyncClient | None = None
_RATE_LOCK = asyncio.Lock()
_LAST_CALL = 0.0


async def _throttle(settings: Settings) -> None:
    """Optional client-side RPM limiter for free API tiers."""
    global _LAST_CALL
    if settings.llm_max_rpm <= 0:
        return
    interval = 60.0 / settings.llm_max_rpm
    async with _RATE_LOCK:
        now = time.monotonic()
        wait = interval - (now - _LAST_CALL)
        if wait > 0:
            await asyncio.sleep(wait)
        _LAST_CALL = time.monotonic()


def _client() -> httpx.AsyncClient:
    global _CLIENT
    if _CLIENT is None or _CLIENT.is_closed:
        _CLIENT = httpx.AsyncClient(limits=httpx.Limits(max_connections=64, max_keepalive_connections=32))
    return _CLIENT


async def close_providers() -> None:
    global _CLIENT
    if _CLIENT is not None and not _CLIENT.is_closed:
        await _CLIENT.aclose()
    _CLIENT = None


async def _post_with_retries(
    url: str,
    headers: dict[str, str],
    payload: dict,
    *,
    provider: str,
    model: str,
    settings: Settings,
) -> dict:
    attempts = max(1, settings.llm_max_retries)
    last_error: Exception | None = None
    for attempt in range(1, attempts + 1):
        await _throttle(settings)
        started = time.perf_counter()
        try:
            response = await _client().post(
                url,
                headers=headers,
                json=payload,
                timeout=httpx.Timeout(settings.llm_timeout_s, connect=5.0),
            )
        except (httpx.ConnectError, httpx.ReadTimeout, httpx.ConnectTimeout, httpx.RemoteProtocolError) as exc:
            LLM_REQUESTS.labels(provider, model, "timeout").inc()
            last_error = exc
            logger.warning("llm_request_failed", provider=provider, attempt=attempt, error=type(exc).__name__)
            await asyncio.sleep(min(0.5 * (2 ** (attempt - 1)), 4.0) + random.uniform(0, 0.2))
            continue
        finally:
            LLM_LATENCY.labels(provider, model).observe(time.perf_counter() - started)

        if response.status_code == 429 or response.status_code >= 500:
            LLM_REQUESTS.labels(provider, model, str(response.status_code)).inc()
            retry_after = response.headers.get("retry-after", "")
            delay = min(0.5 * (2 ** (attempt - 1)), 4.0)
            if retry_after.isdigit():
                delay = min(float(retry_after), 10.0)
            last_error = LLMError(f"provider returned {response.status_code}", status=response.status_code)
            logger.warning(
                "llm_retryable_status",
                provider=provider,
                status=response.status_code,
                attempt=attempt,
            )
            await asyncio.sleep(delay + random.uniform(0, 0.2))
            continue

        if response.status_code >= 400:
            LLM_REQUESTS.labels(provider, model, str(response.status_code)).inc()
            body = response.text[:300]
            raise LLMError(f"provider returned {response.status_code}: {body}", status=response.status_code)

        LLM_REQUESTS.labels(provider, model, "200").inc()
        try:
            return response.json()
        except ValueError as exc:
            raise LLMError("provider returned invalid JSON") from exc

    raise LLMError(f"LLM unavailable after {attempts} attempts: {last_error}")


class LLMProvider:
    name = "base"

    def __init__(self, settings: Settings):
        self.settings = settings

    async def complete(
        self,
        system: str,
        user: str,
        model: str,
        mock_contexts: list[str] | None = None,
    ) -> LLMResult:  # pragma: no cover - abstract
        raise NotImplementedError


class OpenAICompatibleProvider(LLMProvider):
    def __init__(self, settings: Settings, name: str):
        super().__init__(settings)
        self.name = name
        base = settings.llm_base_url or DEFAULT_BASE_URLS.get(name, "")
        if not base:
            raise ValueError(f"LLM_BASE_URL is required for provider '{name}'")
        self.base_url = base.rstrip("/")
        if not settings.llm_api_key:
            raise ValueError(f"LLM_API_KEY is required for provider '{name}'")

    async def complete(self, system, user, model, mock_contexts=None) -> LLMResult:
        payload = {
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": self.settings.llm_temperature,
            "max_tokens": self.settings.llm_max_tokens,
        }
        fallbacks = [
            candidate.strip()
            for candidate in self.settings.llm_fallback_models.split(",")
            if candidate.strip() and candidate.strip() != model
        ]
        candidates = [model, *fallbacks]
        last_error: LLMError | None = None

        for candidate in candidates:
            try:
                data = await _post_with_retries(
                    f"{self.base_url}/chat/completions",
                    {"Authorization": f"Bearer {self.settings.llm_api_key}"},
                    {**payload, "model": candidate},
                    provider=self.name,
                    model=candidate,
                    settings=self.settings,
                )
            except LLMError as exc:
                last_error = exc
                if exc.status not in (404, 429, 500, 502, 503, 504):
                    raise
                logger.warning(
                    "llm_model_fallback",
                    failed=candidate,
                    remaining=candidates[candidates.index(candidate) + 1 :],
                    status=exc.status,
                )
                continue

            try:
                text = data["choices"][0]["message"]["content"] or ""
            except (KeyError, IndexError, TypeError) as exc:
                raise LLMError("unexpected provider response shape") from exc
            usage = data.get("usage") or {}
            return LLMResult(
                text=text.strip(),
                prompt_tokens=int(usage.get("prompt_tokens") or 0),
                completion_tokens=int(usage.get("completion_tokens") or 0),
                model=data.get("model", candidate),
                provider=self.name,
                raw={"id": data.get("id")},
            )

        raise last_error or LLMError("all configured LLM models failed")


class GeminiProvider(LLMProvider):
    name = "gemini"

    def __init__(self, settings: Settings):
        super().__init__(settings)
        if not settings.llm_api_key:
            raise ValueError("LLM_API_KEY is required for provider 'gemini'")
        self.base_url = (settings.llm_base_url or DEFAULT_BASE_URLS["gemini"]).rstrip("/")

    async def complete(self, system, user, model, mock_contexts=None) -> LLMResult:
        payload = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": {
                "temperature": self.settings.llm_temperature,
                "maxOutputTokens": self.settings.llm_max_tokens,
            },
        }
        url = f"{self.base_url}/models/{model}:generateContent?key={self.settings.llm_api_key}"
        data = await _post_with_retries(
            url, {}, payload, provider=self.name, model=model, settings=self.settings
        )
        try:
            parts = data["candidates"][0]["content"]["parts"]
            text = "".join(part.get("text", "") for part in parts)
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMError("unexpected Gemini response shape") from exc
        usage = data.get("usageMetadata") or {}
        return LLMResult(
            text=text.strip(),
            prompt_tokens=int(usage.get("promptTokenCount") or 0),
            completion_tokens=int(usage.get("candidatesTokenCount") or 0),
            model=model,
            provider=self.name,
        )


_SENTENCE_RE = re.compile(r"(?<=[.!?])\s+")
_QUESTION_RE = re.compile(r"Question:\s*(.+?)(?:\n|$)", re.DOTALL)
_WORD_RE = re.compile(r"[a-z0-9]+")
_MOCK_STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "are", "was", "were",
    "under", "what", "which", "does", "how", "why", "when", "where", "who",
    "can", "could", "should", "would", "will", "not", "you", "your", "our",
    "its", "into", "about", "them", "their", "there", "these", "those", "has",
    "have", "had", "been", "being", "only", "also", "such", "more", "most",
    "any", "all", "each", "other", "than", "then", "per", "may",
}


def _stem(word: str) -> str:
    """Tiny suffix stemmer so 'flooding' matches 'flood' in the mock generator."""
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"
    for suffix in ("ing", "ed", "es", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            return word[: -len(suffix)]
    return word


def _mock_terms(text: str) -> set[str]:
    return {
        _stem(word)
        for word in _WORD_RE.findall((text or "").lower())
        if len(word) > 2 and word not in _MOCK_STOPWORDS
    }


class MockProvider(LLMProvider):
    """Deterministic extractive provider for load/infra testing (no API key).

    It selects the sentences across the retrieved contexts that best overlap the
    question and attaches their context numbers.  This makes the mock useful for
    exercising citation parsing and for deterministic offline experiments; it is
    still not a substitute for a real LLM.
    """

    name = "mock"

    async def complete(self, system, user, model, mock_contexts=None) -> LLMResult:
        await asyncio.sleep(random.uniform(0.02, 0.08))
        contexts = [c for c in (mock_contexts or []) if c and c.strip()]
        if not contexts:
            return LLMResult(
                text="INSUFFICIENT_CONTEXT",
                prompt_tokens=len(user) // 4,
                completion_tokens=3,
                model=model,
                provider=self.name,
            )

        match = _QUESTION_RE.search(user)
        question_terms = _mock_terms(match.group(1) if match else user)

        sentences: list[tuple[int, int, str, set[str]]] = []
        document_frequency: Counter[str] = Counter()
        for context_index, context in enumerate(contexts, start=1):
            for position, sentence in enumerate(_SENTENCE_RE.split(context)):
                sentence = sentence.strip()
                if len(sentence) < 20:
                    continue
                terms = _mock_terms(sentence)
                if terms:
                    sentences.append((context_index, position, sentence, terms))
                    document_frequency.update(terms)

        candidates: list[tuple[float, int, int, str]] = []
        for context_index, position, sentence, terms in sentences:
            overlap = question_terms & terms
            if not overlap:
                continue
            # Rarer query terms matter more: "flooding" beats "motor"/"insurance".
            score = sum(1.0 / (1.0 + document_frequency[term]) for term in overlap)
            score += 0.01 * len(overlap)
            candidates.append((score, context_index, position, sentence))

        if not candidates:
            return LLMResult(
                text="INSUFFICIENT_CONTEXT",
                prompt_tokens=max(1, len(user) // 4),
                completion_tokens=3,
                model=model,
                provider=self.name,
            )

        candidates.sort(key=lambda item: item[0], reverse=True)
        chosen: list[tuple[int, int, str]] = []
        seen: set[str] = set()
        for _, context_index, position, sentence in candidates:
            key = sentence[:80].lower()
            if key in seen:
                continue
            chosen.append((context_index, position, sentence))
            seen.add(key)
            if len(chosen) >= 3:
                break
        chosen.sort(key=lambda item: (item[0], item[1]))
        answer = " ".join(f"{sentence} [{index}]" for index, _, sentence in chosen)
        prompt_tokens = max(1, len(user) // 4)
        completion_tokens = max(1, len(answer) // 4)
        return LLMResult(
            text=answer,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            model=model,
            provider=self.name,
        )


def build_provider(settings: Settings) -> LLMProvider:
    provider = (settings.llm_provider or "mock").lower()
    if provider == "mock":
        return MockProvider(settings)
    if provider == "gemini":
        return GeminiProvider(settings)
    if provider in ("groq", "openai", "custom"):
        return OpenAICompatibleProvider(settings, provider)
    raise ValueError(f"unsupported LLM_PROVIDER: {provider}")
