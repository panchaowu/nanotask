"""Example 2: External Android/iOS long-task automation built purely on top of `import nanotask`."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel

from nanotask import (
    Artifact,
    BootstrapResult,
    HarnessBuilder,
    HarnessProfile,
    ImagePart,
    ProviderResponse,
    ReplayProvider,
    RunState,
    TextPart,
    ToolCall,
    ToolContext,
    ToolResult,
    VerifyResult,
    tool,
)
from nanotask.packs import ContextPack, GuardrailPack, PolicyPack


@dataclass
class MockMobileDevice:
    screen: str = "login_page"
    taps: int = 0
    shot_dir: Path = Path(".")

    async def tap(self, x: int, y: int) -> None:
        self.taps += 1
        if self.taps >= 2:
            self.screen = "home_done"

    async def screenshot(self) -> str:
        path = self.shot_dir / f"screen_{self.taps}.png"
        path.write_bytes(b"\x89PNG\r\n\x1a\nmock")
        return str(path)


class TapArgs(BaseModel):
    x: int
    y: int


@tool(description="Tap screen coordinates and return updated multimodal screenshot")
async def tap(args: TapArgs, ctx: ToolContext) -> ToolResult:
    device: MockMobileDevice = ctx.deps["device"]
    await device.tap(args.x, args.y)
    png = await device.screenshot()
    ctx.emit_artifact(Artifact(kind="image", title=f"screen:{device.screen}", path=png))
    return ToolResult(
        call_id=ctx.call_id,
        name="tap",
        parts=(
            TextPart(f"Tapped ({args.x},{args.y}); current screen: {device.screen}"),
            ImagePart(path=png, summary=f"screen={device.screen}"),
        ),
    )


class TargetScreenVerifier:
    name = "target_screen"

    async def verify(self, state: RunState) -> VerifyResult:
        device: MockMobileDevice = state.deps["device"]
        if device.screen == "home_done":
            return VerifyResult.pass_("Reached home_done screen")
        png = await device.screenshot()
        return VerifyResult.fail(
            f"Still on '{device.screen}', expected 'home_done'. Inspect screenshot and continue.",
            parts=(ImagePart(path=png, summary=f"verify_fail:{device.screen}"),),
        )


async def run_demo(tmp_dir: Path) -> str:
    device = MockMobileDevice(shot_dir=tmp_dir)

    async def bootstrap(state: RunState) -> BootstrapResult:
        png = await device.screenshot()
        return BootstrapResult(
            text=f"Connected mock device. Initial screen: {device.screen}",
            parts=(ImagePart(path=png, summary="initial_screen"),),
            pinned_facts=("Target completion screen = home_done",),
        )

    profile = HarnessProfile(
        name="mobile_automation",
        system_prompt="You control a mobile device via screenshots and coordinates.",
        on_bootstrap=bootstrap,
        tools=[tap],
        verifiers=[TargetScreenVerifier()],
        context_extra_slots=("Current screen & account state",),
    )

    provider = ReplayProvider([
        ProviderResponse(tool_calls=(ToolCall("t1", "tap", {"x": 100, "y": 200}),)),
        ProviderResponse(text="I think I am done"),  # Rejected by TargetScreenVerifier!
        ProviderResponse(tool_calls=(ToolCall("t2", "tap", {"x": 300, "y": 400}),)),
        ProviderResponse(text="Now reached home_done!"),
    ])

    harness = (
        HarnessBuilder()
        .with_provider(provider)
        .with_profile(profile)
        .with_deps({"device": device})
        .with_pack(ContextPack(media_retention_turns=3, extra_slots=profile.context_extra_slots))
        .with_pack(GuardrailPack(max_repeat_actions=4))
        .with_pack(PolicyPack(ask_tools={"payment_confirm"}))
        .build()
    )
    try:
        handle = harness.start("Complete onboarding flow")
        handle.steer("Dismiss any permission dialog first")
        res = await handle.wait()
        return f"{res.status.value}:{res.final_text}:artifacts={len(res.artifacts)}"
    finally:
        await harness.close()


if __name__ == "__main__":
    import tempfile

    with tempfile.TemporaryDirectory() as d:
        print(asyncio.run(run_demo(Path(d))))
