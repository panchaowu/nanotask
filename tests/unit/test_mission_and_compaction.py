"""Tests for unlimited-turn default, Living Mission Ledger, phase-boundary folding, archive recall, active-model semantic compaction, and stagnation nudge."""

from __future__ import annotations

import json
from pathlib import Path

from nanotask.app import HostConfig, HostRegistry, RunSupervisor, coding_harness
from nanotask.core import (
    BudgetTracker,
    Message,
    PromptContext,
    ProviderResponse,
    ReplayProvider,
    RunBudget,
    RunState,
    ToolCall,
)
from nanotask.packs.context import MissionLedger, semantic_compact_with_provider
from nanotask.packs.context.mission import apply_mission_update
from nanotask.packs.guardrails import AntiThrashHook
from nanotask.server import ControlPlaneHub
from nanotask.storage import SQLiteStore


def test_default_budget_has_unlimited_turns() -> None:
    budget = RunBudget()
    assert budget.max_turns == 0
    tracker = BudgetTracker(budget)
    tracker.check_before_turn(150)  # Must never fail when max_turns == 0
    assert "/0" not in tracker.meter_line()


async def test_mission_update_phase_fold_and_archive_recall(tmp_path: Path) -> None:
    provider = ReplayProvider([
        ProviderResponse(
            text="",
            tool_calls=[
                ToolCall(
                    id="c1",
                    name="mission_update",
                    arguments={
                        "goal": "Reverse-engineer custom framing protocol",
                        "phases": [
                            {"id": "p1", "title": "Locate entry", "status": "completed", "outcome": "Found sub_104A20"},
                            {"id": "p2", "title": "Verify key schedule", "status": "in_progress", "objective": "Extract 256B table"},
                            {"id": "p3", "title": "Bit-exact Python script", "status": "planned"},
                        ],
                        "add_discoveries": [
                            {"fact": "Header magic is 0x00020100", "evidence": "cap.bin:0x00", "status": "verified"}
                        ],
                        "add_dead_ends": ["Not standard PKCS7 padding"],
                        "open_questions": ["Does IV rotate per packet?"],
                        "replan_reason": "Inserted key-table extraction phase after finding dynamic S-Box",
                        "fold_completed_phase": True,
                        "fold_summary": "Phase 1 finished cleanly; moving to Phase 2.",
                    },
                )
            ],
        ),
        ProviderResponse(
            text="",
            tool_calls=[
                ToolCall(id="c2", name="search_run_archive", arguments={"query": "UNIQUE_EXPLORE_MARKER_77"}),
            ],
        ),
        ProviderResponse(text="Mission updated, phase folded, and archive searched."),
    ])

    db = tmp_path / "nanotask.db"
    harness = coding_harness(tmp_path, provider=provider, store=SQLiteStore(db))
    hub = ControlPlaneHub(
        harness=harness,
        supervisor=RunSupervisor(),
        hosts=HostRegistry([HostConfig(id="local", mode="local", workspace=str(tmp_path))], discover_ssh_config=False),
    )
    hub.projection.register_run("run_m1", "th_m1", host_id="local", workspace=str(tmp_path), prompt="Explore protocol")

    # Seed earlier exploratory messages so folding archives them to disk
    seed_history = [
        Message.user("Initial exploration note: UNIQUE_EXPLORE_MARKER_77 found at offset 0x44", turn=0),
        Message.assistant("Checked offset 0x44", turn=0),
    ]
    handle = harness.start(
        "Continue protocol analysis",
        run_id="run_m1",
        thread_id="th_m1",
        prior_messages=seed_history,
    )
    res = await handle.wait()
    assert res.status.value == "completed"

    rv = hub.projection.snapshot.runs["run_m1"]
    assert rv.mission is not None
    assert rv.mission.goal == "Reverse-engineer custom framing protocol"
    assert len(rv.mission.phases) == 3
    assert rv.mission.phases[0].status == "completed"
    assert rv.mission.phases[1].status == "in_progress"
    assert rv.mission.discoveries[0].fact == "Header magic is 0x00020100"
    assert "Not standard PKCS7 padding" in rv.mission.dead_ends
    assert len(rv.mission.replan_log) == 1

    # Verify search_run_archive recalled the folded turn!
    search_tc = next(tc for tc in rv.tool_calls if tc.name == "search_run_archive")
    search_out = json.loads(search_tc.output)
    assert len(search_out["hits"]) >= 1
    assert "UNIQUE_EXPLORE_MARKER_77" in search_out["hits"][0]["snippet"]


def test_mission_shorthand_phase_state_labels() -> None:
    ledger = MissionLedger()
    apply_mission_update(ledger, phases=[
        "1. Repo map + tech stack [done]", "[in progress] Phase 2", "[ACTIVE] Review",
        "Verify [in_progress]", "Deploy [completed]", "[skipped] Optional", "Later [planned]", "No tag",
    ])
    assert [(p.title, p.status) for p in ledger.phases] == [
        ("1. Repo map + tech stack", "completed"), ("Phase 2", "in_progress"), ("Review", "in_progress"),
        ("Verify", "in_progress"), ("Deploy", "completed"), ("Optional", "skipped"),
        ("Later", "planned"), ("No tag", "planned"),
    ]


async def test_active_model_semantic_compaction_enriches_mission_ledger(tmp_path: Path) -> None:
    compactor = ReplayProvider([
        ProviderResponse(
            text=json.dumps({
                "new_discoveries": [
                    {"fact": "XOR key is 4 bytes LE 0xDEADBEEF", "evidence": "trace:0x68264", "status": "verified"}
                ],
                "new_dead_ends": ["Ruled out ChaCha20 in outer layer"],
                "open_questions": ["Confirm checksum polynomial"],
                "wip_summary": "Ready to test full packet decryption.",
            })
        )
    ])
    mission = MissionLedger(goal="Decrypt inner_pt")
    msgs = [
        Message.user("Start analysis", turn=1),
        Message.assistant("Probing outer layer", turn=1),
        Message.user("Found 0xDEADBEEF at 0x68264", turn=2),
        Message.assistant("Testing XOR", turn=2),
        Message.user("Next step", turn=6),
        Message.assistant("Continuing", turn=6),
    ]
    folded, used_llm = await semantic_compact_with_provider(
        compactor,
        msgs,
        mission=mission,
        tail_turns=2,
        artifacts_dir=tmp_path,
        run_id="run_sem",
        current_turn=6,
    )
    assert used_llm is True
    assert any("0xDEADBEEF" in d.fact for d in mission.discoveries)
    assert "Ruled out ChaCha20 in outer layer" in mission.dead_ends
    assert any("Ready to test full packet decryption." in m.plain_text() for m in folded)


async def test_stagnation_nudge_reminds_without_aborting() -> None:
    hook = AntiThrashHook(stagnation_nudge_turns=5)
    state = RunState(run_id="r_stag", thread_id="t_stag")
    state.turn = 6
    ctx = PromptContext(system_prompt="", messages=[], tool_specs=[], ephemeral_tail=[])
    dec = await hook.before_model(state, ctx)
    assert dec.action.value == "allow"
    assert any("Progress Check" in line for line in ctx.ephemeral_tail)
