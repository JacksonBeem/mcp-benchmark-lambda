"""
Generates deterministic call-sequence JSON files from tool_payloads.py.
Uses seeded random for reproducibility. Outputs to fixtures/poc/.
"""

from __future__ import annotations

import json
import random
import sys
from pathlib import Path

if __package__ is None or __package__ == "":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fixtures.tool_payloads import POC_TOOLS
from harness.models import CallSequence, ToolCall

SEED = 42
DETERMINISTIC_GENERATED_AT = "2026-01-01T00:00:00"


def generate_calls(iterations_per_tool: int) -> list[ToolCall]:
    """Generate interleaved tool calls. Each tool gets N iterations with rotating payloads."""
    rng = random.Random(SEED)
    calls: list[ToolCall] = []

    for _ in range(iterations_per_tool):
        tool_keys = list(POC_TOOLS.keys())
        rng.shuffle(tool_keys)
        for tool_key in tool_keys:
            server_name, tool_name = tool_key.split("/", maxsplit=1)
            config = POC_TOOLS[tool_key]
            payload = rng.choice(config["payloads"])
            calls.append(
                ToolCall(
                    server_name=server_name,
                    tool_name=tool_name,
                    payload=payload,
                    tier_hypothesis=config["tier_hypothesis"],
                )
            )

    return calls


def _write_sequence(path: Path, sequence: CallSequence) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(sequence.model_dump(), indent=2, sort_keys=False)
    path.write_text(payload, encoding="utf-8")


def generate_sequential(output_dir: Path, iterations: int = 200) -> None:
    sequence = CallSequence(
        scenario="sequential",
        concurrency=1,
        iterations_per_tool=iterations,
        calls=generate_calls(iterations),
        seed=SEED,
        generated_at=DETERMINISTIC_GENERATED_AT,
    )
    path = output_dir / "sequential.json"
    _write_sequence(path, sequence)
    print(f"Generated {path} ({len(sequence.calls)} calls)")


def generate_parallel(output_dir: Path, concurrency: int, iterations: int = 100) -> None:
    sequence = CallSequence(
        scenario="parallel",
        concurrency=concurrency,
        iterations_per_tool=iterations,
        calls=generate_calls(iterations),
        seed=SEED,
        generated_at=DETERMINISTIC_GENERATED_AT,
    )
    path = output_dir / f"parallel_{concurrency:02d}.json"
    _write_sequence(path, sequence)
    print(f"Generated {path} ({len(sequence.calls)} calls, concurrency={concurrency})")


def generate_burst(output_dir: Path, burst_size: int = 50, bursts: int = 5) -> None:
    rng = random.Random(SEED)
    calls: list[ToolCall] = []
    tool_keys = list(POC_TOOLS.keys())

    for _ in range(burst_size * bursts):
        tool_key = rng.choice(tool_keys)
        server_name, tool_name = tool_key.split("/", maxsplit=1)
        config = POC_TOOLS[tool_key]
        calls.append(
            ToolCall(
                server_name=server_name,
                tool_name=tool_name,
                payload=rng.choice(config["payloads"]),
                tier_hypothesis=config["tier_hypothesis"],
            )
        )

    sequence = CallSequence(
        scenario="burst",
        concurrency=burst_size,
        iterations_per_tool=bursts,
        calls=calls,
        seed=SEED,
        generated_at=DETERMINISTIC_GENERATED_AT,
    )
    path = output_dir / "burst.json"
    _write_sequence(path, sequence)
    print(f"Generated {path} ({len(calls)} calls)")


def generate_ramp(output_dir: Path, rates: list[int] | None = None, duration_s: int = 60) -> None:
    rng = random.Random(SEED)
    rates = rates or [1, 5, 10, 20, 50, 100]
    calls: list[ToolCall] = []
    tool_keys = list(POC_TOOLS.keys())

    for rate in rates:
        for _ in range(rate * duration_s):
            tool_key = rng.choice(tool_keys)
            server_name, tool_name = tool_key.split("/", maxsplit=1)
            config = POC_TOOLS[tool_key]
            calls.append(
                ToolCall(
                    server_name=server_name,
                    tool_name=tool_name,
                    payload=rng.choice(config["payloads"]),
                    tier_hypothesis=config["tier_hypothesis"],
                )
            )

    sequence = CallSequence(
        scenario="ramp",
        concurrency=0,
        iterations_per_tool=0,
        calls=calls,
        seed=SEED,
        generated_at=DETERMINISTIC_GENERATED_AT,
    )
    path = output_dir / "ramp.json"
    _write_sequence(path, sequence)
    print(f"Generated {path} ({len(calls)} calls)")


def generate_all() -> None:
    output_dir = Path("fixtures/poc")
    output_dir.mkdir(parents=True, exist_ok=True)

    generate_sequential(output_dir, iterations=200)
    for concurrency in [5, 10, 25, 50]:
        generate_parallel(output_dir, concurrency=concurrency, iterations=100)
    generate_burst(output_dir, burst_size=50, bursts=5)
    generate_ramp(output_dir, rates=[1, 5, 10, 20, 50, 100], duration_s=60)


if __name__ == "__main__":
    generate_all()
