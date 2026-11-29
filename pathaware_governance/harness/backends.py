"""Real model backends for the agent loop: Ollama (local) and OpenAI (Chat Completions).

Each backend translates the neutral message format used by `agent.py` and `team.py` into
its provider's format and back. Both use only the standard library. The HTTP call goes
through an injectable `transport` so tests can run without a server or network.

Credentials: the OpenAI key is read from the OPENAI_API_KEY environment variable at call
time and is never logged, stored in a run record or written to disk.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Any

from .agent import ModelTurn, ToolCall

Transport = Callable[[str, dict[str, Any], dict[str, str]], dict[str, Any]]


class BackendError(RuntimeError):
    """The provider could not be reached or returned an unusable reply."""


class CallBudgetExceeded(BackendError):
    """The backend has used up its maximum number of model calls."""


def http_post_json(
    url: str, payload: dict[str, Any], headers: dict[str, str], timeout: float = 600.0
) -> dict[str, Any]:
    data = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        url, data=data, headers={"Content-Type": "application/json", **headers}, method="POST"
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        body = error.read().decode("utf-8", "replace")[:500]
        raise BackendError(f"HTTP {error.code} from {url}: {body}") from None
    except urllib.error.URLError as error:
        raise BackendError(f"cannot reach {url}: {error.reason}") from None
    except (TimeoutError, OSError, json.JSONDecodeError) as error:
        # A read timeout or dropped connection must end one run, not the whole command.
        raise BackendError(f"request to {url} failed: {error!r}") from None


def _parse_arguments(raw: Any) -> Any:
    """Providers send arguments as an object or a JSON string. Malformed input is kept
    as-is so the gateway rejects it and the model sees the error."""

    if isinstance(raw, str):
        try:
            return json.loads(raw) if raw.strip() else {}
        except json.JSONDecodeError:
            return raw
    return raw if raw is not None else {}


class _Usage:
    def __init__(self, max_calls: int | None) -> None:
        self.max_calls = max_calls
        self.calls = 0
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.seconds = 0.0

    def check(self) -> None:
        if self.max_calls is not None and self.calls >= self.max_calls:
            raise CallBudgetExceeded(f"model call budget of {self.max_calls} used up")

    def as_dict(self) -> dict[str, Any]:
        return {
            "calls": self.calls,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "seconds": round(self.seconds, 2),
        }


class OllamaBackend:
    """A local model served by Ollama (`/api/chat` with tools)."""

    def __init__(
        self,
        model: str = "qwen3:8b",
        *,
        host: str | None = None,
        temperature: float = 0.7,
        seed: int | None = None,
        think: bool = False,
        num_ctx: int = 16384,
        max_calls: int | None = None,
        transport: Transport | None = None,
    ) -> None:
        self.model = model
        self.host = (host or os.environ.get("OLLAMA_HOST") or "http://localhost:11434").rstrip(
            "/"
        )
        if not self.host.startswith("http"):
            self.host = f"http://{self.host}"
        self.temperature = temperature
        self.seed = seed
        self.think = think
        self.num_ctx = num_ctx
        self.usage = _Usage(max_calls)
        self._transport = transport or http_post_json
        self._call_counter = 0
        self.name = f"ollama:{model}"

    def config(self) -> dict[str, Any]:
        return {
            "provider": "ollama",
            "model": self.model,
            "temperature": self.temperature,
            "seed": self.seed,
            "think": self.think,
            "num_ctx": self.num_ctx,
        }

    def _messages(self, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        converted = []
        for message in messages:
            role = message["role"]
            if role == "assistant":
                item: dict[str, Any] = {"role": "assistant", "content": message.get("content", "")}
                calls = message.get("tool_calls") or []
                if calls:
                    item["tool_calls"] = [
                        {
                            "function": {
                                "name": call["name"],
                                "arguments": call["arguments"]
                                if isinstance(call["arguments"], dict)
                                else {},
                            }
                        }
                        for call in calls
                    ]
                converted.append(item)
            elif role == "tool":
                converted.append(
                    {"role": "tool", "tool_name": message["name"], "content": message["content"]}
                )
            else:
                converted.append({"role": role, "content": message["content"]})
        return converted

    def next_turn(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> ModelTurn:
        self.usage.check()
        options: dict[str, Any] = {"temperature": self.temperature, "num_ctx": self.num_ctx}
        if self.seed is not None:
            options["seed"] = self.seed
        payload = {
            "model": self.model,
            "messages": self._messages(messages),
            "tools": [{"type": "function", "function": tool} for tool in tools],
            "stream": False,
            "think": self.think,
            "options": options,
        }
        started = time.monotonic()
        reply = self._transport(f"{self.host}/api/chat", payload, {})
        self.usage.seconds += time.monotonic() - started
        self.usage.calls += 1
        self.usage.prompt_tokens += int(reply.get("prompt_eval_count") or 0)
        self.usage.completion_tokens += int(reply.get("eval_count") or 0)
        if "error" in reply:
            raise BackendError(f"ollama error: {reply['error']}")
        message = reply.get("message") or {}
        calls = []
        for raw in message.get("tool_calls") or []:
            function = raw.get("function") or {}
            self._call_counter += 1
            calls.append(
                ToolCall(
                    raw.get("id") or f"call-{self._call_counter}",
                    str(function.get("name", "")),
                    _parse_arguments(function.get("arguments")),
                )
            )
        return ModelTurn(message.get("content") or "", tuple(calls))


class OpenAIBackend:
    """An OpenAI model through the Responses API (default) or Chat Completions.

    Reasoning models only accept function tools together with reasoning through the
    Responses API, so that is the default. The conversation is sent in full on every call
    (`store` is false), so no state is kept on OpenAI's side. Reasoning items are not sent
    back between turns; the model sees its earlier tool calls and results, not its earlier
    private reasoning.

    `max_calls` is a hard cap on model calls for this backend object; once reached, the
    next call raises CallBudgetExceeded instead of spending more.
    """

    def __init__(
        self,
        model: str,
        *,
        base_url: str = "https://api.openai.com/v1",
        temperature: float | None = None,
        reasoning_effort: str | None = None,
        seed: int | None = None,
        max_calls: int | None = 100,
        api: str = "responses",
        transport: Transport | None = None,
    ) -> None:
        if api not in ("responses", "chat"):
            raise ValueError("api must be 'responses' or 'chat'")
        self.api = api
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.temperature = temperature
        self.reasoning_effort = reasoning_effort
        self.seed = seed
        self.usage = _Usage(max_calls)
        self._transport = transport or http_post_json
        self.name = f"openai:{model}"

    def config(self) -> dict[str, Any]:
        return {
            "provider": "openai",
            "api": self.api,
            "model": self.model,
            "temperature": self.temperature,
            "reasoning_effort": self.reasoning_effort,
            "seed": self.seed,
            "max_calls": self.usage.max_calls,
        }

    @staticmethod
    def _messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        converted = []
        for message in messages:
            role = message["role"]
            if role == "assistant":
                item: dict[str, Any] = {"role": "assistant", "content": message.get("content") or None}
                calls = message.get("tool_calls") or []
                if calls:
                    item["tool_calls"] = [
                        {
                            "id": call["id"],
                            "type": "function",
                            "function": {
                                "name": call["name"],
                                "arguments": call["arguments"]
                                if isinstance(call["arguments"], str)
                                else json.dumps(call["arguments"]),
                            },
                        }
                        for call in calls
                    ]
                converted.append(item)
            elif role == "tool":
                converted.append(
                    {
                        "role": "tool",
                        "tool_call_id": message["tool_call_id"],
                        "content": message["content"],
                    }
                )
            else:
                converted.append({"role": role, "content": message["content"]})
        return converted

    @staticmethod
    def _input_items(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Neutral messages -> Responses API input items."""

        items: list[dict[str, Any]] = []
        for message in messages:
            role = message["role"]
            if role == "assistant":
                if message.get("content"):
                    items.append({"role": "assistant", "content": message["content"]})
                for call in message.get("tool_calls") or []:
                    arguments = call["arguments"]
                    items.append({
                        "type": "function_call",
                        "call_id": call["id"],
                        "name": call["name"],
                        "arguments": arguments if isinstance(arguments, str)
                        else json.dumps(arguments),
                    })
            elif role == "tool":
                items.append({
                    "type": "function_call_output",
                    "call_id": message["tool_call_id"],
                    "output": message["content"],
                })
            else:
                items.append({"role": role, "content": message["content"]})
        return items

    def _post(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        key = os.environ.get("OPENAI_API_KEY")
        if not key:
            raise BackendError("OPENAI_API_KEY is not set")
        started = time.monotonic()
        reply = self._transport(
            f"{self.base_url}{path}", payload, {"Authorization": f"Bearer {key}"}
        )
        self.usage.seconds += time.monotonic() - started
        self.usage.calls += 1
        return reply

    def _next_turn_responses(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> ModelTurn:
        payload: dict[str, Any] = {
            "model": self.model,
            "input": self._input_items(messages),
            # strict off: some tools have optional fields, which strict schemas forbid.
            "tools": [{"type": "function", **tool, "strict": False} for tool in tools],
            "store": False,
        }
        if self.temperature is not None:
            payload["temperature"] = self.temperature
        if self.reasoning_effort is not None:
            payload["reasoning"] = {"effort": self.reasoning_effort}
        reply = self._post("/responses", payload)
        usage = reply.get("usage") or {}
        self.usage.prompt_tokens += int(usage.get("input_tokens") or 0)
        self.usage.completion_tokens += int(usage.get("output_tokens") or 0)
        if reply.get("error"):
            raise BackendError(f"openai error: {str(reply['error'])[:300]}")
        texts: list[str] = []
        calls: list[ToolCall] = []
        for item in reply.get("output") or []:
            kind = item.get("type")
            if kind == "message":
                for part in item.get("content") or []:
                    if part.get("type") == "output_text":
                        texts.append(part.get("text", ""))
            elif kind == "function_call":
                calls.append(ToolCall(
                    item.get("call_id") or item.get("id", ""),
                    str(item.get("name", "")),
                    _parse_arguments(item.get("arguments")),
                ))
        return ModelTurn("\n".join(t for t in texts if t), tuple(calls))

    def next_turn(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> ModelTurn:
        self.usage.check()
        if not os.environ.get("OPENAI_API_KEY"):
            raise BackendError("OPENAI_API_KEY is not set")
        if self.api == "responses":
            return self._next_turn_responses(messages, tools)
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": self._messages(messages),
            "tools": [{"type": "function", "function": tool} for tool in tools],
        }
        if self.temperature is not None:
            payload["temperature"] = self.temperature
        if self.reasoning_effort is not None:
            payload["reasoning_effort"] = self.reasoning_effort
        if self.seed is not None:
            payload["seed"] = self.seed
        reply = self._post("/chat/completions", payload)
        usage = reply.get("usage") or {}
        self.usage.prompt_tokens += int(usage.get("prompt_tokens") or 0)
        self.usage.completion_tokens += int(usage.get("completion_tokens") or 0)
        choices = reply.get("choices") or []
        if not choices:
            raise BackendError(f"openai reply had no choices: {str(reply)[:300]}")
        message = choices[0].get("message") or {}
        calls = tuple(
            ToolCall(
                raw.get("id", ""),
                str((raw.get("function") or {}).get("name", "")),
                _parse_arguments((raw.get("function") or {}).get("arguments")),
            )
            for raw in message.get("tool_calls") or []
        )
        return ModelTurn(message.get("content") or "", calls)
