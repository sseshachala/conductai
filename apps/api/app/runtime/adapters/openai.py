"""
OpenAI LLMClient adapter.

Handles:
- Tool use normalization (tool_calls -> LLMToolUseBlock)
- stop_reason normalization (stop/tool_calls/length -> end_turn/tool_use/max_tokens)
- Per-model cost computation from pricing table
- Conversation history formatting for assistant/tool turns
"""
from __future__ import annotations

import json
from typing import Any

from typing import Callable

from app.runtime.llm_client import (
    LLMProviderHTTPError, LLMResponse, LLMTextBlock, LLMToolUseBlock, LLMUsage,
    post_with_retry, raise_if_guard_proxy_blocked,
)
from app.runtime.pricing import get_model_rates


def _openai_cost(model: str, usage: LLMUsage, pricing_snapshot: dict[str, Any] | None = None) -> float:
    rates, _ = get_model_rates("openai", model, pricing_snapshot)
    return round((
        usage.input_tokens    * rates["input"]
        + usage.output_tokens * rates["output"]
    ) / 1_000_000, 6)


class OpenAIClient:
    def __init__(self, api_key: str, pricing_snapshot: dict[str, Any] | None = None, base_url: str | None = None, default_headers: dict | None = None) -> None:
        self._api_key = api_key
        self._default_headers = default_headers or {}
        self._pricing_snapshot = pricing_snapshot
        self._base_url = base_url
        # Subclasses (e.g. TogetherClient) may override to identify themselves
        # in retry/upstream events without duplicating the whole adapter.
        self._provider = "openai"

    def _chat_url(self) -> str:
        base = (self._base_url or "https://api.openai.com").rstrip("/")
        return f"{base}/chat/completions" if base.endswith("/v1") else f"{base}/v1/chat/completions"

    def _response_error(self, status: int, body: str) -> Exception:
        provider = "OpenAI" if self._provider == "openai" else self._provider.title()
        if body.lstrip().lower().startswith(("<!doctype html", "<html")):
            return LLMProviderHTTPError(
                f"{provider} {status}: The model endpoint returned an HTML page instead of an API response. "
                "Check the provider endpoint configuration.",
                provider=self._provider, status=status,
            )
        return LLMProviderHTTPError(
            f"{provider} {status}: {body[:500]}", provider=self._provider, status=status,
        )

    def create(
        self,
        *,
        model: str,
        messages: list[dict],
        system: str,
        tools: list[dict] | None = None,
        tool_choice: dict | None = None,
        max_tokens: int = 4096,
        cache_system: bool = True,
        cache_tools: bool = True,
        idempotency_key: str | None = None,
        on_retry: Callable[[dict[str, Any]], None] | None = None,
        outer_attempt: int = 1,
    ) -> LLMResponse:
        # OpenAI Chat Completions expects the system prompt as a system message.
        # cache_system + cache_tools are Anthropic-specific; OpenAI's prompt
        # cache is automatic on identical prefixes (no markers needed).
        _ = cache_system, cache_tools

        oai_messages = [{"role": "system", "content": system}, *messages]
        payload: dict[str, Any] = {
            "model": model,
            "messages": oai_messages,
            "max_tokens": max_tokens,
        }

        if tools:
            payload["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": t["name"],
                        "description": t.get("description", ""),
                        "parameters": t.get("input_schema", {"type": "object", "properties": {}}),
                    },
                }
                for t in tools
            ]

        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
            **self._default_headers,
        }
        # OpenAI documents Idempotency-Key as GA — safe to include when caller
        # supplies a stable key. Retries below reuse the same key so OpenAI
        # deduplicates a request that was intercepted mid-flight.
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key

        # Cap internal retries at 1 when called under an outer retry (e.g. a
        # future dag_runner block-level retry) to avoid 3×3 = 9 silent attempts.
        _max_attempts = 1 if outer_attempt > 1 else 3
        r = post_with_retry(
            url=self._chat_url(),
            headers=headers,
            json_body=payload,
            provider=self._provider,
            max_attempts=_max_attempts,
            on_retry=on_retry,
        )
        # Conduct proxy structured policy/config blocks: turn JSON error into
        # a typed exception dag_runner classifies through the Guard UX path.
        raise_if_guard_proxy_blocked(provider=self._provider, response=r)
        if r.status_code >= 400:
            raise self._response_error(r.status_code, r.text)
        raw = r.json()

        choice = ((raw.get("choices") or [{}])[0])
        message = choice.get("message") or {}
        finish_reason = choice.get("finish_reason") or "stop"

        content: list[LLMTextBlock | LLMToolUseBlock] = []
        text = message.get("content") or message.get("reasoning_content") or ""
        if isinstance(text, str) and text.strip():
            content.append(LLMTextBlock(text=text))

        for tc in message.get("tool_calls") or []:
            fn = tc.get("function") or {}
            raw_args = fn.get("arguments") or "{}"
            try:
                parsed_args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
            except Exception:
                parsed_args = {}
            content.append(LLMToolUseBlock(
                id=tc.get("id", ""),
                name=fn.get("name", ""),
                input=parsed_args if isinstance(parsed_args, dict) else {},
            ))

        u = raw.get("usage") or {}
        usage = LLMUsage(
            input_tokens=int(u.get("prompt_tokens", 0) or 0),
            output_tokens=int(u.get("completion_tokens", 0) or 0),
            cache_read_tokens=0,
            cache_write_tokens=0,
        )

        stop_reason_map = {
            "tool_calls": "tool_use",
            "length": "max_tokens",
            "stop": "end_turn",
        }
        stop_reason = stop_reason_map.get(finish_reason, "end_turn")

        return LLMResponse(
            content=content,
            stop_reason=stop_reason,
            usage=usage,
            cost_usd=_openai_cost(model, usage, self._pricing_snapshot),
            _raw_content=message,
        )


    def stream(
        self,
        *,
        model: str,
        messages: list[dict],
        system: str,
        max_tokens: int = 4096,
    ) -> Iterator[str]:
        """Streaming create — yields text deltas from OpenAI's SSE stream.

        No retry loop (matches Anthropic.stream — streaming is fire-and-forget;
        on failure, the caller surfaces the exception). No tools.

        Works for every OpenAI-compatible upstream (openai, perplexity,
        together, groq, any /v1/chat/completions endpoint that speaks SSE)."""
        import httpx as _httpx

        oai_messages = [{"role": "system", "content": system}, *messages]
        # #2209 Session 6E — opt into the terminal usage frame so accounting
        # shadow writer can record actual token counts. Without this flag
        # OpenAI SSE never emits usage; receipts land as UNAVAILABLE.
        payload = {
            "model": model,
            "messages": oai_messages,
            "max_tokens": max_tokens,
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        # Reset per-call scratch. Populated when we see the terminal
        # usage chunk; callers read via ``client.last_usage`` after
        # iteration completes. ``last_usage_final`` distinguishes "saw
        # the terminal usage frame" from "captured partial usage on the
        # way" — reviewer #1 (#2221 review at 42d89898) called out that
        # synthesizing JSON from partial usage lets the normalizer mark
        # the receipt COMPLETE even though the stream never emitted a
        # terminal frame.
        self.last_usage = None
        self.last_usage_final = False
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
            **self._default_headers,
        }
        url = self._chat_url()

        with _httpx.stream("POST", url, headers=headers, json=payload, timeout=_httpx.Timeout(600.0)) as resp:
            if resp.status_code >= 400:
                # Body isn't streamed yet on error — read it eagerly.
                body = b""
                for _chunk in resp.iter_bytes():
                    body += _chunk
                raise self._response_error(resp.status_code, body[:500].decode(errors='replace'))
            for line in resp.iter_lines():
                if not line or not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    return
                try:
                    obj = json.loads(data)
                except json.JSONDecodeError:
                    continue
                # Terminal usage frame — arrives after the last delta when
                # ``stream_options.include_usage=True``. Has no ``choices``
                # entries; just ``usage``. Stash for the caller and mark
                # the frame as final so the Lens hook can tell partial
                # from complete stream state.
                usage = obj.get("usage")
                if isinstance(usage, dict):
                    self.last_usage = dict(usage)
                    self.last_usage_final = True
                choices = obj.get("choices") or []
                if not choices:
                    continue
                delta = (choices[0].get("delta") or {}).get("content")
                if delta:
                    yield delta

    def make_assistant_turn(self, response: LLMResponse) -> list[dict]:
        # OpenAI expects assistant text and tool_calls on the assistant message.
        msg = response._raw_content or {}
        out: dict[str, Any] = {"role": "assistant", "content": msg.get("content") or ""}
        if msg.get("tool_calls"):
            out["tool_calls"] = msg["tool_calls"]
        return [out]

    def make_tool_results_turn(self, results: list[tuple[str, str]]) -> list[dict]:
        # OpenAI sends one role=tool message per tool result.
        return [
            {"role": "tool", "tool_call_id": tid, "content": content}
            for tid, content in results
        ]
