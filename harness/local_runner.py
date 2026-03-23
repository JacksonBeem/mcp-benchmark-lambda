"""
Local test runner - calls MCP tools via stdio bridge directly.
Produces JSONL records with platform="local" and scenario="local".
Used in Phase 0 to validate servers and measure wrapper overhead.
"""

from __future__ import annotations

import asyncio
import json
import shlex
import time
from pathlib import Path
from typing import Any
from uuid import uuid4

from harness.models import RequestRecord, ToolCall
from harness.recorder import JsonlRecorder

PROJECT_ROOT = Path(__file__).resolve().parents[1]


async def list_local_tools(
    server_command: str, timeout_s: float = 20.0
) -> tuple[list[str], str | None]:
    """
    List tools exposed by a server command via the local StdioBridge helper.
    Returns (tools, error). On success error is None.
    """
    local_caller = PROJECT_ROOT / "wrapper" / "dist" / "local-caller.js"
    if not local_caller.exists():
        return [], f"Missing built local caller at {local_caller}"

    cmd_parts = shlex.split(server_command, posix=False)
    if not cmd_parts:
        return [], "server_command must not be empty"

    try:
        proc = await asyncio.create_subprocess_exec(
            "node",
            str(local_caller),
            " ".join(cmd_parts),
            "__LIST_TOOLS__",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=str(PROJECT_ROOT),
        )
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout_s)
    except asyncio.TimeoutError:
        return [], f"Timeout after {timeout_s:.0f}s"
    except Exception as exc:
        return [], str(exc)

    if proc.returncode != 0:
        return [], stderr.decode("utf-8", errors="replace")[:500]

    try:
        payload = json.loads(stdout.decode("utf-8")) if stdout else {}
        tools = payload.get("tools", [])
        if isinstance(tools, list):
            return [str(tool) for tool in tools], None
        return [], "Invalid tools payload"
    except Exception as exc:
        return [], f"Failed to parse tool list: {exc}"


async def run_local_test(
    server_name: str,
    server_command: str,
    tool_calls: list[ToolCall],
    output_path: Path,
    run_id: str | None = None,
) -> list[RequestRecord]:
    """
    Spawns an MCP server locally, calls each tool, records results.
    Uses subprocess to invoke the TypeScript stdio-bridge local helper.
    """

    del server_name  # Recorded from each ToolCall to preserve call-level provenance.
    run_id = run_id or str(uuid4())
    batch_id = str(uuid4())
    records: list[RequestRecord] = []
    local_caller = PROJECT_ROOT / "wrapper" / "dist" / "local-caller.js"

    if not local_caller.exists():
        raise FileNotFoundError(
            f"Missing built local caller at {local_caller}. Run `cd wrapper && npm install && npm run build`."
        )

    cmd_parts = shlex.split(server_command, posix=False)
    if not cmd_parts:
        raise ValueError("server_command must not be empty")

    async with JsonlRecorder(output_path) as recorder:
        for call in tool_calls:
            t_start = time.perf_counter_ns()
            payload_bytes = 0
            status = 500
            error: str | None = None

            try:
                proc = await asyncio.create_subprocess_exec(
                    "node",
                    str(local_caller),
                    " ".join(cmd_parts),
                    call.tool_name,
                    json.dumps(call.payload),
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    cwd=str(PROJECT_ROOT),
                )
                stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=25.0)

                if proc.returncode == 0:
                    _ = json.loads(stdout.decode("utf-8"))
                    payload_bytes = len(stdout)
                    status = 200
                    error = None
                else:
                    payload_bytes = 0
                    status = 500
                    error = stderr.decode("utf-8", errors="replace")[:500]
            except asyncio.TimeoutError:
                status = 504
                error = "Timeout after 25s"
            except Exception as exc:
                status = 500
                error = str(exc)[:500]

            t_end = time.perf_counter_ns()
            t_total_ms = (t_end - t_start) / 1e6

            record = RequestRecord(
                ts=int(time.time() * 1000),
                run_id=run_id,
                batch_id=batch_id,
                config="local",
                platform="local",
                server_name=call.server_name,
                tool_name=call.tool_name,
                tier=call.tier_hypothesis,
                tier_hypothesis=call.tier_hypothesis,
                scenario="local",
                concurrency=1,
                cold=False,
                cold_method="none",
                t_total_ms=t_total_ms,
                status=status,
                payload_bytes=payload_bytes,
                error=error,
            )
            await recorder.write(record)
            records.append(record)

    return records
