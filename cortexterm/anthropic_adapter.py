from __future__ import annotations

import json
import random
import time
import urllib.error
import urllib.request
from typing import Any

from cortexterm.config import get_env
from cortexterm.prompt import user_prompt_text
from cortexterm.types import AgentStep, StepDiagnostics

DEFAULT_MAX_RETRIES = 4
BASE_RETRY_DELAY_MS = 500
MAX_RETRY_DELAY_MS = 8000


def _sleep(milliseconds: int) -> None:
    time.sleep(max(0, milliseconds) / 1000)


def _get_retry_limit() -> int:
    try:
        value = int(float(get_env("CORTEXTERM_MAX_RETRIES") or DEFAULT_MAX_RETRIES))
    except ValueError:
        value = DEFAULT_MAX_RETRIES
    return max(0, value)


def _get_request_timeout_seconds(runtime: dict[str, Any]) -> float:
    raw_value = (
        get_env("CORTEXTERM_REQUEST_TIMEOUT_SECONDS")
        or runtime.get("requestTimeoutSeconds")
        or 60
    )
    try:
        timeout = float(raw_value)
    except (TypeError, ValueError):
        timeout = 60.0
    return max(1.0, timeout)


def _should_retry_status(status: int) -> bool:
    return status == 429 or 500 <= status < 600


def _parse_retry_after_ms(retry_after: str | None) -> int | None:
    if not retry_after:
        return None
    # Try numeric seconds first
    try:
        seconds = float(retry_after)
        if seconds >= 0:
            return int(seconds * 1000)
    except ValueError:
        pass
    # Try HTTP-date format: "Thu, 01 Dec 2025 16:00:00 GMT"
    try:
        from email.utils import parsedate_to_datetime
        target = parsedate_to_datetime(retry_after)
        import datetime
        delta_ms = int((target.timestamp() - time.time()) * 1000)
        return max(0, delta_ms)
    except (ValueError, TypeError):
        pass
    return None


def _get_retry_delay_ms(attempt: int, retry_after_ms: int | None) -> int:
    if retry_after_ms is not None:
        return retry_after_ms
    base = min(BASE_RETRY_DELAY_MS * (2 ** max(0, attempt - 1)), MAX_RETRY_DELAY_MS)
    jitter = random.random() * 0.25 * base
    return int(base + jitter)


def _read_json_body(response) -> Any:
    text = response.read().decode("utf-8")
    if not text.strip():
        return {}
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return {"error": {"message": text.strip()}}


def _extract_error_message(data: Any, status: int) -> str:
    if isinstance(data, dict):
        error = data.get("error")
        if isinstance(error, dict) and isinstance(error.get("message"), str):
            return error["message"]
    return f"Model request failed: {status}"


def _parse_assistant_text(content: str) -> tuple[str, str | None]:
    trimmed = content.strip()
    if not trimmed:
        return "", None
    markers = [
        ("<final>", "final", "</final>"),
        ("[FINAL]", "final", None),
        ("<progress>", "progress", "</progress>"),
        ("[PROGRESS]", "progress", None),
    ]
    for prefix, kind, closing_tag in markers:
        if trimmed.startswith(prefix):
            raw = trimmed[len(prefix) :].strip()
            if closing_tag:
                raw = raw.replace(closing_tag, "").strip()
            return raw, kind
    return trimmed, None


def _to_text_block(text: str) -> dict[str, str]:
    return {"type": "text", "text": text}


def _to_assistant_text(message: dict[str, Any]) -> str:
    if message["role"] == "assistant_progress":
        return f"<progress>\n{message['content']}\n</progress>"
    return message["content"]


def _push_anthropic_message(messages: list[dict[str, Any]], role: str, block: dict[str, Any]) -> None:
    if messages and messages[-1]["role"] == role:
        messages[-1]["content"].append(block)
    else:
        messages.append({"role": role, "content": [block]})


def _to_compaction_summary_text(message: dict[str, Any]) -> str:
    return (
        "The conversation history before this point was compacted into the "
        "following summary:\n\n<summary>\n"
        f"{message['content']}\n"
        "</summary>"
    )


def _to_anthropic_messages(messages: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]]]:
    system = "\n\n".join(
        message["content"]
        for message in messages
        if message["role"] == "system" and not message.get("isCompactionSummary")
    )
    converted: list[dict[str, Any]] = []
    for message in messages:
        role = message["role"]
        # A compaction summary replaces prior conversational turns.  It must be
        # represented as a user turn rather than a top-level system prompt so a
        # retained mid-turn suffix may legally begin with an assistant message.
        # Checking the marker before the role also keeps older saved sessions,
        # where summaries were stored with role="system", compatible.
        if message.get("isCompactionSummary"):
            _push_anthropic_message(
                converted,
                "user",
                _to_text_block(_to_compaction_summary_text(message)),
            )
            continue
        if role == "system":
            continue
        if role == "user":
            _push_anthropic_message(converted, "user", _to_text_block(user_prompt_text(message)))
            continue
        if role in {"assistant", "assistant_progress"}:
            _push_anthropic_message(converted, "assistant", _to_text_block(_to_assistant_text(message)))
            continue
        if role == "assistant_tool_call":
            for thinking_block in message.get("thinkingBlocks", []):
                if isinstance(thinking_block, dict):
                    _push_anthropic_message(converted, "assistant", dict(thinking_block))
            _push_anthropic_message(
                converted,
                "assistant",
                {"type": "tool_use", "id": message["toolUseId"], "name": message["toolName"], "input": message["input"]},
            )
            continue
        _push_anthropic_message(
            converted,
            "user",
            {
                "type": "tool_result",
                "tool_use_id": message["toolUseId"],
                "content": message["content"],
                "is_error": message["isError"],
            },
        )
    return system, converted


class AnthropicModelAdapter:
    def __init__(self, runtime: dict[str, Any], tools) -> None:
        self.runtime = runtime
        self.tools = tools

    def _request(self, request_body: dict[str, Any]) -> dict[str, Any]:
        request = urllib.request.Request(
            url=self.runtime["baseUrl"].rstrip("/") + "/v1/messages",
            data=json.dumps(request_body).encode("utf-8"),
            headers={
                "content-type": "application/json",
                "anthropic-version": "2023-06-01",
                **(
                    {"x-api-key": self.runtime["apiKey"]}
                    if self.runtime.get("apiKey")
                    else {"Authorization": f"Bearer {self.runtime['authToken']}"}
                ),
            },
            method="POST",
        )

        max_retries = _get_retry_limit()
        request_timeout = _get_request_timeout_seconds(self.runtime)
        response = None
        for attempt in range(max_retries + 1):
            try:
                response = urllib.request.urlopen(request, timeout=request_timeout)  # noqa: S310
                break
            except urllib.error.HTTPError as error:
                response = error
                if not _should_retry_status(error.code) or attempt >= max_retries:
                    break
                _sleep(_get_retry_delay_ms(attempt + 1, _parse_retry_after_ms(error.headers.get("retry-after"))))
            except urllib.error.URLError:
                if attempt >= max_retries:
                    raise
                _sleep(_get_retry_delay_ms(attempt + 1, None))

        if response is None:
            raise RuntimeError("Model request failed before receiving a response")

        data = _read_json_body(response)
        status = getattr(response, "status", getattr(response, "code", 200))
        if status >= 400:
            raise RuntimeError(_extract_error_message(data, status))
        return data if isinstance(data, dict) else {}

    def summarize(self, prompt: str, *, max_tokens: int) -> str:
        """Run a standalone summary request without exposing agent tools."""
        configured_max = self.runtime.get("maxOutputTokens")
        if isinstance(configured_max, int) and configured_max > 0:
            max_tokens = min(max_tokens, configured_max)
        data = self._request(
            {
                "model": self.runtime["model"],
                "system": (
                    "You create context checkpoint summaries for another coding agent. "
                    "Follow the requested format, preserve concrete facts, and do not continue the task."
                ),
                "messages": [{"role": "user", "content": [_to_text_block(prompt)]}],
                "max_tokens": max(1, max_tokens),
            }
        )
        text_parts: list[str] = []
        for block in data.get("content", []):
            block_type = block.get("type")
            if block_type == "tool_use":
                raise RuntimeError("Compaction summary attempted to call a tool")
            if block_type == "text" and isinstance(block.get("text"), str):
                text_parts.append(block["text"])
        summary = "\n".join(text_parts).strip()
        if not summary:
            raise RuntimeError("Compaction summary was empty")
        return summary

    def next(self, messages: list[dict[str, Any]]) -> AgentStep:
        system_message, converted_messages = _to_anthropic_messages(messages)
        request_body = {
            "model": self.runtime["model"],
            "system": system_message,
            "messages": converted_messages,
            "tools": [
                {
                    "name": tool.name,
                    "description": tool.description,
                    "input_schema": tool.input_schema,
                }
                for tool in self.tools.list()
            ],
        }
        if self.runtime.get("maxOutputTokens") is not None:
            request_body["max_tokens"] = self.runtime["maxOutputTokens"]

        data = self._request(request_body)

        tool_calls: list[dict[str, Any]] = []
        text_parts: list[str] = []
        thinking_blocks: list[dict[str, Any]] = []
        block_types: list[str] = []
        ignored_block_types: list[str] = []

        for block in data.get("content", []) if isinstance(data, dict) else []:
            block_type = block.get("type")
            block_types.append(block_type)
            if block_type == "text" and isinstance(block.get("text"), str):
                text_parts.append(block["text"])
            elif block_type == "tool_use" and isinstance(block.get("id"), str) and isinstance(block.get("name"), str):
                tool_calls.append({"id": block["id"], "toolName": block["name"], "input": block.get("input")})
            elif block_type in {"thinking", "redacted_thinking"}:
                thinking_blocks.append(dict(block))
                ignored_block_types.append(str(block_type))
            else:
                ignored_block_types.append(str(block_type))

        parsed_text, kind = _parse_assistant_text("\n".join(text_parts).strip())
        diagnostics = StepDiagnostics(
            stopReason=data.get("stop_reason") if isinstance(data, dict) else None,
            blockTypes=block_types,
            ignoredBlockTypes=ignored_block_types,
        )

        if tool_calls:
            return AgentStep(
                type="tool_calls",
                calls=tool_calls,
                thinkingBlocks=thinking_blocks,
                content=parsed_text,
                contentKind="progress" if kind == "progress" else None,
                diagnostics=diagnostics,
            )
        return AgentStep(type="assistant", content=parsed_text, thinkingBlocks=thinking_blocks, kind=kind, diagnostics=diagnostics)
