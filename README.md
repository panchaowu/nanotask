# NanoTask V2

A cross-platform, microkernel, SDK-first AI agent harness with dual-mode SSH remote targets, Prompt-Cache-first multimodal context management, and a thin React UI with an AI Debug Bridge.

## Install

```bash
pip install -e .                 # Minimal core + platform + OpenAI + CLI
pip install -e ".[all,dev]"      # Full local workstation (MCP, server, keyring, dev tools)
```

## Quick SDK Usage (External Secondary Development)

```python
from nanotask import HarnessBuilder, HarnessProfile, ExitVerifier, VerifyResult, tool
from nanotask.packs import ContextPack, GuardrailPack, PolicyPack
from nanotask.providers import OpenAIProvider
from nanotask.server import serve_ui

# Build your custom domain harness in your own repository and attach the UI in one line:
harness = (
    HarnessBuilder()
    .with_provider(OpenAIProvider(model="gpt-5.6-sol"))
    .with_profile(my_profile)
    .with_deps({"device": my_driver})
    .with_pack(ContextPack(media_retention_turns=3))
    .with_pack(GuardrailPack(max_repeat_actions=4))
    .with_pack(PolicyPack(ask_tools={"payment_confirm"}))
    .build()
)
serve_ui(harness)
```

See `examples/minimal_agent.py` and `examples/mobile_automation_mock.py` for complete runnable examples, and `docs/ARCHITECTURE.md` / `docs/REFACTOR-PLAN-V2.md` for full engineering details.
