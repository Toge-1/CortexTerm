from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal, Protocol, TypedDict


class ChatMessage(TypedDict, total=False):
    role: Literal[
        "system",
        "user",
        "assistant",
        "assistant_progress",
        "assistant_tool_call",
        "tool_result",
    ]
    content: str
    sentAt: str  # ISO 8601 submission time of a user message, including its UTC offset.
    toolUseId: str
    toolName: str
    input: Any
    isError: bool
    thinkingBlocks: list[dict[str, Any]]
    isCompactionSummary: bool
    # Transient runtime metadata, removed before returning/saving a conversation.
    isRuntimeTimeContext: bool
    isRuntimeMemoryContext: bool
    compactedMessages: list[dict[str, Any]]


class ToolCall(TypedDict):
    id: str
    toolName: str
    input: Any


@dataclass(slots=True)
class StepDiagnostics:
    stopReason: str | None = None
    blockTypes: list[str] = field(default_factory=list)
    ignoredBlockTypes: list[str] = field(default_factory=list)


@dataclass(slots=True)
class AgentStep:
    type: Literal["assistant", "tool_calls"]
    content: str = ""
    kind: Literal["final", "progress"] | None = None
    calls: list[ToolCall] = field(default_factory=list)
    thinkingBlocks: list[dict[str, Any]] = field(default_factory=list)
    contentKind: Literal["progress"] | None = None
    diagnostics: StepDiagnostics | None = None


class ModelAdapter(Protocol):
    def next(self, messages: list[ChatMessage]) -> AgentStep: ...

    def summarize(self, prompt: str, *, max_tokens: int) -> str: ...

