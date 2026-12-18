"""Example 1: Minimal Freehand-style coding agent composed in ~15 lines via SDK."""

from __future__ import annotations

import asyncio
from pathlib import Path

from nanotask import (
    ProviderResponse,
    ReplayProvider,
    ToolCall,
    minimal_harness,
)


async def main() -> None:
    provider = ReplayProvider([
        ProviderResponse(tool_calls=(ToolCall("c1", "exec", {"command": "echo hello_v2"}),)),
        ProviderResponse(text="Executed command successfully."),
    ])
    harness = minimal_harness(Path("."), provider=provider)
    try:
        result = await harness.run("Print hello_v2 using the shell")
        print(f"status={result.status.value} turns={result.turns} text={result.final_text}")
    finally:
        await harness.close()


if __name__ == "__main__":
    asyncio.run(main())
