"""
Core benchmark runner. Executes all four scenarios against any endpoint.
Produces JSONL records matching the RequestRecord schema.
"""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from typing import Any, cast
from uuid import uuid4

from harness.client import McpHttpClient
from harness.cold_detect import ColdStartDetector
from harness.models import RequestRecord
from harness.rate_limiter import TokenBucketRateLimiter
from harness.recorder import JsonlRecorder


class BenchmarkRunner:
    def __init__(self, config: str, platform: str, endpoint_url: str, output_dir: Path):
        self.config = config
        self.platform = platform
        self.client = McpHttpClient(endpoint_url)
        self.output_dir = output_dir
        self.cold_detector = ColdStartDetector()
        self.run_id = str(uuid4())

    async def _make_record(
        self,
        call: dict[str, Any],
        result: dict[str, Any],
        scenario: str,
        concurrency: int,
        batch_id: str,
        cold: bool = False,
        cold_method: str = "none",
    ) -> RequestRecord:
        """Build a RequestRecord from a call + result."""
        heuristic_cold = self.cold_detector.is_cold(
            self.config,
            str(call["server_name"]),
            float(result.get("t_total_ms", 0.0)),
        )

        return RequestRecord(
            ts=int(time.time() * 1000),
            run_id=self.run_id,
            batch_id=batch_id,
            config=self.config,
            platform=self.platform,
            server_name=str(call["server_name"]),
            tool_name=str(call["tool_name"]),
            tier=str(call["tier_hypothesis"]),
            tier_hypothesis=str(call["tier_hypothesis"]),
            scenario=scenario,
            concurrency=concurrency,
            cold=cold or heuristic_cold,
            cold_method=cold_method if cold else ("heuristic" if heuristic_cold else "none"),
            t_connect_ms=float(result.get("t_connect_ms", 0.0)),
            t_first_byte_ms=float(result.get("t_first_byte_ms", 0.0)),
            t_total_ms=float(result.get("t_total_ms", 0.0)),
            status=int(result.get("status", 500)),
            payload_bytes=int(result.get("payload_bytes", 0)),
            error=result.get("error"),
            upstream_rate_limited=bool(result.get("upstream_rate_limited", False)),
            memory_mb=None,
        )

    async def _invoke_call(self, call: dict[str, Any]) -> dict[str, Any]:
        try:
            return await self.client.call_tool(
                str(call["tier_hypothesis"]),
                str(call["server_name"]),
                str(call["tool_name"]),
                call["payload"],
            )
        except Exception as error:
            return {
                "t_connect_ms": 0.0,
                "t_first_byte_ms": 0.0,
                "t_total_ms": 0.0,
                "status": 500,
                "payload_bytes": 0,
                "body": b"",
                "error": str(error),
                "upstream_rate_limited": False,
                "server_duration_ms": 0.0,
            }

    @staticmethod
    def _read_calls(fixture_path: Path) -> list[dict[str, Any]]:
        fixture = cast(dict[str, Any], json.loads(fixture_path.read_text(encoding="utf-8")))
        return cast(list[dict[str, Any]], fixture["calls"])

    async def run_sequential(self, fixture_path: Path, batch_id: str | None = None) -> Path:
        """Sequential baseline: one request at a time."""
        calls = self._read_calls(fixture_path)
        batch_id = batch_id or str(uuid4())
        self.output_dir.mkdir(parents=True, exist_ok=True)
        output = (
            self.output_dir / f"{self.config}_{self.platform}_sequential_{int(time.time())}.jsonl"
        )

        async with JsonlRecorder(output) as recorder:
            for call in calls:
                result = await self._invoke_call(call)
                record = await self._make_record(call, result, "sequential", 1, batch_id)
                await recorder.write(record)

        return output

    async def run_parallel(
        self, fixture_path: Path, concurrency: int, batch_id: str | None = None
    ) -> Path:
        """Parallel load: N simultaneous requests."""
        calls = self._read_calls(fixture_path)
        batch_id = batch_id or str(uuid4())
        self.output_dir.mkdir(parents=True, exist_ok=True)
        output = (
            self.output_dir
            / f"{self.config}_{self.platform}_parallel_{concurrency}_{int(time.time())}.jsonl"
        )
        sem = asyncio.Semaphore(concurrency)

        async with JsonlRecorder(output) as recorder:

            async def bounded_call(call: dict[str, Any]) -> None:
                async with sem:
                    result = await self._invoke_call(call)
                    record = await self._make_record(
                        call, result, "parallel", concurrency, batch_id
                    )
                    await recorder.write(record)

            await asyncio.gather(*(bounded_call(call) for call in calls))

        return output

    async def run_burst(
        self,
        fixture_path: Path,
        batch_id: str | None = None,
        initial_idle_s: int = 900,
        between_burst_idle_s: int = 300,
        bursts: int = 5,
    ) -> Path:
        """Burst: 15-min idle then 50 concurrent requests x5 with 5-min gaps by default."""
        fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
        calls = fixture["calls"]
        burst_size = int(fixture.get("concurrency", 50))
        batch_id = batch_id or str(uuid4())
        self.output_dir.mkdir(parents=True, exist_ok=True)
        output = self.output_dir / f"{self.config}_{self.platform}_burst_{int(time.time())}.jsonl"

        async with JsonlRecorder(output) as recorder:
            for burst_num in range(bursts):
                idle = initial_idle_s if burst_num == 0 else between_burst_idle_s
                print(f"  Burst {burst_num + 1}/{bursts}: idling {idle}s...")
                await asyncio.sleep(idle)

                start = burst_num * burst_size
                stop = (burst_num + 1) * burst_size
                burst_calls = calls[start:stop]
                results = await asyncio.gather(
                    *(self._invoke_call(call) for call in burst_calls),
                    return_exceptions=False,
                )

                for idx, (call, result) in enumerate(zip(burst_calls, results)):
                    is_first = idx == 0
                    record = await self._make_record(
                        call,
                        result,
                        scenario="burst",
                        concurrency=burst_size,
                        batch_id=batch_id,
                        cold=is_first and self.platform == "lambda",
                        cold_method="idle" if is_first and self.platform == "lambda" else "none",
                    )
                    await recorder.write(record)

        return output

    async def run_ramp(
        self,
        fixture_path: Path,
        baseline_p99: float,
        batch_id: str | None = None,
        rates: list[int] | None = None,
        duration_s: int = 60,
    ) -> Path:
        """Throughput ramp with stop conditions from the experiment design."""
        calls = self._read_calls(fixture_path)
        rates = rates or [1, 5, 10, 20, 50, 100]
        batch_id = batch_id or str(uuid4())
        self.output_dir.mkdir(parents=True, exist_ok=True)
        output = self.output_dir / f"{self.config}_{self.platform}_ramp_{int(time.time())}.jsonl"
        call_idx = 0

        async with JsonlRecorder(output) as recorder:
            for rate in rates:
                limiter = TokenBucketRateLimiter(rate=rate)
                latencies: list[float] = []
                errors = 0
                total = 0
                end_time = time.monotonic() + duration_s

                print(f"  Ramp: {rate} req/s for {duration_s}s...")
                while time.monotonic() < end_time and call_idx < len(calls):
                    await limiter.acquire()
                    call = calls[call_idx % len(calls)]
                    call_idx += 1

                    result = await self._invoke_call(call)
                    latency = float(result.get("t_total_ms", 0.0))
                    latencies.append(latency)
                    if int(result.get("status", 500)) != 200 and not bool(
                        result.get("upstream_rate_limited", False)
                    ):
                        errors += 1
                    total += 1

                    record = await self._make_record(call, result, "ramp", rate, batch_id)
                    await recorder.write(record)

                if latencies:
                    sorted_latencies = sorted(latencies)
                    p99_index = min(len(sorted_latencies) - 1, int(len(sorted_latencies) * 0.99))
                    p99 = sorted_latencies[p99_index]
                    error_rate = errors / total if total else 0.0
                    print(f"    Rate {rate}: p99={p99:.0f}ms, errors={error_rate:.2%}, n={total}")
                    if p99 > 2 * baseline_p99 or error_rate > 0.01:
                        print(f"    STOP: ceiling reached at {rate} req/s")
                        break

        return output

    async def close(self) -> None:
        await self.client.close()
