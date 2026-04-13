from __future__ import annotations

import csv
import json
import math
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PRICE_PER_MS_USD_BY_MEMORY_MB: dict[int, float] = {
    128: 0.0000000021,
    512: 0.0000000083,
    1024: 0.0000000167,
}
LAMBDA_BILLING_OVERHEAD_MS = 2.0
MIN_VALID_SERVER_DURATION_MS = 0.5


def _estimate_price_per_ms(memory_mb: int | None) -> float | None:
    if memory_mb is None:
        return None
    if memory_mb in PRICE_PER_MS_USD_BY_MEMORY_MB:
        return PRICE_PER_MS_USD_BY_MEMORY_MB[memory_mb]
    if memory_mb > 0 and memory_mb % 128 == 0:
        unit_price = PRICE_PER_MS_USD_BY_MEMORY_MB[128]
        return unit_price * (memory_mb / 128)
    return None


def _estimate_cost_usd(duration_ms: float | None, memory_mb: int | None) -> float | None:
    price_per_ms = _estimate_price_per_ms(memory_mb)
    if duration_ms is None or price_per_ms is None:
        return None
    return duration_ms * price_per_ms


def _estimate_billed_time_ms(duration_ms: float | None) -> int | None:
    if duration_ms is None:
        return None
    if duration_ms < MIN_VALID_SERVER_DURATION_MS:
        return None
    return int(math.ceil(duration_ms + LAMBDA_BILLING_OVERHEAD_MS))


def _format_cost(value: float | None) -> str:
    if value is None:
        return ""
    return f"{value:.12f}"


def _read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8", errors="replace"))


def _infer_report_config_label(report: dict[str, Any]) -> str:
    deployment_mode = str(report.get("deployment_mode") or "").strip().lower()
    if deployment_mode == "per_server":
        return "per_server"
    if deployment_mode == "tiered":
        return "tiered"
    if deployment_mode in {"ec2_shared", "ec2_tiered", "ec2_both"}:
        return deployment_mode

    template_path = str(report.get("template_path") or "").replace("/", "\\").lower()
    if template_path.endswith(r"sam\per_server\template.generated.yaml"):
        return "per_server"
    if template_path.endswith(r"sam\poc\template.yaml"):
        return "tiered"
    if "ec2_template" in template_path and "shared" in template_path:
        return "ec2_shared"
    if "ec2_template" in template_path and "tiered" in template_path:
        return "ec2_tiered"
    return deployment_mode or "custom"


def infer_deployed_report_family(report_paths: list[Path]) -> str:
    labels = {_infer_report_config_label(_read_json(path)) for path in report_paths}
    if len(labels) == 1:
        return next(iter(labels))
    return "mixed"


def _resolve_configured_memory_mb(report: dict[str, Any], result: dict[str, Any]) -> int | None:
    slug = str(result.get("slug") or "")
    tier = str(result.get("tier") or "")

    for function in report.get("lambda_functions", []):
        if str(function.get("server_slug") or "") == slug:
            memory_mb = function.get("configured_memory_mb")
            return int(memory_mb) if memory_mb is not None else None

    for function in report.get("lambda_functions", []):
        if str(function.get("tier") or "") == tier:
            memory_mb = function.get("configured_memory_mb")
            return int(memory_mb) if memory_mb is not None else None

    return None


def summarize_deployed_reports(report_paths: list[Path]) -> dict[str, Any]:
    reports = [_read_json(path) for path in report_paths]
    config_labels = {_infer_report_config_label(report) for report in reports}
    config_label = next(iter(config_labels)) if len(config_labels) == 1 else "mixed"

    overall_status_counts: Counter[str] = Counter()
    server_rollups: dict[str, dict[str, Any]] = {}
    per_run: list[dict[str, Any]] = []
    overall_estimated_cost_usd = 0.0
    overall_estimated_billed_cost_usd = 0.0

    for path, report in zip(report_paths, reports, strict=True):
        results = report.get("results", [])
        run_status_counts = Counter()
        run_estimated_cost_usd = 0.0
        run_estimated_billed_cost_usd = 0.0

        for result in results:
            slug = str(result.get("slug"))
            status = str(result.get("status"))
            run_status_counts[status] += 1
            overall_status_counts[status] += 1
            steps = result.get("steps", [])
            total_duration_ms = sum(float(step.get("duration_ms", 0.0) or 0.0) for step in steps)
            total_billed_time_ms = sum(
                _estimate_billed_time_ms(
                    float(step.get("server_duration_ms", 0.0) or 0.0)
                )
                or 0
                for step in steps
            )
            configured_memory_mb = _resolve_configured_memory_mb(report, result)
            estimated_cost_usd = _estimate_cost_usd(total_duration_ms, configured_memory_mb) or 0.0
            estimated_billed_cost_usd = (
                _estimate_cost_usd(float(total_billed_time_ms), configured_memory_mb) or 0.0
            )
            run_estimated_cost_usd += estimated_cost_usd
            run_estimated_billed_cost_usd += estimated_billed_cost_usd
            overall_estimated_cost_usd += estimated_cost_usd
            overall_estimated_billed_cost_usd += estimated_billed_cost_usd

            record = server_rollups.setdefault(
                slug,
                {
                    "slug": slug,
                    "display_name": result.get("display_name"),
                    "status_counts": Counter(),
                    "scenario_names": set(),
                    "probe_variants_seen": set(),
                    "chain_variants_seen": set(),
                    "failures": [],
                    "estimated_total_cost_usd": 0.0,
                    "estimated_total_billed_cost_usd": 0.0,
                    "configured_memory_mb_values": set(),
                },
            )

            record["status_counts"][status] += 1
            record["estimated_total_cost_usd"] += estimated_cost_usd
            record["estimated_total_billed_cost_usd"] += estimated_billed_cost_usd
            scenario_name = result.get("scenario_name")
            if scenario_name:
                record["scenario_names"].add(str(scenario_name))
            if configured_memory_mb is not None:
                record["configured_memory_mb_values"].add(int(configured_memory_mb))

            probe_variant_id = result.get("probe_variant_id")
            if probe_variant_id:
                record["probe_variants_seen"].add(str(probe_variant_id))

            chain_variant_id = result.get("chain_variant_id")
            if chain_variant_id:
                record["chain_variants_seen"].add(str(chain_variant_id))

            if status != "scenario_pass":
                record["failures"].append(
                    {
                        "report_file": path.name,
                        "run_index": report.get("run_index", 0),
                        "status": status,
                        "scenario_name": scenario_name,
                        "probe_variant_id": probe_variant_id,
                        "chain_variant_id": chain_variant_id,
                        "error": result.get("error"),
                    }
                )

        per_run.append(
            {
                "report_file": path.name,
                "run_index": report.get("run_index", 0),
                "config_label": _infer_report_config_label(report),
                "deployment_mode": report.get("deployment_mode"),
                "mode": report.get("mode"),
                "total_servers": report.get("total_servers"),
                "status_counts": dict(sorted(run_status_counts.items())),
                "estimated_total_cost_usd": round(run_estimated_cost_usd, 12),
                "estimated_total_billed_cost_usd": round(run_estimated_billed_cost_usd, 12),
            }
        )

    server_summaries: list[dict[str, Any]] = []
    for record in server_rollups.values():
        status_counts = dict(sorted(record["status_counts"].items()))
        total_runs = sum(record["status_counts"].values())
        scenario_passes = record["status_counts"].get("scenario_pass", 0)
        non_deployed = record["status_counts"].get("not_deployed", 0)
        effective_runs = total_runs - non_deployed
        all_executed_runs_passed = effective_runs > 0 and scenario_passes == effective_runs

        server_summaries.append(
            {
                "slug": record["slug"],
                "display_name": record["display_name"],
                "status_counts": status_counts,
                "scenario_names": sorted(record["scenario_names"]),
                "probe_variants_seen": sorted(record["probe_variants_seen"]),
                "chain_variants_seen": sorted(record["chain_variants_seen"]),
                "configured_memory_mb_values": sorted(record["configured_memory_mb_values"]),
                "estimated_total_cost_usd": round(record["estimated_total_cost_usd"], 12),
                "estimated_total_billed_cost_usd": round(record["estimated_total_billed_cost_usd"], 12),
                "all_executed_runs_passed": all_executed_runs_passed,
                "failures": record["failures"],
            }
        )

    server_summaries.sort(key=lambda item: item["slug"])

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "config_label": config_label,
        "total_reports": len(report_paths),
        "report_files": [path.name for path in report_paths],
        "overall_status_counts": dict(sorted(overall_status_counts.items())),
        "overall_estimated_cost_usd": round(overall_estimated_cost_usd, 12),
        "overall_estimated_billed_cost_usd": round(overall_estimated_billed_cost_usd, 12),
        "per_run": sorted(per_run, key=lambda item: (item["run_index"], item["report_file"])),
        "server_summaries": server_summaries,
    }


def write_deployed_report_summary(report_paths: list[Path], output_path: Path) -> dict[str, Any]:
    summary = summarize_deployed_reports(report_paths)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


def _stringify_csv_value(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=True)
    return str(value)


def _collect_long_report_rows(report_paths: list[Path]) -> tuple[list[dict[str, Any]], int]:
    rows: list[dict[str, Any]] = []
    max_steps = 0

    for path in report_paths:
        report = _read_json(path)
        run_index = int(report.get("run_index", 0) or 0)
        config_label = _infer_report_config_label(report)

        for result in report.get("results", []):
            steps = result.get("steps", [])
            max_steps = max(max_steps, len(steps))
            slug = result.get("slug")
            configured_memory_mb = _resolve_configured_memory_mb(report, result)
            total_duration_ms = round(
                sum(float(step.get("duration_ms", 0.0) or 0.0) for step in steps),
                3,
            )
            total_server_duration_ms = round(
                sum(float(step.get("server_duration_ms", 0.0) or 0.0) for step in steps),
                3,
            )
            total_reported_duration_ms = round(
                sum(float(step.get("reported_duration_ms", 0.0) or 0.0) for step in steps),
                3,
            )
            total_billed_time_ms = sum(
                _estimate_billed_time_ms(
                    float(step.get("server_duration_ms", 0.0) or 0.0)
                )
                or 0
                for step in steps
            )

            rows.append(
                {
                    "report_file": path.name,
                    "run_index": run_index,
                    "deployment_mode": report.get("deployment_mode"),
                    "config_label": config_label,
                    "mode": report.get("mode"),
                    "generated_at": report.get("generated_at"),
                    "slug": slug,
                    "display_name": result.get("display_name"),
                    "tier": result.get("tier"),
                    "configured_memory_mb": configured_memory_mb,
                    "price_per_1ms_usd": _estimate_price_per_ms(
                        int(configured_memory_mb) if configured_memory_mb is not None else None
                    ),
                    "scenario_name": result.get("scenario_name"),
                    "probe_variant_id": result.get("probe_variant_id"),
                    "chain_variant_id": result.get("chain_variant_id"),
                    "status": result.get("status"),
                    "listed_tool_count": len(result.get("listed_tools", [])),
                    "listed_tools": result.get("listed_tools", []),
                    "step_count": len(steps),
                    "failed_step_count": sum(1 for step in steps if str(step.get("status")) != "step_pass"),
                    "total_attempt_count": sum(int(step.get("attempt_count", 0) or 0) for step in steps),
                    "total_request_bytes": sum(int(step.get("request_bytes", 0) or 0) for step in steps),
                    "total_response_bytes": sum(int(step.get("response_bytes", 0) or 0) for step in steps),
                    "total_duration_ms": total_duration_ms,
                    "total_server_duration_ms": total_server_duration_ms,
                    "total_reported_duration_ms": total_reported_duration_ms,
                    "total_billed_time_ms": total_billed_time_ms,
                    "estimated_run_cost_usd": _estimate_cost_usd(total_duration_ms, configured_memory_mb),
                    "estimated_billed_run_cost_usd": _estimate_cost_usd(
                        float(total_billed_time_ms),
                        configured_memory_mb,
                    ),
                    "server_error": result.get("error"),
                    "notes": result.get("notes"),
                    "steps": steps,
                }
            )

    rows.sort(
        key=lambda row: (
            str(row.get("slug") or ""),
            int(row.get("run_index") or 0),
            str(row.get("report_file") or ""),
        )
    )
    return rows, max_steps


def write_deployed_report_csv(report_paths: list[Path], output_path: Path) -> Path:
    rows, max_steps = _collect_long_report_rows(report_paths)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    fieldnames: list[str] = [
        "slug",
        "display_name",
        "run_index",
        "report_file",
        "config_label",
        "deployment_mode",
        "mode",
        "generated_at",
        "tier",
        "configured_memory_mb",
        "price_per_1ms_usd",
        "scenario_name",
        "probe_variant_id",
        "chain_variant_id",
        "status",
        "listed_tool_count",
        "listed_tools",
        "step_count",
        "failed_step_count",
        "total_attempt_count",
        "total_request_bytes",
        "total_response_bytes",
        "total_duration_ms",
        "total_server_duration_ms",
        "total_reported_duration_ms",
        "total_billed_time_ms",
        "estimated_run_cost_usd",
        "estimated_billed_run_cost_usd",
        "server_error",
        "notes",
    ]

    step_fields = [
        "requested_tool_name",
        "resolved_tool_name",
        "status",
        "attempt_count",
        "request_bytes",
        "response_bytes",
        "http_status",
        "duration_ms",
        "server_duration_ms",
        "reported_duration_ms",
        "billed_time_ms",
        "estimated_cost_usd",
        "estimated_billed_cost_usd",
        "rpc_error_code",
        "rpc_error_message",
        "error",
        "arguments",
        "content_preview",
        "extracted_summary",
    ]

    for step_number in range(1, max_steps + 1):
        step_prefix = f"step{step_number}"
        fieldnames.extend([f"{step_prefix}_{name}" for name in step_fields])

    with output_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()

        for row in rows:
            csv_row: dict[str, Any] = {name: "" for name in fieldnames}

            for base_field in [
                "slug",
                "display_name",
                "run_index",
                "report_file",
                "config_label",
                "deployment_mode",
                "mode",
                "generated_at",
                "tier",
                "configured_memory_mb",
                "price_per_1ms_usd",
                "scenario_name",
                "probe_variant_id",
                "chain_variant_id",
                "status",
                "listed_tool_count",
                "listed_tools",
                "step_count",
                "failed_step_count",
                "total_attempt_count",
                "total_request_bytes",
                "total_response_bytes",
                "total_duration_ms",
                "total_server_duration_ms",
                "total_reported_duration_ms",
                "total_billed_time_ms",
                "estimated_run_cost_usd",
                "estimated_billed_run_cost_usd",
                "server_error",
                "notes",
            ]:
                if base_field in {
                    "price_per_1ms_usd",
                    "estimated_run_cost_usd",
                    "estimated_billed_run_cost_usd",
                }:
                    csv_row[base_field] = _format_cost(row.get(base_field))
                else:
                    csv_row[base_field] = _stringify_csv_value(row.get(base_field))

            steps = row.get("steps", [])
            for step_number in range(1, max_steps + 1):
                step_prefix = f"step{step_number}"
                step = steps[step_number - 1] if step_number <= len(steps) else None
                for name in step_fields:
                    value = step.get(name) if isinstance(step, dict) else None
                    if name in {"billed_time_ms", "estimated_cost_usd", "estimated_billed_cost_usd"}:
                        duration_ms = None
                        server_duration_ms = None
                        if isinstance(step, dict):
                            duration_ms = step.get("duration_ms")
                            server_duration_ms = step.get("server_duration_ms")
                        if name == "billed_time_ms":
                            value = _estimate_billed_time_ms(
                                float(server_duration_ms) if server_duration_ms is not None else None
                            )
                            csv_row[f"{step_prefix}_{name}"] = _stringify_csv_value(value)
                        elif name == "estimated_cost_usd":
                            value = _estimate_cost_usd(
                                float(duration_ms) if duration_ms is not None else None,
                                row.get("configured_memory_mb"),
                            )
                            csv_row[f"{step_prefix}_{name}"] = _format_cost(value)
                        else:
                            billed_time_ms = _estimate_billed_time_ms(
                                float(server_duration_ms) if server_duration_ms is not None else None
                            )
                            value = _estimate_cost_usd(
                                float(billed_time_ms) if billed_time_ms is not None else None,
                                row.get("configured_memory_mb"),
                            )
                            csv_row[f"{step_prefix}_{name}"] = _format_cost(value)
                    else:
                        csv_row[f"{step_prefix}_{name}"] = _stringify_csv_value(value)

            writer.writerow(csv_row)

    return output_path
