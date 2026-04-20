from typing import Any, cast
from anthropic.types.beta import BetaToolUnionParam
from .base import (
    BaseAnthropicTool,
    ToolError,
    ToolFailure,
    ToolResult,
)


class ToolCollection:
    """A collection of anthropic-defined tools."""

    def __init__(self, *tools: BaseAnthropicTool):
        """Initialize with one or more tool instances."""
        self.tools = tools
        self.toolMap = {
            cast(dict[str, Any], tool.toParams())["name"]: tool for tool in tools
        }

    def toParams(self) -> list[BetaToolUnionParam]:
        """Return API parameter representations of all tools."""
        return [tool.toParams() for tool in self.tools]

    async def run(self, *, name: str, tool_input: dict[str, Any]) -> ToolResult:
        """Execute a tool by name with the given input."""
        tool = self.toolMap.get(name)
        if not tool:
            return ToolFailure(error=f"Tool {name} is invalid")
        try:
            return await tool(**tool_input)
        except ToolError as e:
            return ToolFailure(error=e.message)
