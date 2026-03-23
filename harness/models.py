from __future__ import annotations

from datetime import datetime
from enum import Enum

from pydantic import BaseModel, Field


class Tier(str, Enum):
    LIGHT = "light"
    MEDIUM = "medium"
    HEAVY = "heavy"


class Scenario(str, Enum):
    SEQUENTIAL = "sequential"
    PARALLEL = "parallel"
    BURST = "burst"
    RAMP = "ramp"
    LOCAL = "local"


class ColdMethod(str, Enum):
    FORCED = "forced"
    IDLE = "idle"
    HEURISTIC = "heuristic"
    NONE = "none"


class RequestRecord(BaseModel):
    """One record per tool call. Written as JSONL. Contract for all prompts."""

    ts: int
    run_id: str
    batch_id: str
    config: str
    platform: str
    server_name: str
    tool_name: str
    tier: str
    tier_hypothesis: str
    scenario: str
    concurrency: int
    cold: bool
    cold_method: str = "none"
    t_connect_ms: float = 0.0
    t_first_byte_ms: float = 0.0
    t_total_ms: float
    status: int
    payload_bytes: int
    error: str | None = None
    upstream_rate_limited: bool = False
    memory_mb: int | None = None


class ToolCall(BaseModel):
    """Single entry in a fixture file."""

    server_name: str
    tool_name: str
    payload: dict[str, object]
    tier_hypothesis: str


class CallSequence(BaseModel):
    """A complete fixture file."""

    scenario: str
    concurrency: int
    iterations_per_tool: int
    calls: list[ToolCall]
    seed: int = 42
    generated_at: str = Field(default_factory=lambda: datetime.now().isoformat())
