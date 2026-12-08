"""A scripted chat model that answers through tool calls, like OpenAI/Gemini do."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from langchain_core.callbacks import AsyncCallbackManagerForLLMRun, CallbackManagerForLLMRun
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import Runnable
from langchain_core.utils.function_calling import convert_to_openai_tool
from pydantic import Field


class ScriptedToolModel(BaseChatModel):
    """Each call pops the next script entry.

    * a dict: returned as the arguments of a call to the bound tool;
    * an Exception: raised (simulates provider failures);
    * None: a plain text answer with no tool call.
    """

    script: list[Any] = Field(default_factory=list)
    seen_prompts: list[list[BaseMessage]] = Field(default_factory=list)
    tool_name: str = ""

    @property
    def _llm_type(self) -> str:
        return "scripted-tool-model"

    def bind_tools(self, tools: Sequence[Any], **kwargs: Any) -> Runnable[Any, BaseMessage]:
        self.tool_name = convert_to_openai_tool(tools[0])["function"]["name"]
        return self

    def _next(self, messages: list[BaseMessage]) -> ChatResult:
        self.seen_prompts.append(messages)
        entry = self.script.pop(0)
        if isinstance(entry, BaseException):
            raise entry
        if entry is None:
            message = AIMessage(content="I cannot help with that.")
        else:
            message = AIMessage(
                content="",
                tool_calls=[{"name": self.tool_name, "args": entry, "id": "call_1"}],
            )
        return ChatResult(generations=[ChatGeneration(message=message)])

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        return self._next(messages)

    async def _agenerate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        return self._next(messages)
