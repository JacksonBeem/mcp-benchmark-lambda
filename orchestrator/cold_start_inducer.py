"""
Forces cold starts on Lambda by updating the ColdStartNonce parameter.
This causes SAM/CloudFormation to replace Lambda execution environments.
"""

from __future__ import annotations

import subprocess
from uuid import uuid4

import boto3
import click


def force_cold_start_impl(stack_name: str = "mcp-bench-poc") -> str:
    """Update ColdStartNonce to force all Lambda cold starts."""
    nonce = str(uuid4())[:8]
    click.echo(f"Forcing cold start with nonce: {nonce}")

    result = subprocess.run(
        [
            "sam",
            "deploy",
            "--stack-name",
            stack_name,
            "--parameter-overrides",
            f"ColdStartNonce={nonce}",
            "--no-confirm-changeset",
            "--no-fail-on-empty-changeset",
        ],
        capture_output=True,
        text=True,
        cwd="sam/poc",
        check=False,
    )

    if result.returncode != 0:
        click.echo(f"Deploy failed: {result.stderr}")
        raise SystemExit(result.returncode)

    cloudformation = boto3.client("cloudformation", region_name="us-east-1")
    waiter = cloudformation.get_waiter("stack_update_complete")
    click.echo("Waiting for stack update...")
    waiter.wait(StackName=stack_name)

    click.echo("Cold start forced. Next Lambda request will be a guaranteed cold start.")
    return nonce


@click.command()
@click.option("--stack-name", default="mcp-bench-poc", show_default=True, help="SAM stack name")
def force_cold_start(stack_name: str) -> None:
    force_cold_start_impl(stack_name=stack_name)


if __name__ == "__main__":
    force_cold_start()
