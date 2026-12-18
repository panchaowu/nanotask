"""Strict Pydantic V2 configuration models (TOML / JSON / env unified, extra='forbid')."""

from __future__ import annotations

import json
import os
import tomllib
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from nanotask.core import RunBudget
from nanotask.platform import SecretBackendKind


class StrictConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ProviderConfig(StrictConfig):
    kind: Literal["openai", "anthropic"] = "openai"
    base_url: str = "http://127.0.0.1:8765/v1"
    model: str = "gpt-5.6-sol"
    api_surface: Literal["responses", "chat"] = "responses"
    reasoning_effort: Literal["off", "minimal", "low", "medium", "high", "xhigh"] = "off"
    api_key_ref: str = "secret://openai_api_key"
    timeout: float = Field(default=60.0, gt=0)
    stall_timeout: float = Field(default=90.0, ge=0)
    max_retries: int = Field(default=4, ge=0)


class ContextConfig(StrictConfig):
    context_window_tokens: int = Field(default=128_000, ge=1_000)
    soft_clear_ratio: float = Field(default=0.65, gt=0.1, lt=0.95)
    hard_handoff_ratio: float = Field(default=0.82, gt=0.2, lt=0.99)
    offload_threshold_chars: int = Field(default=12_000, ge=500)
    media_retention_turns: int = Field(default=3, ge=0)
    tail_turns: int = Field(default=3, ge=1)
    allow_self_manage: bool = True


class BudgetConfig(StrictConfig):
    max_turns: int = Field(default=40, ge=0)
    max_seconds: float = Field(default=0.0, ge=0)
    max_total_tokens: int = Field(default=0, ge=0)

    def to_run_budget(self, context_window_tokens: int) -> RunBudget:
        return RunBudget(
            max_turns=self.max_turns,
            max_seconds=self.max_seconds,
            max_total_tokens=self.max_total_tokens,
            context_window_tokens=context_window_tokens,
        )


class HostConfig(StrictConfig):
    id: str
    mode: Literal["local", "ssh_daemon", "ssh_agentless"] = "local"
    host: str = ""
    workspace: str = "."
    port: int | None = None
    identity_file: str = ""
    password: str = ""
    remote_python: str = "python3"


class AppConfig(StrictConfig):
    secret_backend: SecretBackendKind = "env"
    provider: ProviderConfig = Field(default_factory=ProviderConfig)
    context: ContextConfig = Field(default_factory=ContextConfig)
    budget: BudgetConfig = Field(default_factory=BudgetConfig)
    hosts: list[HostConfig] = Field(default_factory=list)
    max_concurrent_runs: int = Field(default=8, ge=1)


def load_config(path: str | Path | None = None) -> AppConfig:
    data: dict[str, object] = {}
    if path is not None:
        cfg_path = Path(path).expanduser()
        if not cfg_path.exists():
            raise FileNotFoundError(f"config file not found: {cfg_path}")
        if cfg_path.suffix.casefold() == ".toml":
            data = tomllib.loads(cfg_path.read_text(encoding="utf-8"))
        elif cfg_path.suffix.casefold() == ".json":
            loaded = json.loads(cfg_path.read_text(encoding="utf-8"))
            if not isinstance(loaded, dict):
                raise ValueError("JSON config root must be an object")
            data = loaded
        else:
            raise ValueError(f"unsupported config format: {cfg_path.suffix}")

    cfg = AppConfig.model_validate(data)
    # Explicit environment overrides for model/base_url when running headless
    env_model = os.environ.get("NANOTASK_MODEL", "").strip()
    env_base_url = os.environ.get("NANOTASK_BASE_URL", "").strip()
    if env_model:
        cfg.provider.model = env_model
    if env_base_url:
        cfg.provider.base_url = env_base_url
    return cfg
