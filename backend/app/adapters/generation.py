"""Synchronous generation using the agreed temporary OpenAI-compatible API."""

from dataclasses import dataclass
from enum import Enum
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from collections.abc import Callable
from contextlib import contextmanager
from contextvars import ContextVar
from math import isfinite
from typing import Any
from urllib.parse import urlsplit

import httpx

from .config import generation_settings, required, settings


class GenerationErrorType(str, Enum):
    CONFIGURATION = "CONFIGURATION"
    CONNECTION = "CONNECTION"
    TIMEOUT = "TIMEOUT"
    HTTP = "HTTP"
    OUTPUT = "OUTPUT"
    CANCELLED = "CANCELLED"
    DEADLINE = "DEADLINE"
    BOTH_FAILED = "BOTH_FAILED"


class GenerationError(RuntimeError):
    def __init__(self, message, *, error_type=GenerationErrorType.OUTPUT, status_code=None, primary_error=None, fallback_error=None):
        super().__init__(message)
        self.error_type = error_type
        self.status_code = status_code
        self.primary_error = primary_error
        self.fallback_error = fallback_error

    @property
    def recoverable(self):
        return self.error_type in (GenerationErrorType.CONNECTION, GenerationErrorType.TIMEOUT) or (
            self.error_type == GenerationErrorType.HTTP and self.status_code is not None
            and (self.status_code == 429 or 500 <= self.status_code <= 599))


_execution_limits: ContextVar[tuple[float | None, Callable[[], bool] | None]] = ContextVar("generation_limits", default=(None, None))


@contextmanager
def generation_execution_limits(*, deadline=None, cancelled=None):
    previous_deadline, previous_cancelled = _execution_limits.get()
    if previous_deadline is not None:
        deadline = min(previous_deadline, deadline) if deadline is not None else previous_deadline
    check_cancelled = lambda: bool((previous_cancelled and previous_cancelled()) or (cancelled and cancelled()))
    token = _execution_limits.set((deadline, check_cancelled))
    try:
        yield
    finally:
        _execution_limits.reset(token)



@dataclass(frozen=True)
class GenerationResult:
    text: str
    tool_calls: list[dict[str, Any]]
    model_name: str | None = None


_model_records: ContextVar[list[str | None] | None] = ContextVar("generation_model_records", default=None)


@contextmanager
def capture_generation_models():
    """Isolate one execution's successful text calls, including to_thread calls.

    Nested executions (e.g. Single fallback) get a fresh record, never the
    failed Agent's history. Callers expose the last record only for an accepted answer.
    """
    records: list[str | None] = []
    token = _model_records.set(records)
    try:
        yield records
    finally:
        _model_records.reset(token)


def _generation_parameters(response_format, max_tokens, temperature) -> dict[str, Any]:
    if response_format is not None and not isinstance(response_format, dict):
        raise ValueError("response_format must be an object")
    if max_tokens is not None and (type(max_tokens) is not int or max_tokens <= 0):
        raise ValueError("max_tokens must be a positive integer")
    if temperature is not None and (isinstance(temperature, bool) or not isinstance(temperature, (int, float))
                                    or not isfinite(temperature) or not 0 <= temperature <= 2):
        raise ValueError("temperature must be finite and between 0 and 2")
    payload: dict[str, Any] = {}
    if response_format is not None:
        payload["response_format"] = response_format
    if max_tokens is not None:
        payload["max_tokens"] = max_tokens
    if temperature is not None:
        payload["temperature"] = temperature
    return payload


def _configured_parameters(config, response_format, max_tokens, temperature) -> dict[str, Any]:
    maximum = config.get("GENERATION_MAX_TOKENS", "").strip()
    temp = config.get("GENERATION_TEMPERATURE", "").strip()
    if max_tokens is None and maximum:
        max_tokens = int(maximum)
    if temperature is None and temp:
        temperature = float(temp)
    return _generation_parameters(response_format, max_tokens, temperature)


def _generate_once(messages: str | list[dict[str, Any]], tools: list[dict[str, Any]] | None = None, *,
             response_format: dict[str, Any] | None = None, max_tokens: int | None = None,
             temperature: float | None = None, provider_config: dict[str, str] | None = None) -> GenerationResult:
    """Return text and/or tool calls; executing tools is the caller's responsibility."""
    if isinstance(messages, str):
        if not messages.strip():
            raise ValueError("Question must not be blank")
        messages = [{"role": "user", "content": messages}]
    if not isinstance(messages, list) or not messages or any(not isinstance(m, dict) or not isinstance(m.get("role"), str) for m in messages):
        raise ValueError("messages must be a non-empty list of chat messages")
    if tools is not None and (not isinstance(tools, list) or any(not isinstance(tool, dict) for tool in tools)):
        raise ValueError("tools must be a list of tool definitions")
    _generation_parameters(response_format, max_tokens, temperature)
    try:
        config = generation_settings(settings() if provider_config is None else provider_config)
        parameters = _configured_parameters(config, response_format, max_tokens, temperature)
        model = required(config, "GENERATION_MODEL")
        base = required(config, "GENERATION_BASE_URL").rstrip("/")
        parsed = urlsplit(base)
        _ = parsed.port  # Validate malformed or out-of-range ports before sending a request.
        if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError("GENERATION_BASE_URL must be an HTTP(S) API root without credentials or query")
        timeout = float(config.get("GENERATION_TIMEOUT_SECONDS", "60"))
        if not isfinite(timeout) or timeout <= 0:
            raise ValueError("GENERATION_TIMEOUT_SECONDS must be positive and finite")
    except ValueError:
        raise GenerationError("Invalid generation configuration", error_type=GenerationErrorType.CONFIGURATION) from None
    payload: dict[str, Any] = {"model": model, "messages": messages}
    if tools is not None:
        payload["tools"] = tools
    payload.update(parameters)
    headers = {}
    key = config.get("GENERATION_API_KEY", "").strip()
    if key:
        headers["Authorization"] = f"Bearer {key}"
    try:
        with httpx.Client(timeout=httpx.Timeout(timeout, connect=min(timeout, 10)), follow_redirects=False) as client:
            response = client.post(f"{base}/chat/completions", json=payload, headers=headers)
            response.raise_for_status()
            data = response.json()
    except httpx.TimeoutException:
        raise GenerationError("Generation request timed out", error_type=GenerationErrorType.TIMEOUT) from None
    except httpx.HTTPStatusError as exc:
        raise GenerationError(f"Generation service returned HTTP {exc.response.status_code}", error_type=GenerationErrorType.HTTP, status_code=exc.response.status_code) from None
    except httpx.RequestError:
        raise GenerationError("Generation connection failed", error_type=GenerationErrorType.CONNECTION) from None
    except (ValueError, TypeError):
        raise GenerationError("Generation service returned invalid JSON, or request is not JSON serializable") from None
    try:
        message = data["choices"][0]["message"]
        text = message.get("content")
        text = "" if text is None else text
        calls = message.get("tool_calls")
        calls = [] if calls is None else calls
        if not isinstance(text, str) or not isinstance(calls, list):
            raise ValueError
        for call in calls:
            if not isinstance(call, dict) or not isinstance(call.get("id"), str) or not call["id"] or call.get("type") != "function":
                raise ValueError
            function = call.get("function")
            if not isinstance(function, dict) or not isinstance(function.get("name"), str) or not function["name"] or not isinstance(function.get("arguments"), str):
                raise ValueError
        if not text.strip() and not calls:
            raise ValueError
        returned_model = data.get("model")
        model_name = returned_model.strip() if isinstance(returned_model, str) and returned_model.strip() else model
        return GenerationResult(text=text, tool_calls=calls, model_name=model_name)
    except (KeyError, IndexError, TypeError, ValueError, AttributeError):
        raise GenerationError("Generation service returned no valid text or tool calls") from None


def _bounded_generation(function, deadline, cancelled):
    """Discard late results; running synchronous HTTP may outlive this waiter."""
    executor = ThreadPoolExecutor(max_workers=1)
    future = executor.submit(function)
    try:
        while True:
            if cancelled is not None and cancelled():
                raise GenerationError("Generation cancelled", error_type=GenerationErrorType.CANCELLED)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise GenerationError("Generation deadline exhausted", error_type=GenerationErrorType.DEADLINE)
            try:
                result = future.result(timeout=min(remaining, 0.05))
            except FutureTimeout:
                continue
            if cancelled is not None and cancelled():
                raise GenerationError("Generation cancelled", error_type=GenerationErrorType.CANCELLED)
            if time.monotonic() >= deadline:
                raise GenerationError("Generation deadline exhausted", error_type=GenerationErrorType.DEADLINE)
            return result
    finally:
        executor.shutdown(wait=False, cancel_futures=True)


def generate(messages: str | list[dict[str, Any]], tools: list[dict[str, Any]] | None = None, *,
             response_format: dict[str, Any] | None = None, max_tokens: int | None = None,
             temperature: float | None = None, provider_config: dict[str, str] | None = None) -> GenerationResult:
    raw = settings() if provider_config is None else dict(provider_config)
    enabled = raw.get("GENERATION_FALLBACK_ENABLED", "false").strip().lower()
    if enabled not in ("true", "false"):
        raise GenerationError("Invalid fallback switch", error_type=GenerationErrorType.CONFIGURATION)
    try:
        primary = generation_settings(raw)
        total = float(raw.get("GENERATION_TOTAL_TIMEOUT_SECONDS", primary.get("GENERATION_TIMEOUT_SECONDS", "60")))
        if not isfinite(total) or total <= 0:
            raise ValueError
    except ValueError as exc:
        raise GenerationError(str(exc), error_type=GenerationErrorType.CONFIGURATION) from None
    outer_deadline, cancelled = _execution_limits.get()
    deadline = min(time.monotonic() + total, outer_deadline) if outer_deadline is not None else time.monotonic() + total

    def attempt(provider):
        if cancelled is not None and cancelled():
            raise GenerationError("Generation cancelled", error_type=GenerationErrorType.CANCELLED)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise GenerationError("Generation deadline exhausted", error_type=GenerationErrorType.DEADLINE)
        provider = dict(provider)
        provider["GENERATION_PROFILE"] = "legacy"
        try:
            provider["GENERATION_TIMEOUT_SECONDS"] = str(min(float(provider.get("GENERATION_TIMEOUT_SECONDS", "60")), remaining))
        except ValueError:
            raise GenerationError("Invalid provider timeout", error_type=GenerationErrorType.CONFIGURATION) from None
        return _bounded_generation(lambda: _generate_once(messages, tools, response_format=response_format,
                                   max_tokens=max_tokens, temperature=temperature, provider_config=provider),
                                   deadline, cancelled)
    try:
        return attempt(primary)
    except GenerationError as first:
        if enabled != "true" or not first.recoverable:
            raise
        fallback = {"GENERATION_PROFILE": "legacy"}
        for suffix in ("MODEL", "BASE_URL", "API_KEY", "TIMEOUT_SECONDS"):
            fallback["GENERATION_" + suffix] = raw.get("GENERATION_FALLBACK_" + suffix, "")
        fallback["GENERATION_TIMEOUT_SECONDS"] = fallback["GENERATION_TIMEOUT_SECONDS"] or "60"
        if not fallback["GENERATION_MODEL"] or not fallback["GENERATION_BASE_URL"]:
            raise GenerationError("Missing fallback provider configuration", error_type=GenerationErrorType.CONFIGURATION) from first
        for suffix in ("MAX_TOKENS", "TEMPERATURE"):
            if "GENERATION_" + suffix in primary:
                fallback["GENERATION_" + suffix] = primary["GENERATION_" + suffix]
        try:
            return attempt(fallback)
        except GenerationError as second:
            if second.error_type in (GenerationErrorType.CANCELLED, GenerationErrorType.DEADLINE):
                raise
            raise GenerationError("Both generation providers failed", error_type=GenerationErrorType.BOTH_FAILED,
                                  primary_error=first, fallback_error=second) from second


def generate_text(messages: str | list[dict[str, Any]], tools: list[dict[str, Any]] | None = None, *,
                  response_format: dict[str, Any] | None = None, max_tokens: int | None = None,
                  temperature: float | None = None, provider_config: dict[str, str] | None = None) -> str:
    """Return non-empty text; use generate() when tool-only output is possible."""
    options: dict[str, Any] = {}
    for key, value in (("response_format", response_format), ("max_tokens", max_tokens),
                       ("temperature", temperature), ("provider_config", provider_config)):
        if value is not None:
            options[key] = value
    result = generate(messages, tools, **options)
    if not result.text.strip():
        raise GenerationError("Model returned tool calls only; use generate() to access tool_calls")
    records = _model_records.get()
    if records is not None:
        records.append(result.model_name)
    return result.text
